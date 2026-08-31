"""通道 C 文字审核配置 REST API 测试（Task 4）。

覆盖：CRUD happy path、RBAC 矩阵、reason 必填、白名单 code、乐观锁 409、
DELETE 全局行 400、batch-import（≤200 / 重复跳过 / 单次 revision bump）、
prompt-segment 占位符与身份字段保护、exec-params 范围与联动校验、
revision bump + config_change_log、preview 示例占位与保存后生效、reload。
"""

from contextlib import contextmanager
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.security import get_current_user
from app.main import app
from app.models.models import ConfigChangeLog, TextAuditRule
from app.services.rule_version_service import get_current_ruleset_revision
from app.services import text_audit_config_service
from app.services.text_audit_config_service import get_snapshot
from tests.conftest import _TestingSessionLocal, seed_user

BASE = "/api/text-audit-config"


# ---- fixtures ----


@pytest.fixture(autouse=True)
def _patch_snapshot_session():
    """get_snapshot 内部用 SessionLocal 直查库（不经过 get_db）。

    测试里将其替换为共享内存库的 session 工厂，并清缓存保证用例间隔离。
    """
    original = text_audit_config_service.SessionLocal
    text_audit_config_service.SessionLocal = _TestingSessionLocal
    text_audit_config_service.invalidate()
    yield
    text_audit_config_service.SessionLocal = original
    text_audit_config_service.invalidate()


@contextmanager
def _client_as(db: Session, username: str, role: str):
    real_user = seed_user(db, username=username, role=role)

    def _override_get_db():
        try:
            yield db
        finally:
            pass

    mock_user = SimpleNamespace(
        id=real_user.id,
        username=real_user.username,
        display_name=real_user.display_name,
        role=real_user.role,
        is_active=True,
        allowed_fund_codes=getattr(real_user, "allowed_fund_codes", None),
    )
    app.dependency_overrides[get_db] = _override_get_db
    app.dependency_overrides[get_current_user] = lambda: mock_user
    with TestClient(app, raise_server_exceptions=True) as c:
        yield c
    app.dependency_overrides.clear()


@pytest.fixture()
def auditor_client(db: Session):
    with _client_as(db, "auditor_tac", "auditor") as c:
        yield c


@pytest.fixture()
def rule_admin_client(db: Session):
    with _client_as(db, "rule_admin_tac", "rule_admin") as c:
        yield c


@pytest.fixture()
def fund_accountant_client(db: Session):
    with _client_as(db, "accountant_tac", "fund_accountant") as c:
        yield c


def _seed_dimension(db: Session, code: str = "text_compliance", report_type: str = "") -> TextAuditRule:
    row = TextAuditRule(
        rule_type="dimension",
        code=code,
        name="文字表述合规性",
        content="检查是否使用了禁用词",
        default_severity="warning",
        report_type=report_type,
        enabled=True,
        sort_order=2,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def _create_banned_word(client, code: str = "稳赢", report_type: str | None = None) -> dict:
    resp = client.post(
        f"{BASE}/rules",
        json={
            "rule_type": "banned_word",
            "code": code,
            "name": code,
            "content": "绝对化用语",
            "report_type": report_type,
            "reason": "新增禁用词",
        },
    )
    assert resp.status_code == 201, resp.text
    return resp.json()


# ---- RBAC 矩阵 ----


class TestRBAC:
    def test_auditor_can_get_rules(self, auditor_client):
        resp = auditor_client.get(f"{BASE}/rules")
        assert resp.status_code == 200

    def test_fund_accountant_can_get_rules(self, fund_accountant_client):
        resp = fund_accountant_client.get(f"{BASE}/rules")
        assert resp.status_code == 200

    def test_fund_accountant_can_get_preview(self, fund_accountant_client):
        resp = fund_accountant_client.get(f"{BASE}/preview-prompt?section_id=sec1")
        assert resp.status_code == 200

    def test_auditor_cannot_create_rule(self, auditor_client):
        resp = auditor_client.post(
            f"{BASE}/rules",
            json={
                "rule_type": "banned_word",
                "code": "稳赢",
                "name": "稳赢",
                "content": "x",
                "reason": "r",
            },
        )
        assert resp.status_code == 403

    def test_auditor_cannot_put_exec_params(self, auditor_client):
        resp = auditor_client.put(
            f"{BASE}/exec-params",
            json={"updates": [{"key": "section_max_chars", "value": 100}], "reason": "r"},
        )
        assert resp.status_code == 403

    def test_auditor_cannot_reload(self, auditor_client):
        resp = auditor_client.post(f"{BASE}/reload")
        assert resp.status_code == 403


# ---- rules CRUD ----


class TestRulesCRUD:
    def test_create_banned_word_normalizes_report_type(self, rule_admin_client):
        data = _create_banned_word(rule_admin_client, report_type="年报")
        assert data["report_type"] == "annual"
        assert data["code"] == "稳赢"
        assert data["version"] == 1

    def test_create_missing_reason_400(self, rule_admin_client):
        resp = rule_admin_client.post(
            f"{BASE}/rules",
            json={"rule_type": "banned_word", "code": "稳赢", "name": "稳赢", "content": "x"},
        )
        assert resp.status_code == 400

    def test_create_blank_reason_400(self, rule_admin_client):
        resp = rule_admin_client.post(
            f"{BASE}/rules",
            json={
                "rule_type": "banned_word",
                "code": "稳赢",
                "name": "稳赢",
                "content": "x",
                "reason": "   ",
            },
        )
        assert resp.status_code == 400

    def test_create_bad_dimension_code_400_with_whitelist(self, rule_admin_client):
        resp = rule_admin_client.post(
            f"{BASE}/rules",
            json={
                "rule_type": "dimension",
                "code": "not_a_dimension",
                "name": "x",
                "content": "x",
                "reason": "r",
            },
        )
        assert resp.status_code == 400
        assert "disclosure_completeness" in resp.text

    def test_create_bad_section_code_400(self, rule_admin_client):
        resp = rule_admin_client.post(
            f"{BASE}/rules",
            json={
                "rule_type": "section_requirement",
                "code": "sec99",
                "name": "x",
                "content": "x",
                "reason": "r",
            },
        )
        assert resp.status_code == 400
        assert "sec1" in resp.text

    def test_create_bad_report_type_400(self, rule_admin_client):
        resp = rule_admin_client.post(
            f"{BASE}/rules",
            json={
                "rule_type": "banned_word",
                "code": "稳赢",
                "name": "稳赢",
                "content": "x",
                "report_type": "monthly",
                "reason": "r",
            },
        )
        assert resp.status_code == 400

    def test_create_duplicate_409(self, rule_admin_client):
        _create_banned_word(rule_admin_client)
        resp = rule_admin_client.post(
            f"{BASE}/rules",
            json={
                "rule_type": "banned_word",
                "code": "稳赢",
                "name": "稳赢",
                "content": "x",
                "reason": "r",
            },
        )
        assert resp.status_code == 409

    def test_list_marks_effective_and_inherited(self, rule_admin_client, db):
        _seed_dimension(db, code="text_compliance", report_type="")
        # 类型覆盖行
        resp = rule_admin_client.post(
            f"{BASE}/rules",
            json={
                "rule_type": "dimension",
                "code": "text_compliance",
                "name": "年报文字合规",
                "content": "年报专用",
                "report_type": "annual",
                "reason": "覆盖",
            },
        )
        assert resp.status_code == 201

        resp = rule_admin_client.get(f"{BASE}/rules?report_type=annual")
        assert resp.status_code == 200
        items = resp.json()["items"]
        dim_rows = [i for i in items if i["rule_type"] == "dimension"]
        assert len(dim_rows) == 2
        by_type = {i["report_type"]: i for i in dim_rows}
        assert by_type["annual"]["effective"] is True
        assert by_type["annual"]["inherited"] is False
        assert by_type[""]["effective"] is False
        assert by_type[""]["inherited"] is True

    def test_update_rule_ok_bumps_revision_and_logs(self, rule_admin_client, db):
        created = _create_banned_word(rule_admin_client)
        rev_before = get_current_ruleset_revision(db)

        resp = rule_admin_client.put(
            f"{BASE}/rules/{created['id']}",
            json={
                "content": "更新后的禁用原因",
                "expected_version": created["version"],
                "reason": "修订原因",
            },
        )
        assert resp.status_code == 200, resp.text
        assert resp.json()["version"] == created["version"] + 1

        rev_after = get_current_ruleset_revision(db)
        assert rev_after == rev_before + 1

        log = (
            db.query(ConfigChangeLog)
            .filter(
                ConfigChangeLog.table_name == "text_audit_rule",
                ConfigChangeLog.action == "update",
            )
            .first()
        )
        assert log is not None
        assert log.revision_before == rev_before
        assert log.revision_after == rev_after
        assert log.reason == "修订原因"

    def test_update_rule_version_conflict_409(self, rule_admin_client):
        created = _create_banned_word(rule_admin_client)
        resp = rule_admin_client.put(
            f"{BASE}/rules/{created['id']}",
            json={
                "content": "冲突更新",
                "expected_version": created["version"] + 5,
                "reason": "r",
            },
        )
        assert resp.status_code == 409

    def test_update_dimension_code_change_400(self, rule_admin_client, db):
        row = _seed_dimension(db)
        resp = rule_admin_client.put(
            f"{BASE}/rules/{row.id}",
            json={"code": "format_norm", "reason": "r"},
        )
        assert resp.status_code == 400

    def test_update_section_code_change_400(self, rule_admin_client, db):
        row = TextAuditRule(
            rule_type="section_requirement",
            code="sec1",
            name="重要提示",
            content="必须包含承诺",
            report_type="",
        )
        db.add(row)
        db.commit()
        db.refresh(row)
        resp = rule_admin_client.put(
            f"{BASE}/rules/{row.id}",
            json={"code": "sec2", "reason": "r"},
        )
        assert resp.status_code == 400

    def test_update_missing_reason_400(self, rule_admin_client):
        created = _create_banned_word(rule_admin_client)
        resp = rule_admin_client.put(
            f"{BASE}/rules/{created['id']}",
            json={"content": "x"},
        )
        assert resp.status_code == 400

    def test_update_not_found_404(self, rule_admin_client):
        import uuid as _uuid

        resp = rule_admin_client.put(
            f"{BASE}/rules/{_uuid.uuid4()}",
            json={"content": "x", "reason": "r"},
        )
        assert resp.status_code == 404

    def test_delete_global_rule_400(self, rule_admin_client):
        created = _create_banned_word(rule_admin_client)  # report_type=''
        resp = rule_admin_client.delete(
            f"{BASE}/rules/{created['id']}", params={"reason": "r"}
        )
        assert resp.status_code == 400
        assert "enabled" in resp.text

    def test_delete_type_override_ok(self, rule_admin_client):
        created = _create_banned_word(rule_admin_client, code="保本", report_type="annual")
        resp = rule_admin_client.delete(
            f"{BASE}/rules/{created['id']}", params={"reason": "下线"}
        )
        assert resp.status_code == 200
        # 再删一次 → 404
        resp = rule_admin_client.delete(
            f"{BASE}/rules/{created['id']}", params={"reason": "r"}
        )
        assert resp.status_code == 404


# ---- batch-import ----


class TestBatchImport:
    def test_import_words_creates_and_skips(self, rule_admin_client, db):
        _create_banned_word(rule_admin_client, code="稳赢")  # 预置重复
        rev_before = get_current_ruleset_revision(db)

        resp = rule_admin_client.post(
            f"{BASE}/rules/batch-import",
            json={"words": ["稳赢", "保本", "高收益"], "reason": "批量导入"},
        )
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["skipped"] == ["稳赢"]
        assert sorted(body["created"]) == ["保本", "高收益"]

        # 单次 revision bump（预置创建已 +1，本次导入再 +1）
        assert get_current_ruleset_revision(db) == rev_before + 1

        # 仅一条 batch_import 审计
        logs = (
            db.query(ConfigChangeLog)
            .filter(ConfigChangeLog.action == "batch_import")
            .all()
        )
        assert len(logs) == 1
        assert logs[0].table_name == "text_audit_rule"

    def test_import_text_variant(self, rule_admin_client):
        resp = rule_admin_client.post(
            f"{BASE}/rules/batch-import",
            json={"text": "保本\n稳赚，刚兑", "reason": "批量导入"},
        )
        assert resp.status_code == 200
        assert sorted(resp.json()["created"]) == ["保本", "刚兑", "稳赚"]

    def test_import_over_200_400(self, rule_admin_client):
        resp = rule_admin_client.post(
            f"{BASE}/rules/batch-import",
            json={"words": [f"词{i}" for i in range(201)], "reason": "r"},
        )
        assert resp.status_code == 400

    def test_import_empty_400(self, rule_admin_client):
        resp = rule_admin_client.post(
            f"{BASE}/rules/batch-import", json={"words": [], "reason": "r"}
        )
        assert resp.status_code == 400

    def test_import_missing_reason_400(self, rule_admin_client):
        resp = rule_admin_client.post(
            f"{BASE}/rules/batch-import", json={"words": ["保本"]}
        )
        assert resp.status_code == 400

    def test_import_unique_race_goes_to_skipped(self, rule_admin_client, db, monkeypatch):
        """预检查失效（并发竞态）时命中 savepoint/IntegrityError 分支：

        该词入 skipped 不 500，批次继续，整单只 bump 一次 revision。
        """
        _create_banned_word(rule_admin_client, code="稳赢")
        rev_before = get_current_ruleset_revision(db)

        from app.routers import text_audit_config as tac_router

        monkeypatch.setattr(
            tac_router, "_existing_banned_codes", lambda db_, rt: set()
        )

        resp = rule_admin_client.post(
            f"{BASE}/rules/batch-import",
            json={"words": ["稳赢", "保本"], "reason": "批量导入"},
        )
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["created"] == ["保本"]
        assert body["skipped"] == ["稳赢"]

        assert get_current_ruleset_revision(db) == rev_before + 1
        logs = (
            db.query(ConfigChangeLog)
            .filter(ConfigChangeLog.action == "batch_import")
            .all()
        )
        assert len(logs) == 1


# ---- prompt-segments ----


class TestPromptSegments:
    def _create_role_segment(self, client, report_type=None, template="你是审核专家"):
        resp = client.post(
            f"{BASE}/prompt-segments",
            json={
                "segment_key": "role_instruction",
                "template_text": template,
                "report_type": report_type,
                "reason": "配置角色指令",
            },
        )
        assert resp.status_code == 201, resp.text
        return resp.json()

    def test_create_global_and_type_override(self, rule_admin_client):
        global_seg = self._create_role_segment(rule_admin_client)
        assert global_seg["report_type"] == ""

        override = self._create_role_segment(
            rule_admin_client, report_type="annual", template="你是年报审核专家"
        )
        assert override["report_type"] == "annual"

        resp = rule_admin_client.get(f"{BASE}/prompt-segments?report_type=annual")
        assert resp.status_code == 200
        items = resp.json()["items"]
        assert len(items) == 2
        by_type = {i["report_type"]: i for i in items}
        assert by_type["annual"]["template_text"] == "你是年报审核专家"
        assert by_type[""]["template_text"] == "你是审核专家"

    def test_create_dimension_extra_ok(self, rule_admin_client):
        resp = rule_admin_client.post(
            f"{BASE}/prompt-segments",
            json={
                "segment_key": "dimension_extra",
                "dimension_code": "text_compliance",
                "template_text": "重点关注 {dimension_name} 的表述",
                "reason": "r",
            },
        )
        assert resp.status_code == 201, resp.text

    def test_illegal_placeholder_400(self, rule_admin_client):
        resp = rule_admin_client.post(
            f"{BASE}/prompt-segments",
            json={
                "segment_key": "role_instruction",
                "template_text": "你是 {role_name} 专家",
                "reason": "r",
            },
        )
        assert resp.status_code == 400
        assert "占位符" in resp.text or "白名单" in resp.text

    def test_unknown_segment_key_400(self, rule_admin_client):
        resp = rule_admin_client.post(
            f"{BASE}/prompt-segments",
            json={
                "segment_key": "unknown_key",
                "template_text": "x",
                "reason": "r",
            },
        )
        assert resp.status_code == 400

    def test_put_identity_fields_400(self, rule_admin_client):
        seg = self._create_role_segment(rule_admin_client)
        for patch in (
            {"segment_key": "cross_check_instruction"},
            {"dimension_code": "text_compliance"},
            {"report_type": "annual"},
        ):
            resp = rule_admin_client.put(
                f"{BASE}/prompt-segments/{seg['id']}", json={**patch, "reason": "r"}
            )
            assert resp.status_code == 400, patch

    def test_put_template_ok_and_conflict_409(self, rule_admin_client):
        seg = self._create_role_segment(rule_admin_client)
        resp = rule_admin_client.put(
            f"{BASE}/prompt-segments/{seg['id']}",
            json={
                "template_text": "更新后的角色指令",
                "expected_version": seg["version"] + 3,
                "reason": "r",
            },
        )
        assert resp.status_code == 409

        resp = rule_admin_client.put(
            f"{BASE}/prompt-segments/{seg['id']}",
            json={
                "template_text": "更新后的角色指令",
                "expected_version": seg["version"],
                "reason": "r",
            },
        )
        assert resp.status_code == 200
        assert resp.json()["template_text"] == "更新后的角色指令"

    def test_put_illegal_placeholder_400(self, rule_admin_client):
        seg = self._create_role_segment(rule_admin_client)
        resp = rule_admin_client.put(
            f"{BASE}/prompt-segments/{seg['id']}",
            json={"template_text": "包含 {evil} 占位符", "reason": "r"},
        )
        assert resp.status_code == 400

    def test_control_char_400(self, rule_admin_client):
        resp = rule_admin_client.post(
            f"{BASE}/prompt-segments",
            json={
                "segment_key": "role_instruction",
                "template_text": "含控制字符\x00正文",
                "reason": "r",
            },
        )
        assert resp.status_code == 400

    def test_runaway_whitespace_400(self, rule_admin_client):
        # 60 个连续空格 / 60 个连续换行均拒绝（上限 50）
        for template in ("前缀" + " " * 60 + "后缀", "第一行" + "\n" * 60 + "第二行"):
            resp = rule_admin_client.post(
                f"{BASE}/prompt-segments",
                json={
                    "segment_key": "role_instruction",
                    "template_text": template,
                    "reason": "r",
                },
            )
            assert resp.status_code == 400, repr(template[:20])
            assert "空白" in resp.text

    def test_normal_whitespace_ok(self, rule_admin_client):
        resp = rule_admin_client.post(
            f"{BASE}/prompt-segments",
            json={
                "segment_key": "role_instruction",
                "template_text": "你是审核专家。\n请按以下维度检查：\n1. 完整性\n2. 合规性",
                "reason": "r",
            },
        )
        assert resp.status_code == 201, resp.text

    def test_put_runaway_whitespace_400(self, rule_admin_client):
        seg = self._create_role_segment(rule_admin_client)
        resp = rule_admin_client.put(
            f"{BASE}/prompt-segments/{seg['id']}",
            json={"template_text": "角色指令" + "\t" * 60, "reason": "r"},
        )
        assert resp.status_code == 400


# ---- exec-params ----


class TestExecParams:
    def test_get_empty_when_no_rows(self, auditor_client):
        resp = auditor_client.get(f"{BASE}/exec-params")
        assert resp.status_code == 200
        assert resp.json()["items"] == []

    def test_put_upsert_and_reread(self, rule_admin_client, db):
        rev_before = get_current_ruleset_revision(db)
        resp = rule_admin_client.put(
            f"{BASE}/exec-params",
            json={
                "updates": [{"key": "section_max_chars", "value": 5000}],
                "reason": "调小截断长度",
            },
        )
        assert resp.status_code == 200, resp.text
        assert get_current_ruleset_revision(db) == rev_before + 1

        resp = rule_admin_client.get(f"{BASE}/exec-params")
        items = {i["key"]: i for i in resp.json()["items"]}
        assert items["section_max_chars"]["value"] == "5000"
        assert items["section_max_chars"]["report_type"] == ""
        assert items["section_max_chars"]["version"] >= 1

    def test_put_type_override(self, rule_admin_client):
        resp = rule_admin_client.put(
            f"{BASE}/exec-params",
            json={
                "updates": [{"key": "section_max_chars", "value": 3000}],
                "report_type": "annual",
                "reason": "年报更短",
            },
        )
        assert resp.status_code == 200
        resp = rule_admin_client.get(f"{BASE}/exec-params?report_type=annual")
        items = resp.json()["items"]
        assert len(items) == 1
        assert items[0]["key"] == "section_max_chars"
        assert items[0]["value"] == "3000"
        assert items[0]["report_type"] == "annual"
        # 全局视图无此行
        resp = rule_admin_client.get(f"{BASE}/exec-params")
        assert resp.json()["items"] == []

    def test_version_conflict_409_rolls_back_all(self, rule_admin_client, db):
        resp = rule_admin_client.put(
            f"{BASE}/exec-params",
            json={
                "updates": [{"key": "section_max_chars", "value": 5000}],
                "reason": "r",
            },
        )
        assert resp.status_code == 200
        rev_before = get_current_ruleset_revision(db)
        resp = rule_admin_client.put(
            f"{BASE}/exec-params",
            json={
                "updates": [
                    {"key": "section_max_chars", "value": 4000, "expected_version": 999},
                    {"key": "section_timeout_sec", "value": 90},
                ],
                "reason": "r",
            },
        )
        assert resp.status_code == 409
        # 整单回滚：revision 未变、timeout 未写入、原值不动
        assert get_current_ruleset_revision(db) == rev_before
        resp = rule_admin_client.get(f"{BASE}/exec-params")
        items = {i["key"]: i for i in resp.json()["items"]}
        assert items["section_max_chars"]["value"] == "5000"
        assert "section_timeout_sec" not in items

    def test_timeout_linkage_400(self, rule_admin_client):
        # 库中生效 section_timeout_sec=120（内置默认），200 >= 120 → 400
        resp = rule_admin_client.put(
            f"{BASE}/exec-params",
            json={
                "updates": [{"key": "llm_call_timeout_sec", "value": 200}],
                "reason": "r",
            },
        )
        assert resp.status_code == 400

    def test_timeout_linkage_same_request_400(self, rule_admin_client):
        resp = rule_admin_client.put(
            f"{BASE}/exec-params",
            json={
                "updates": [
                    {"key": "section_timeout_sec", "value": 50},
                    {"key": "llm_call_timeout_sec", "value": 50},
                ],
                "reason": "r",
            },
        )
        assert resp.status_code == 400

    def test_range_validation_422(self, rule_admin_client):
        # 范围校验由 Pydantic 承担（设计约束 3）→ 请求体验证失败为 422
        for key, value in (
            ("confidence_downgrade_threshold", 1.5),
            ("confidence_downgrade_threshold", 0),
            ("section_max_chars", 0),
            ("section_max_retries", -1),
            ("cross_check_max_sections", 0),
        ):
            resp = rule_admin_client.put(
                f"{BASE}/exec-params",
                json={"updates": [{"key": key, "value": value}], "reason": "r"},
            )
            assert resp.status_code == 422, (key, value)

    def test_unknown_key_400(self, rule_admin_client):
        resp = rule_admin_client.put(
            f"{BASE}/exec-params",
            json={"updates": [{"key": "no_such_key", "value": 1}], "reason": "r"},
        )
        assert resp.status_code == 400

    def test_missing_reason_400(self, rule_admin_client):
        resp = rule_admin_client.put(
            f"{BASE}/exec-params",
            json={"updates": [{"key": "section_max_chars", "value": 100}]},
        )
        assert resp.status_code == 400


# ---- preview & reload ----


class TestPreviewAndReload:
    def test_preview_contains_sample_constants(self, auditor_client):
        from app.routers.text_audit_config import (
            PREVIEW_SECTION_TEXT,
            PREVIEW_SECTION_TITLE,
        )

        resp = auditor_client.get(f"{BASE}/preview-prompt?section_id=sec3")
        assert resp.status_code == 200
        body = resp.json()
        assert PREVIEW_SECTION_TITLE in body["prompt"]
        assert PREVIEW_SECTION_TEXT in body["prompt"]
        assert body["section_id"] == "sec3"
        assert "revision" in body

    def test_preview_does_not_reflect_saved_banned_word(self, rule_admin_client, db):
        """禁用词已改为正则扫描，不再注入 preview prompt；快照仍应包含该词。"""
        _seed_dimension(db)  # 保证快照从 DB 构建（维度非空）
        text_audit_config_service.invalidate()

        resp = rule_admin_client.get(f"{BASE}/preview-prompt?section_id=sec1")
        assert "稳赢" not in resp.json()["prompt"]

        _create_banned_word(rule_admin_client, code="稳赢")

        resp = rule_admin_client.get(f"{BASE}/preview-prompt?section_id=sec1")
        assert "稳赢" not in resp.json()["prompt"]
        # 快照仍收录新禁用词，供正则扫描使用
        assert "稳赢" in [w.code for w in get_snapshot("").banned_words]

    def test_reload_ok(self, rule_admin_client, db):
        resp = rule_admin_client.post(f"{BASE}/reload")
        assert resp.status_code == 200
        body = resp.json()
        assert body["reloaded"] is True
        assert body["revision"] == get_current_ruleset_revision(db)


# ---- 质量审查修复回归（Important 1/2 + Minor 3/4/5） ----


class TestExecParamsCrossScopeLinkage:
    def test_global_write_validates_override_scopes(self, rule_admin_client, db):
        # ① annual 覆盖 llm=100（全局 section_timeout=120，合法）
        resp = rule_admin_client.put(
            f"{BASE}/exec-params",
            json={
                "updates": [{"key": "llm_call_timeout_sec", "value": 100}],
                "report_type": "annual",
                "reason": "年报调用超时放宽",
            },
        )
        assert resp.status_code == 200, resp.text

        # 全局改 section_timeout=110：annual 生效 100 < 110，仍合法 → 200
        resp = rule_admin_client.put(
            f"{BASE}/exec-params",
            json={
                "updates": [{"key": "section_timeout_sec", "value": 110}],
                "reason": "收紧全局章节超时",
            },
        )
        assert resp.status_code == 200, resp.text

        # ② 全局改 section_timeout=90：全局视角 60<90 通过，但 annual 生效
        # llm=100 >= 90 → 整单 400，错误信息指明 annual
        rev_before = get_current_ruleset_revision(db)
        resp = rule_admin_client.put(
            f"{BASE}/exec-params",
            json={
                "updates": [{"key": "section_timeout_sec", "value": 90}],
                "reason": "进一步收紧",
            },
        )
        assert resp.status_code == 400
        assert "annual" in resp.text
        # 整单回滚：revision 不变、全局行仍是 110
        assert get_current_ruleset_revision(db) == rev_before
        resp = rule_admin_client.get(f"{BASE}/exec-params")
        items = {i["key"]: i for i in resp.json()["items"]}
        assert items["section_timeout_sec"]["value"] == "110"


class TestSegmentDelete:
    def test_delete_type_override_restores_inherit(self, rule_admin_client, db):
        # 全局 + annual 覆盖
        resp = rule_admin_client.post(
            f"{BASE}/prompt-segments",
            json={
                "segment_key": "role_instruction",
                "template_text": "全局角色指令",
                "reason": "r",
            },
        )
        assert resp.status_code == 201
        resp = rule_admin_client.post(
            f"{BASE}/prompt-segments",
            json={
                "segment_key": "role_instruction",
                "template_text": "年报角色指令",
                "report_type": "annual",
                "reason": "r",
            },
        )
        override_id = resp.json()["id"]
        rev_before = get_current_ruleset_revision(db)

        resp = rule_admin_client.delete(
            f"{BASE}/prompt-segments/{override_id}", params={"reason": "恢复继承"}
        )
        assert resp.status_code == 200, resp.text
        assert get_current_ruleset_revision(db) == rev_before + 1
        log = (
            db.query(ConfigChangeLog)
            .filter(
                ConfigChangeLog.table_name == "text_audit_prompt_segment",
                ConfigChangeLog.action == "delete",
            )
            .first()
        )
        assert log is not None

        # 恢复继承：annual 视图只剩全局行
        resp = rule_admin_client.get(f"{BASE}/prompt-segments?report_type=annual")
        items = resp.json()["items"]
        assert len(items) == 1
        assert items[0]["report_type"] == ""

        # 再删 → 404
        resp = rule_admin_client.delete(
            f"{BASE}/prompt-segments/{override_id}", params={"reason": "r"}
        )
        assert resp.status_code == 404

    def test_delete_global_segment_400(self, rule_admin_client):
        resp = rule_admin_client.post(
            f"{BASE}/prompt-segments",
            json={
                "segment_key": "role_instruction",
                "template_text": "全局角色指令",
                "reason": "r",
            },
        )
        seg_id = resp.json()["id"]
        resp = rule_admin_client.delete(
            f"{BASE}/prompt-segments/{seg_id}", params={"reason": "r"}
        )
        assert resp.status_code == 400

    def test_delete_segment_auditor_403(self, auditor_client):
        import uuid as _uuid

        resp = auditor_client.delete(
            f"{BASE}/prompt-segments/{_uuid.uuid4()}", params={"reason": "r"}
        )
        assert resp.status_code == 403


class TestExecParamDelete:
    def _put_annual_override(self, client, key="section_max_chars", value=3000):
        resp = client.put(
            f"{BASE}/exec-params",
            json={
                "updates": [{"key": key, "value": value}],
                "report_type": "annual",
                "reason": "年报覆盖",
            },
        )
        assert resp.status_code == 200, resp.text

    def test_delete_type_override_restores_inherit(self, rule_admin_client, db):
        self._put_annual_override(rule_admin_client)
        rev_before = get_current_ruleset_revision(db)

        resp = rule_admin_client.delete(
            f"{BASE}/exec-params/section_max_chars",
            params={"report_type": "annual", "reason": "恢复继承"},
        )
        assert resp.status_code == 200, resp.text
        assert resp.json()["report_type"] == "annual"
        assert get_current_ruleset_revision(db) == rev_before + 1
        log = (
            db.query(ConfigChangeLog)
            .filter(
                ConfigChangeLog.table_name == "text_audit_config",
                ConfigChangeLog.action == "delete",
            )
            .first()
        )
        assert log is not None

        # 恢复继承：annual 视图无该行
        resp = rule_admin_client.get(f"{BASE}/exec-params?report_type=annual")
        assert resp.json()["items"] == []

        # 再删 → 404
        resp = rule_admin_client.delete(
            f"{BASE}/exec-params/section_max_chars",
            params={"report_type": "annual", "reason": "r"},
        )
        assert resp.status_code == 404

    def test_delete_global_scope_400(self, rule_admin_client, db):
        # 建一个全局行
        resp = rule_admin_client.put(
            f"{BASE}/exec-params",
            json={
                "updates": [{"key": "section_max_chars", "value": 5000}],
                "reason": "r",
            },
        )
        assert resp.status_code == 200
        # report_type 缺省 / 显式空 → 400
        for params in ({"reason": "r"}, {"report_type": "", "reason": "r"}):
            resp = rule_admin_client.delete(
                f"{BASE}/exec-params/section_max_chars", params=params
            )
            assert resp.status_code == 400, params

    def test_delete_unknown_key_400(self, rule_admin_client):
        resp = rule_admin_client.delete(
            f"{BASE}/exec-params/no_such_key",
            params={"report_type": "annual", "reason": "r"},
        )
        assert resp.status_code == 400

    def test_delete_bad_report_type_400(self, rule_admin_client):
        resp = rule_admin_client.delete(
            f"{BASE}/exec-params/section_max_chars",
            params={"report_type": "monthly", "reason": "r"},
        )
        assert resp.status_code == 400

    def test_delete_missing_reason_400(self, rule_admin_client):
        resp = rule_admin_client.delete(
            f"{BASE}/exec-params/section_max_chars",
            params={"report_type": "annual"},
        )
        assert resp.status_code == 400


class TestNoOpPut:
    def test_rule_noop_put_400(self, rule_admin_client, db):
        created = _create_banned_word(rule_admin_client)
        rev_before = get_current_ruleset_revision(db)
        resp = rule_admin_client.put(
            f"{BASE}/rules/{created['id']}",
            json={"content": "绝对化用语", "reason": "r"},  # 与现有值一致
        )
        assert resp.status_code == 400
        assert "NO_CHANGES" in resp.text
        assert get_current_ruleset_revision(db) == rev_before

    def test_segment_noop_put_400(self, rule_admin_client, db):
        resp = rule_admin_client.post(
            f"{BASE}/prompt-segments",
            json={
                "segment_key": "role_instruction",
                "template_text": "角色指令",
                "reason": "r",
            },
        )
        seg = resp.json()
        rev_before = get_current_ruleset_revision(db)
        resp = rule_admin_client.put(
            f"{BASE}/prompt-segments/{seg['id']}",
            json={"template_text": "角色指令", "reason": "r"},
        )
        assert resp.status_code == 400
        assert "NO_CHANGES" in resp.text
        assert get_current_ruleset_revision(db) == rev_before


class TestPreviewSectionId:
    def test_bad_section_id_400(self, auditor_client):
        for section_id in ("sec0", "sec8", "sec99", "abc"):
            resp = auditor_client.get(f"{BASE}/preview-prompt?section_id={section_id}")
            assert resp.status_code == 400, section_id

    def test_valid_section_id_200(self, auditor_client):
        resp = auditor_client.get(f"{BASE}/preview-prompt?section_id=sec7")
        assert resp.status_code == 200


class TestNameHandling:
    def test_create_blank_name_400(self, rule_admin_client):
        resp = rule_admin_client.post(
            f"{BASE}/rules",
            json={
                "rule_type": "banned_word",
                "code": "稳赢",
                "name": "   ",
                "content": "x",
                "reason": "r",
            },
        )
        assert resp.status_code == 400

    def test_update_name_stripped(self, rule_admin_client):
        created = _create_banned_word(rule_admin_client)
        resp = rule_admin_client.put(
            f"{BASE}/rules/{created['id']}",
            json={"name": "  新名字  ", "reason": "r"},
        )
        assert resp.status_code == 200
        assert resp.json()["name"] == "新名字"

    def test_update_blank_name_400(self, rule_admin_client):
        created = _create_banned_word(rule_admin_client)
        resp = rule_admin_client.put(
            f"{BASE}/rules/{created['id']}",
            json={"name": "   ", "reason": "r"},
        )
        assert resp.status_code == 400


class TestExecParamDeleteLinkage:
    def test_delete_override_breaking_invariant_400(self, rule_admin_client, db):
        """复现序列：全局 llm=100 → annual section=150 → annual llm=140 →
        删 annual section 覆盖行 → 回落后 llm=140 >= section=120，必须 400。
        """
        # ① 全局 llm_call_timeout_sec=100
        resp = rule_admin_client.put(
            f"{BASE}/exec-params",
            json={
                "updates": [{"key": "llm_call_timeout_sec", "value": 100}],
                "reason": "全局放宽调用超时",
            },
        )
        assert resp.status_code == 200, resp.text
        # ② annual section_timeout_sec=150
        resp = rule_admin_client.put(
            f"{BASE}/exec-params",
            json={
                "updates": [{"key": "section_timeout_sec", "value": 150}],
                "report_type": "annual",
                "reason": "年报章节超时放宽",
            },
        )
        assert resp.status_code == 200, resp.text
        # ③ annual llm_call_timeout_sec=140（140 < 150 合法）
        resp = rule_admin_client.put(
            f"{BASE}/exec-params",
            json={
                "updates": [{"key": "llm_call_timeout_sec", "value": 140}],
                "report_type": "annual",
                "reason": "年报调用超时放宽",
            },
        )
        assert resp.status_code == 200, resp.text

        # ④ 删除 annual section_timeout 覆盖行 → 回落全局 120，140 >= 120 → 400
        rev_before = get_current_ruleset_revision(db)
        resp = rule_admin_client.delete(
            f"{BASE}/exec-params/section_timeout_sec",
            params={"report_type": "annual", "reason": "恢复继承"},
        )
        assert resp.status_code == 400
        assert "section_timeout_sec" in resp.text
        # 行未删除、revision 未变
        assert get_current_ruleset_revision(db) == rev_before
        resp = rule_admin_client.get(f"{BASE}/exec-params?report_type=annual")
        keys = {i["key"] for i in resp.json()["items"]}
        assert "section_timeout_sec" in keys

    def test_delete_override_safe_still_ok(self, rule_admin_client):
        """删除不触碰联动不变量的覆盖行仍正常（回落后 100 < 150）。"""
        rule_admin_client.put(
            f"{BASE}/exec-params",
            json={
                "updates": [{"key": "llm_call_timeout_sec", "value": 100}],
                "reason": "r",
            },
        )
        rule_admin_client.put(
            f"{BASE}/exec-params",
            json={
                "updates": [{"key": "section_timeout_sec", "value": 150}],
                "report_type": "annual",
                "reason": "r",
            },
        )
        resp = rule_admin_client.delete(
            f"{BASE}/exec-params/section_timeout_sec",
            params={"report_type": "annual", "reason": "恢复继承"},
        )
        assert resp.status_code == 200, resp.text
