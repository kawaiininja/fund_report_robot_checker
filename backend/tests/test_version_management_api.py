"""统一规则治理阶段三 步骤 3.6：版本管理 API 端点测试。

验证目标：
1. GET /api/rules/{id}/versions 返回版本历史
2. POST /api/rules/{id}/versions/{vid}/rollback 回滚
3. GET /api/rules/{id}/approvals 返回审批记录
4. 权限校验（versions reviewer+，rollback admin，approvals reviewer+）
5. 勾稽规则详情含 reconciliation_detail
"""
import uuid

import pytest

from app.models.models import UnifiedRule, ReconciliationRule as ReconRuleModel
from app.services.rule_version_service import create_version_snapshot
from tests.conftest import seed_user


def _seed_recon_rule(db, code="API-VER-001"):
    rule = UnifiedRule(
        id=uuid.uuid4(), rule_kind="reconciliation", code=code,
        name=f"API版本_{code}", status="draft", source="db", engine_type="ufa_ast",
        engine_ref="[A] = [B]", severity="warning",
    )
    db.add(rule)
    db.flush()
    sub = ReconRuleModel(
        rule_id=rule.id, recon_scope="current", formula="[A] = [B]",
        raw_formula="[A] = [B]", rule_sheet="当期勾稽", rule_no="T-001",
    )
    db.add(sub)
    db.commit()
    return rule


class TestVersionsAPI:
    """版本历史端点。"""

    def test_list_versions(self, client, db):
        rule = _seed_recon_rule(db)
        create_version_snapshot(db, rule, change_summary="v1")
        create_version_snapshot(db, rule, change_summary="v2")

        resp = client.get(f"/api/rules/{rule.id}/versions")
        assert resp.status_code == 200
        data = resp.json()
        assert data["rule_id"] == str(rule.id)
        assert len(data["versions"]) == 2
        assert data["versions"][0]["version_no"] == 2  # 降序

    def test_list_versions_by_code(self, client, db):
        rule = _seed_recon_rule(db, code="CODE-LOOKUP")
        create_version_snapshot(db, rule)

        resp = client.get("/api/rules/CODE-LOOKUP/versions")
        assert resp.status_code == 200

    def test_list_versions_not_found(self, client, db):
        resp = client.get(f"/api/rules/{uuid.uuid4()}/versions")
        assert resp.status_code == 404

    def test_versions_unauthorized(self, unauthenticated_client, db):
        rule = _seed_recon_rule(db)
        resp = unauthenticated_client.get(f"/api/rules/{rule.id}/versions")
        assert resp.status_code in (401, 403)


class TestRollbackAPI:
    """回滚端点。"""

    def test_rollback_success(self, client, db):
        from tests.conftest import seed_user
        admin = seed_user(db, username="rb_admin", role="admin")

        rule = _seed_recon_rule(db, code="RB-001")
        v1 = create_version_snapshot(db, rule, change_summary="初始")

        # 修改后创建 v2
        rule.engine_ref = "[A] != [B]"
        db.commit()
        v2 = create_version_snapshot(db, rule, change_summary="修改")

        resp = client.post(
            f"/api/rules/{rule.id}/versions/{v1.id}/rollback",
            json={"reason": "公式错误回滚"},
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["version_no"] == 3

    def test_rollback_requires_reason(self, client, db):
        rule = _seed_recon_rule(db, code="RB-NOREASON")
        v1 = create_version_snapshot(db, rule)

        resp = client.post(
            f"/api/rules/{rule.id}/versions/{v1.id}/rollback",
            json={"reason": ""},
        )
        assert resp.status_code == 422

    def test_rollback_reviewer_forbidden(self, reviewer_client, db):
        rule = _seed_recon_rule(db, code="RB-PERM")
        v1 = create_version_snapshot(db, rule)

        resp = reviewer_client.post(
            f"/api/rules/{rule.id}/versions/{v1.id}/rollback",
            json={"reason": "测试"},
        )
        assert resp.status_code == 403


class TestApprovalsAPI:
    """审批记录端点。"""

    def test_list_approvals(self, client, db):
        from app.services.rule_version_service import publish_rule
        r1 = seed_user(db, username="ap_ra", role="rule_admin")
        r2 = seed_user(db, username="ap_rv", role="reviewer")

        rule = _seed_recon_rule(db, code="AP-001")
        publish_rule(db, rule.id, requested_by=r1.id, approved_by=r2.id, reason="发布")

        resp = client.get(f"/api/rules/{rule.id}/approvals")
        assert resp.status_code == 200
        data = resp.json()
        assert len(data) >= 1
        assert data[0]["action"] == "publish"

    def test_approvals_empty(self, client, db):
        rule = _seed_recon_rule(db, code="AP-EMPTY")
        resp = client.get(f"/api/rules/{rule.id}/approvals")
        assert resp.status_code == 200
        assert len(resp.json()) == 0


class TestReconciliationDetail:
    """勾稽规则详情含 reconciliation_detail。"""

    def test_detail_includes_reconciliation(self, client, db):
        rule = _seed_recon_rule(db, code="DET-RECON-001")
        resp = client.get(f"/api/rules/unified/{rule.id}")
        assert resp.status_code == 200
        data = resp.json()
        assert data["reconciliation_detail"] is not None
        assert data["reconciliation_detail"]["formula"] == "[A] = [B]"
        assert data["reconciliation_detail"]["rule_sheet"] == "当期勾稽"
        assert data["reconciliation_detail"]["recon_scope"] == "current"
