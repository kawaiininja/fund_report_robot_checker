"""Channel L 按需运行 API 测试 —— 202 入队 / 409 冲突 / 角色与报告可见性

覆盖（Task 8 锁定语义）：
- POST /api/channel-l/runs 永远 202（queued），API 进程绝不执行运行
- per-report 冲突 → 409 且 detail.active_run_id 指向进行中运行
- skill_version_id（试用版本）仅 rule_admin+：auditor 传 → 403 且不落行
- 报告不存在与无权访问统一 404（反枚举，响应体不可区分）
- ondemand 开关禁用 → 403 ONDEMAND_DISABLED，不落 run 行
- GET 详情 / 列表：触发者、rule_admin+、对该报告有权的 auditor 可见；其余 404
- 取消：触发者或 rule_admin+；重复取消幂等返回当前状态
"""

import uuid
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app.core.database import get_db
from app.core.security import get_current_user
from app.main import app
from app.models.models import (
    AuditSkill,
    AuditSkillRun,
    AuditSkillVersion,
    SystemConfig,
)
from app.services.channel_l_runtime import ONDEMAND_FLAG_KEY
from tests.conftest import seed_fund, seed_report, seed_user

RUNS = "/api/channel-l/runs"


# ---------------------------------------------------------------------------
# 构造辅助
# ---------------------------------------------------------------------------


@pytest.fixture()
def clients(db):
    """单 TestClient + 可切换角色/基金权限（dependency_overrides 为 app 级全局状态）。"""

    def _override_get_db():
        try:
            yield db
        finally:
            pass

    users: dict = {}

    def _as(role: str, fund_codes=None) -> TestClient:
        key = (role, tuple(fund_codes) if fund_codes else None)
        if key not in users:
            real = seed_user(
                db,
                username=f"runs_{role}_{len(users)}",
                role=role,
                allowed_fund_codes=fund_codes,
            )
            users[key] = SimpleNamespace(
                id=real.id,
                username=real.username,
                display_name=real.display_name,
                role=real.role,
                is_active=True,
                allowed_fund_codes=fund_codes,
            )
        app.dependency_overrides[get_current_user] = lambda: users[key]
        return tc

    app.dependency_overrides[get_db] = _override_get_db
    with TestClient(app, raise_server_exceptions=True) as tc:
        yield SimpleNamespace(as_role=_as, users=users)
    app.dependency_overrides.clear()


def _make_skill(db, slug="filter-skill", mode="filter"):
    """published 状态的技能 + v1 版本，返回 (skill, version)。"""
    skill = AuditSkill(
        id=uuid.uuid4(),
        slug=slug,
        name="测试技能",
        description="d",
        mode=mode,
        status="published",
    )
    db.add(skill)
    db.flush()
    ver = AuditSkillVersion(
        id=uuid.uuid4(),
        skill_id=skill.id,
        version=1,
        state="published",
        title="v1",
        system_prompt="sys",
        user_prompt_template="{{issue_title}}",
        config={},
    )
    db.add(ver)
    db.flush()
    skill.published_version_id = ver.id
    db.commit()
    db.refresh(skill)
    db.refresh(ver)
    return skill, ver


def _seed_report(db, code="040008"):
    fund = seed_fund(db, code=code, name=f"基金{code}")
    return seed_report(db, fund)


# ---------------------------------------------------------------------------
# POST /runs —— 202 入队
# ---------------------------------------------------------------------------


def test_create_run_202_queued_shape(db, clients):
    report = _seed_report(db)
    skill, ver = _make_skill(db)
    issue_id = str(uuid.uuid4())

    auditor = clients.as_role("auditor", fund_codes=["040008"])
    resp = auditor.post(
        RUNS,
        json={
            "report_id": str(report.id),
            "slug": "filter-skill",
            "issue_ids": [issue_id],
            "persist": True,
        },
    )
    assert resp.status_code == 202, resp.text
    data = resp.json()
    assert data["status"] == "queued"
    assert data["skill_id"] == str(skill.id)
    assert data["skill_version_id"] == str(ver.id)
    assert data["mode"] == "filter"
    assert data["report_id"] == str(report.id)
    assert data["run_id"]
    # 请求体范围透传到 result_summary.input
    assert data["result_summary"]["input"]["issue_ids"] == [issue_id]
    assert data["result_summary"]["input"]["persist"] is True

    # API 进程绝不执行：台账行保持 queued，trigger=api，created_by 记录触发者
    row = db.get(AuditSkillRun, uuid.UUID(data["run_id"]))
    assert row.status == "queued"
    assert row.trigger == "api"
    assert str(row.created_by) == str(clients.users[("auditor", ("040008",))].id)


def test_create_run_conflict_409_with_active_run_id(db, clients):
    report = _seed_report(db)
    _make_skill(db)
    auditor = clients.as_role("auditor", fund_codes=["040008"])

    first = auditor.post(RUNS, json={"report_id": str(report.id), "slug": "filter-skill"})
    assert first.status_code == 202, first.text

    second = auditor.post(RUNS, json={"report_id": str(report.id), "slug": "filter-skill"})
    assert second.status_code == 409, second.text
    detail = second.json()["detail"]
    assert detail["active_run_id"] == first.json()["run_id"]


def test_skill_version_id_forbidden_for_auditor(db, clients):
    report = _seed_report(db)
    _, ver = _make_skill(db)
    auditor = clients.as_role("auditor", fund_codes=["040008"])

    resp = auditor.post(
        RUNS,
        json={"report_id": str(report.id), "skill_version_id": str(ver.id)},
    )
    assert resp.status_code == 403, resp.text
    assert db.query(AuditSkillRun).count() == 0  # 拒绝时不落行


def test_skill_version_id_allowed_for_rule_admin(db, clients):
    """rule_admin+ 可指定任意版本（试用 draft 版本运行）。"""
    report = _seed_report(db)
    skill, _ = _make_skill(db)
    draft = AuditSkillVersion(
        id=uuid.uuid4(),
        skill_id=skill.id,
        version=2,
        state="draft",
        title="v2-draft",
        system_prompt="sys2",
        user_prompt_template="{{issue_title}}",
        config={},
    )
    db.add(draft)
    db.commit()

    admin = clients.as_role("rule_admin")
    resp = admin.post(
        RUNS,
        json={"report_id": str(report.id), "skill_version_id": str(draft.id)},
    )
    assert resp.status_code == 202, resp.text
    assert resp.json()["skill_version_id"] == str(draft.id)


def test_create_run_nonexistent_report_404(db, clients):
    _make_skill(db)
    for role_client in (
        clients.as_role("admin"),
        clients.as_role("auditor", fund_codes=["040008"]),
    ):
        resp = role_client.post(
            RUNS,
            json={"report_id": str(uuid.uuid4()), "slug": "filter-skill"},
        )
        assert resp.status_code == 404, resp.text


def test_create_run_inaccessible_report_normalized_404(db, clients):
    """无权访问的报告与不存在的报告返回不可区分的 404（反枚举）。"""
    report = _seed_report(db)
    _make_skill(db)
    outsider = clients.as_role("auditor", fund_codes=["OTHER"])

    resp = outsider.post(RUNS, json={"report_id": str(report.id), "slug": "filter-skill"})
    assert resp.status_code == 404, resp.text

    ghost = outsider.post(RUNS, json={"report_id": str(uuid.uuid4()), "slug": "filter-skill"})
    assert ghost.status_code == 404
    assert resp.json() == ghost.json()  # 两种 404 响应体一致，不泄露存在性


def test_create_run_ondemand_disabled_403_no_row(db, clients):
    report = _seed_report(db)
    _make_skill(db)
    db.add(SystemConfig(id=uuid.uuid4(), key=ONDEMAND_FLAG_KEY, value="false"))
    db.commit()

    auditor = clients.as_role("auditor", fund_codes=["040008"])
    resp = auditor.post(RUNS, json={"report_id": str(report.id), "slug": "filter-skill"})
    assert resp.status_code == 403, resp.text  # kill-switch 语义：启动即禁止
    assert resp.json()["detail"]["code"] == "ONDEMAND_DISABLED"
    assert db.query(AuditSkillRun).count() == 0  # 开关禁用不落行


# ---------------------------------------------------------------------------
# GET /runs/{run_id} —— 可见性
# ---------------------------------------------------------------------------


def _create_queued_run(db, clients, report, role="auditor", fund_codes=("040008",)) -> dict:
    client = clients.as_role(role, fund_codes=list(fund_codes) if fund_codes else None)
    resp = client.post(RUNS, json={"report_id": str(report.id), "slug": "filter-skill"})
    assert resp.status_code == 202, resp.text
    return resp.json()


def test_get_run_detail_creator(db, clients):
    report = _seed_report(db)
    _make_skill(db)
    created = _create_queued_run(db, clients, report)

    auditor = clients.as_role("auditor", fund_codes=["040008"])
    resp = auditor.get(f"{RUNS}/{created['run_id']}")
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["run_id"] == created["run_id"]
    assert data["status"] == "queued"
    assert data["progress"] == {"done": 0, "total": 0, "message": ""}
    assert data["skill_id"] and data["mode"] == "filter"  # 技能元数据
    assert "result_summary" in data


def test_get_run_visibility_rules(db, clients):
    """触发者 / rule_admin+ / 对该报告有权的 auditor 可见；其余 404。"""
    report = _seed_report(db)
    _make_skill(db)
    created = _create_queued_run(db, clients, report)

    # 对该报告有权的其他 auditor → 200（不同 fund_codes 元组保证是新用户）
    peer = clients.as_role("auditor", fund_codes=["040008", "050001"])
    assert peer.get(f"{RUNS}/{created['run_id']}").status_code == 200

    # rule_admin → 200
    admin = clients.as_role("rule_admin")
    assert admin.get(f"{RUNS}/{created['run_id']}").status_code == 200

    # 无报告权限的 auditor → 404（反枚举）
    outsider = clients.as_role("auditor", fund_codes=["OTHER"])
    assert outsider.get(f"{RUNS}/{created['run_id']}").status_code == 404

    # 不存在的 run → 404
    assert outsider.get(f"{RUNS}/{uuid.uuid4()}").status_code == 404


# ---------------------------------------------------------------------------
# POST /runs/{run_id}/cancel
# ---------------------------------------------------------------------------


def test_cancel_run_idempotent(db, clients):
    report = _seed_report(db)
    _make_skill(db)
    created = _create_queued_run(db, clients, report)

    auditor = clients.as_role("auditor", fund_codes=["040008"])
    resp = auditor.post(f"{RUNS}/{created['run_id']}/cancel")
    assert resp.status_code == 200, resp.text
    assert resp.json()["status"] == "cancelled"

    # 重复取消：幂等返回当前状态（不报错）
    again = auditor.post(f"{RUNS}/{created['run_id']}/cancel")
    assert again.status_code == 200, again.text
    assert again.json()["status"] == "cancelled"


def test_cancel_requires_creator_or_rule_admin(db, clients):
    report = _seed_report(db)
    _make_skill(db)
    created = _create_queued_run(db, clients, report)

    # 有报告权限但非触发者的 auditor → 403
    peer = clients.as_role("auditor", fund_codes=["040008", "050001"])
    assert peer.post(f"{RUNS}/{created['run_id']}/cancel").status_code == 403

    # rule_admin+ 可取消
    admin = clients.as_role("rule_admin")
    resp = admin.post(f"{RUNS}/{created['run_id']}/cancel")
    assert resp.status_code == 200, resp.text
    assert resp.json()["status"] == "cancelled"


# ---------------------------------------------------------------------------
# GET /runs —— 列表与过滤
# ---------------------------------------------------------------------------


def test_list_runs_scope_and_filters(db, clients):
    report1 = _seed_report(db, code="040008")
    report2 = _seed_report(db, code="050001")
    _make_skill(db)
    both = ["040008", "050001"]

    auditor_a = clients.as_role("auditor", fund_codes=both)
    # A 在 report1 起一运行并取消（释放活跃锁），在 report2 起一运行
    run_a1 = auditor_a.post(RUNS, json={"report_id": str(report1.id), "slug": "filter-skill"})
    assert run_a1.status_code == 202, run_a1.text
    cancel = auditor_a.post(f"{RUNS}/{run_a1.json()['run_id']}/cancel")
    assert cancel.status_code == 200, cancel.text
    run_a2 = auditor_a.post(RUNS, json={"report_id": str(report2.id), "slug": "filter-skill"})
    assert run_a2.status_code == 202, run_a2.text

    # B（同权限）在 report1 起一运行
    auditor_b = clients.as_role("auditor", fund_codes=both + ["099999"])
    run_b1 = auditor_b.post(RUNS, json={"report_id": str(report1.id), "slug": "filter-skill"})
    assert run_b1.status_code == 202, run_b1.text

    # report_id 过滤 + 报告权限：A 看到 report1 的全部运行（含 B 的）
    # （client 共享 TestClient：跨角色交叉请求前须重新 as_role 切换身份）
    resp = clients.as_role("auditor", fund_codes=both).get(
        RUNS, params={"report_id": str(report1.id)}
    )
    assert resp.status_code == 200, resp.text
    ids = {r["run_id"] for r in resp.json()}
    assert ids == {run_a1.json()["run_id"], run_b1.json()["run_id"]}

    # 无 report_id：非管理员仅见本人触发
    mine = clients.as_role("auditor", fund_codes=both).get(RUNS).json()
    assert {r["run_id"] for r in mine} == {run_a1.json()["run_id"], run_a2.json()["run_id"]}

    # status 过滤
    queued = (
        clients.as_role("auditor", fund_codes=both).get(RUNS, params={"status": "queued"}).json()
    )
    assert {r["run_id"] for r in queued} == {run_a2.json()["run_id"]}

    # rule_admin 全量可见
    admin = clients.as_role("rule_admin")
    all_runs = admin.get(RUNS).json()
    assert len(all_runs) == 3

    # 无权限/不存在的 report_id → 404
    outsider = clients.as_role("auditor", fund_codes=["OTHER"])
    assert outsider.get(RUNS, params={"report_id": str(report1.id)}).status_code == 404
    assert admin.get(RUNS, params={"report_id": str(uuid.uuid4())}).status_code == 404
