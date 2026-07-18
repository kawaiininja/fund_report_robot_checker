"""版本管理 API（硬切后仅 classification）。"""
import uuid

from app.models.models import UnifiedRule, ClassificationRule
from app.services.rule_version_service import create_version_snapshot
from tests.conftest import seed_user


def _seed_cls_rule(db, code="API-VER-001"):
    rule = UnifiedRule(
        id=uuid.uuid4(),
        rule_kind="classification",
        code=code,
        name=f"API版本_{code}",
        status="draft",
        source="db",
        engine_type="regex",
        engine_ref="report_type",
        severity="warning",
    )
    db.add(rule)
    db.flush()
    db.add(
        ClassificationRule(
            rule_id=rule.id,
            classify_target="report_type",
            keywords={"all": ["年报"]},
            output_value="annual",
            priority=1,
            production_enabled=False,
        )
    )
    db.commit()
    return rule


class TestVersionsAPI:
    def test_list_versions(self, client, db):
        rule = _seed_cls_rule(db)
        create_version_snapshot(db, rule, change_summary="v1")
        create_version_snapshot(db, rule, change_summary="v2")

        resp = client.get(f"/api/rules/{rule.id}/versions")
        assert resp.status_code == 200
        data = resp.json()
        assert data["rule_id"] == str(rule.id)
        assert len(data["versions"]) == 2
        assert data["versions"][0]["version_no"] == 2

    def test_list_versions_not_found(self, client, db):
        resp = client.get(f"/api/rules/{uuid.uuid4()}/versions")
        assert resp.status_code == 404

    def test_versions_unauthorized(self, unauthenticated_client, db):
        rule = _seed_cls_rule(db)
        resp = unauthenticated_client.get(f"/api/rules/{rule.id}/versions")
        assert resp.status_code in (401, 403)


class TestRollbackAPI:
    def test_rollback_success(self, client, db):
        seed_user(db, username="rb_admin", role="admin")
        rule = _seed_cls_rule(db, code="RB-001")
        v1 = create_version_snapshot(db, rule, change_summary="初始")
        rule.name = "改名"
        db.commit()
        create_version_snapshot(db, rule, change_summary="改")

        resp = client.post(
            f"/api/rules/{rule.id}/versions/{v1.id}/rollback",
            json={"reason": "回滚测试"},
        )
        assert resp.status_code == 200


class TestApprovalsAPI:
    def test_list_approvals(self, client, db):
        rule = _seed_cls_rule(db, code="APR-001")
        create_version_snapshot(db, rule)
        resp = client.get(f"/api/rules/{rule.id}/approvals")
        assert resp.status_code == 200
