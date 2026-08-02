"""Channel L 技能治理 API 测试 —— CRUD / 版本 / 发布 / 回滚 / 导入导出

覆盖（spec §6.1 路由表 + §3.4 状态机）：
- RBAC：auditor 只读 published；写操作 rule_admin+
- 生命周期：create → publish v1 → v2 draft → publish v2 → rollback v1
- 不可变性：published 版本内容 PATCH → 409；draft 才可编辑
- 校验与 Markdown 导入同源（validate_payload）：400 指明违规字段
- 归档技能全量只读
"""

import pytest

from app.services.channel_l_markdown import parse_skill_markdown

BASE = "/api/channel-l/skills"


@pytest.fixture()
def client_as(db):
    """单 TestClient + 可切换角色。

    dependency_overrides 是 app 级全局状态：同一测试里两个角色 fixture 互相覆盖，
    后设置的生效于全部 client。多角色交互测试改用本 fixture —— 共享一个
    TestClient，每次调用 _as(role) 先切换当前用户再发请求。
    """
    from types import SimpleNamespace

    from fastapi.testclient import TestClient

    from app.core.database import get_db
    from app.core.security import get_current_user
    from app.main import app
    from tests.conftest import seed_user

    def _override_get_db():
        try:
            yield db
        finally:
            pass

    users: dict[str, SimpleNamespace] = {}

    def _as(role: str) -> TestClient:
        if role not in users:
            real = seed_user(db, username=f"cl_{role}", role=role)
            users[role] = SimpleNamespace(
                id=real.id,
                username=real.username,
                display_name=real.display_name,
                role=real.role,
                is_active=True,
                allowed_fund_codes=None,
            )
        app.dependency_overrides[get_current_user] = lambda: users[role]
        return tc

    app.dependency_overrides[get_db] = _override_get_db
    with TestClient(app, raise_server_exceptions=True) as tc:
        yield _as
    app.dependency_overrides.clear()


def _skill_body(slug="skill-one", mode="filter", **over):
    body = {
        "slug": slug,
        "name": "技能一",
        "mode": mode,
        "description": "说明",
        "system_prompt": "sys",
        "user_prompt_template": "{{issue_title}}",
        "config": {"scope": {"skip_ufa": True}},
    }
    body.update(over)
    return body


def _create_skill(client, **over) -> dict:
    resp = client.post(BASE, json=_skill_body(**over))
    assert resp.status_code == 201, resp.text
    return resp.json()


def _versions(client, sid) -> list[dict]:
    resp = client.get(f"{BASE}/{sid}/versions")
    assert resp.status_code == 200, resp.text
    return resp.json()


def _publish(client, sid, vid):
    return client.post(f"{BASE}/{sid}/versions/{vid}/publish")


# ---- RBAC ----


def test_auditor_cannot_publish(client_as):
    admin = client_as("rule_admin")
    skill = _create_skill(admin)
    v = _versions(admin, skill["id"])[0]
    auditor = client_as("auditor")
    resp = auditor.post(f"{BASE}/{skill['id']}/versions/{v['id']}/publish")
    assert resp.status_code in (401, 403)


def test_auditor_cannot_create(client_as):
    resp = client_as("auditor").post(BASE, json=_skill_body(slug="auditor-skill"))
    assert resp.status_code in (401, 403)


def test_auditor_lists_only_published(client_as):
    admin = client_as("rule_admin")
    s1 = _create_skill(admin, slug="skill-pub")
    _create_skill(admin, slug="skill-draft")
    v1 = _versions(admin, s1["id"])[0]
    resp = _publish(admin, s1["id"], v1["id"])
    assert resp.status_code == 200, resp.text

    auditor = client_as("auditor")
    items = auditor.get(BASE).json()["items"]
    assert [i["slug"] for i in items] == ["skill-pub"]

    # auditor 的 ?status= 参数被忽略，仍只见 published
    items = auditor.get(BASE, params={"status": "draft"}).json()["items"]
    assert [i["slug"] for i in items] == ["skill-pub"]

    # rule_admin 可见全部，可按 status 过滤
    admin = client_as("rule_admin")
    all_items = admin.get(BASE).json()["items"]
    assert len(all_items) == 2
    drafts = admin.get(BASE, params={"status": "draft"}).json()["items"]
    assert [i["slug"] for i in drafts] == ["skill-draft"]


def test_auditor_404_on_non_published_detail(client_as):
    admin = client_as("rule_admin")
    skill = _create_skill(admin)
    sid = skill["id"]
    v = _versions(admin, sid)[0]

    auditor = client_as("auditor")
    # draft 技能/版本对 auditor 404（不可枚举）
    assert auditor.get(f"{BASE}/{sid}").status_code == 404
    assert auditor.get(f"{BASE}/{sid}/versions/{v['id']}").status_code == 404

    # 发布后 auditor 可见
    resp = _publish(client_as("rule_admin"), sid, v["id"])
    assert resp.status_code == 200, resp.text
    assert client_as("auditor").get(f"{BASE}/{sid}").status_code == 200
    resp = client_as("auditor").get(f"{BASE}/{sid}/versions/{v['id']}")
    assert resp.status_code == 200
    assert resp.json()["state"] == "published"


# ---- 生命周期 ----


def test_full_lifecycle_publish_rollback(rule_admin_client):
    skill = _create_skill(rule_admin_client)
    sid = skill["id"]
    assert skill["status"] == "draft"
    v1 = _versions(rule_admin_client, sid)[0]
    assert v1["version"] == 1 and v1["state"] == "draft"

    # publish v1
    resp = _publish(rule_admin_client, sid, v1["id"])
    assert resp.status_code == 200, resp.text
    v1_pub = resp.json()
    assert v1_pub["state"] == "published"
    assert v1_pub["published_at"] is not None

    # v2 draft（next version number）
    resp = rule_admin_client.post(
        f"{BASE}/{sid}/versions",
        json={
            "title": "v2",
            "system_prompt": "sys2",
            "user_prompt_template": "{{issue_title}}",
            "config": {"scope": {"skip_ufa": True}},
            "changelog": "第二版",
        },
    )
    assert resp.status_code == 201, resp.text
    v2 = resp.json()
    assert v2["version"] == 2 and v2["state"] == "draft"

    # publish v2 → v1 superseded，技能指针指向 v2
    resp = _publish(rule_admin_client, sid, v2["id"])
    assert resp.status_code == 200, resp.text
    vs = {v["version"]: v for v in _versions(rule_admin_client, sid)}
    assert vs[1]["state"] == "superseded"
    assert vs[2]["state"] == "published"
    detail = rule_admin_client.get(f"{BASE}/{sid}").json()
    assert detail["status"] == "published"
    assert detail["published_version_id"] == v2["id"]

    # rollback 到 v1 → v1 published（published_at 刷新、changelog 记录），v2 rolled_back
    resp = rule_admin_client.post(
        f"{BASE}/{sid}/rollback", json={"target_version_id": v1["id"]}
    )
    assert resp.status_code == 200, resp.text
    vs = {v["version"]: v for v in _versions(rule_admin_client, sid)}
    assert vs[1]["state"] == "published"
    assert vs[2]["state"] == "rolled_back"
    assert vs[1]["published_at"] >= v1_pub["published_at"]
    assert "rollback from v2" in (vs[1]["changelog"] or "")
    detail = rule_admin_client.get(f"{BASE}/{sid}").json()
    assert detail["published_version_id"] == v1["id"]

    # 重复发布已发布版本 → 409
    resp = _publish(rule_admin_client, sid, v1["id"])
    assert resp.status_code == 409


def test_published_version_immutable(rule_admin_client):
    skill = _create_skill(rule_admin_client)
    sid = skill["id"]
    v = _versions(rule_admin_client, sid)[0]
    resp = _publish(rule_admin_client, sid, v["id"])
    assert resp.status_code == 200, resp.text

    resp = rule_admin_client.patch(
        f"{BASE}/{sid}/versions/{v['id']}", json={"system_prompt": "new sys"}
    )
    assert resp.status_code == 409


def test_try_version_immutable(rule_admin_client, db):
    """spec §3.4（进入 try 即冻结）：try 版本内容 PATCH → 409（仅 draft 可编辑）。"""
    import uuid as _uuid

    from app.models.models import AuditSkillVersion

    skill = _create_skill(rule_admin_client)
    sid = skill["id"]
    v = _versions(rule_admin_client, sid)[0]
    # 等效于 rule_admin 试用运行冻结（runtime start_run: draft → try）
    ver = db.get(AuditSkillVersion, _uuid.UUID(v["id"]))
    ver.state = "try"
    db.commit()

    resp = rule_admin_client.patch(
        f"{BASE}/{sid}/versions/{v['id']}", json={"system_prompt": "new sys"}
    )
    assert resp.status_code == 409


def test_draft_version_editable(rule_admin_client):
    skill = _create_skill(rule_admin_client)
    sid = skill["id"]
    v = _versions(rule_admin_client, sid)[0]
    resp = rule_admin_client.patch(
        f"{BASE}/{sid}/versions/{v['id']}",
        json={"system_prompt": "edited", "title": "v1-改"},
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["system_prompt"] == "edited"
    assert resp.json()["title"] == "v1-改"


def test_archived_skill_cannot_publish(rule_admin_client):
    skill = _create_skill(rule_admin_client)
    sid = skill["id"]
    v = _versions(rule_admin_client, sid)[0]
    resp = rule_admin_client.patch(f"{BASE}/{sid}", json={"archived": True})
    assert resp.status_code == 200, resp.text
    assert resp.json()["status"] == "archived"

    assert _publish(rule_admin_client, sid, v["id"]).status_code == 409
    # 归档后新版本/编辑同样只读
    resp = rule_admin_client.post(
        f"{BASE}/{sid}/versions",
        json={"system_prompt": "s", "user_prompt_template": "{{issue_title}}", "config": {}},
    )
    assert resp.status_code == 409
    resp = rule_admin_client.patch(
        f"{BASE}/{sid}/versions/{v['id']}", json={"system_prompt": "x"}
    )
    assert resp.status_code == 409

    # 归档为单向终态：archived=False 被忽略，不归档恢复
    resp = rule_admin_client.patch(f"{BASE}/{sid}", json={"archived": False})
    assert resp.status_code == 200, resp.text
    assert resp.json()["status"] == "archived"


def test_skill_patch_mode_immutable(rule_admin_client):
    skill = _create_skill(rule_admin_client)
    resp = rule_admin_client.patch(f"{BASE}/{skill['id']}", json={"mode": "discover"})
    assert resp.status_code in (400, 409, 422)


# ---- 校验（与 Markdown 导入同源） ----


def test_create_validation_400_names_field(rule_admin_client):
    resp = rule_admin_client.post(
        BASE, json=_skill_body(slug="bad-prompt", system_prompt="x" * 10_001)
    )
    assert resp.status_code == 400
    assert "system_prompt" in resp.json()["detail"]["message"]


def test_create_validation_rejects_unknown_placeholder(rule_admin_client):
    resp = rule_admin_client.post(
        BASE, json=_skill_body(slug="bad-ph", user_prompt_template="{{evil}}")
    )
    assert resp.status_code == 400
    assert "user_prompt_template" in resp.json()["detail"]["message"]


def test_new_version_validation_400(rule_admin_client):
    skill = _create_skill(rule_admin_client)
    resp = rule_admin_client.post(
        f"{BASE}/{skill['id']}/versions",
        json={"system_prompt": "s", "user_prompt_template": "{{nope}}", "config": {}},
    )
    assert resp.status_code == 400
    assert "user_prompt_template" in resp.json()["detail"]["message"]


def test_duplicate_slug_409(rule_admin_client):
    _create_skill(rule_admin_client, slug="dup-skill")
    resp = rule_admin_client.post(BASE, json=_skill_body(slug="dup-skill"))
    assert resp.status_code == 409


# ---- 导入 / 导出 ----


IMPORT_MD = """---
slug: imported-skill
name: 导入技能
mode: filter
---

# 说明
导入说明

## System Prompt
sys

## User Prompt Template
{{issue_title}}

## Config
```json
{"scope": {"skip_ufa": true}}
```
"""


def test_import_export_roundtrip(rule_admin_client):
    resp = rule_admin_client.post(
        f"{BASE}/import", content=IMPORT_MD, headers={"content-type": "text/markdown"}
    )
    assert resp.status_code == 201, resp.text
    skill = resp.json()
    assert skill["slug"] == "imported-skill"
    assert skill["status"] == "draft"
    sid = skill["id"]

    # 无 published 版本时缺省导出 → 409
    resp = rule_admin_client.get(f"{BASE}/{sid}/export")
    assert resp.status_code == 409

    v = _versions(rule_admin_client, sid)[0]
    resp = rule_admin_client.get(f"{BASE}/{sid}/export", params={"version_id": v["id"]})
    assert resp.status_code == 200, resp.text
    payload = parse_skill_markdown(resp.text)
    assert payload.slug == "imported-skill"
    assert payload.name == "导入技能"
    assert payload.mode == "filter"
    assert payload.description == "导入说明"
    assert payload.system_prompt == "sys"
    assert payload.user_prompt_template == "{{issue_title}}"
    assert payload.config == {"scope": {"skip_ufa": True}}

    # 发布后缺省导出 = published 版本
    resp = _publish(rule_admin_client, sid, v["id"])
    assert resp.status_code == 200, resp.text
    resp = rule_admin_client.get(f"{BASE}/{sid}/export")
    assert resp.status_code == 200
    assert parse_skill_markdown(resp.text).slug == "imported-skill"


def test_import_validation_failure_400_no_partial_write(rule_admin_client, db):
    bad_md = IMPORT_MD.replace("{{issue_title}}", "{{evil}}")
    resp = rule_admin_client.post(
        f"{BASE}/import", content=bad_md, headers={"content-type": "text/markdown"}
    )
    assert resp.status_code == 400
    assert "user_prompt_template" in resp.json()["detail"]["message"]
    # 整包拒绝：技能未写入
    from app.models.models import AuditSkill
    assert db.query(AuditSkill).filter_by(slug="imported-skill").first() is None


def test_import_duplicate_slug_409(rule_admin_client):
    resp = rule_admin_client.post(
        f"{BASE}/import", content=IMPORT_MD, headers={"content-type": "text/markdown"}
    )
    assert resp.status_code == 201, resp.text
    resp = rule_admin_client.post(
        f"{BASE}/import", content=IMPORT_MD, headers={"content-type": "text/markdown"}
    )
    assert resp.status_code == 409


def test_import_multipart_file(rule_admin_client):
    resp = rule_admin_client.post(
        f"{BASE}/import",
        files={"file": ("skill.md", IMPORT_MD, "text/markdown")},
    )
    assert resp.status_code == 201, resp.text
    assert resp.json()["slug"] == "imported-skill"


def test_export_cross_skill_version_id_404(rule_admin_client):
    s1 = _create_skill(rule_admin_client, slug="skill-a")
    s2 = _create_skill(rule_admin_client, slug="skill-b")
    v2 = _versions(rule_admin_client, s2["id"])[0]
    # 用技能 B 的版本号导出技能 A → 404（版本不属于 A）
    resp = rule_admin_client.get(
        f"{BASE}/{s1['id']}/export", params={"version_id": v2["id"]}
    )
    assert resp.status_code == 404


def test_version_number_collision_falls_back_to_409(rule_admin_client, monkeypatch):
    """(skill_id, version) 唯一约束兜底：锁内版本号分配撞号 → 409（非 500）。"""
    import app.services.channel_l_skills as svc_module

    skill = _create_skill(rule_admin_client, slug="collide-skill")
    # 强制版本号分配与既有 v1 撞号，绕过锁内 max+1 逻辑直撞唯一约束
    monkeypatch.setattr(svc_module, "_next_version_hint", lambda db, sid: 1)
    resp = rule_admin_client.post(
        f"{BASE}/{skill['id']}/versions",
        json={"system_prompt": "s", "user_prompt_template": "{{issue_title}}", "config": {}},
    )
    assert resp.status_code == 409
    assert "版本号" in resp.json()["detail"]["message"]
