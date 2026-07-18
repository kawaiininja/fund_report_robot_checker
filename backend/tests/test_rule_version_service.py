"""版本管理服务测试（硬切后仅 classification）。"""
import uuid

import pytest

from app.models.models import (
    UnifiedRule, RuleVersion, RuleApproval, RulesetRevision,
    ClassificationRule,
)
from app.services.rule_version_service import (
    create_version_snapshot, list_versions, diff_versions,
    rollback_to_version, publish_rule, disable_rule, enable_rule, archive_rule,
    validate_status_transition, get_current_ruleset_revision, list_approvals,
    _increment_ruleset_revision,
)
from tests.conftest import seed_user


def _seed_cls_rule(db, code="VER-CLS-001"):
    rule = UnifiedRule(
        id=uuid.uuid4(),
        rule_kind="classification",
        code=code,
        name=f"版本测试_{code}",
        status="draft",
        source="db",
        engine_type="regex",
        engine_ref="report_type",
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


class TestStatusTransition:
    def test_valid_transitions(self):
        assert validate_status_transition("draft", "active") is True
        assert validate_status_transition("active", "deprecated") is True
        assert validate_status_transition("deprecated", "archived") is True
        assert validate_status_transition("deprecated", "active") is True

    def test_invalid_transitions(self):
        assert validate_status_transition("draft", "deprecated") is False
        assert validate_status_transition("archived", "active") is False
        assert validate_status_transition("active", "archived") is False


class TestCreateVersionSnapshot:
    def test_create_snapshot(self, db):
        rule = _seed_cls_rule(db)
        version = create_version_snapshot(db, rule, change_summary="测试快照")

        assert version.version_no == 1
        assert version.snapshot is not None
        assert version.snapshot["code"] == "VER-CLS-001"
        assert version.snapshot["classification_detail"]["output_value"] == "annual"
        assert rule.current_version_id == version.id

    def test_version_no_increments(self, db):
        rule = _seed_cls_rule(db)
        v1 = create_version_snapshot(db, rule, change_summary="v1")
        v2 = create_version_snapshot(db, rule, change_summary="v2")
        assert v1.version_no == 1
        assert v2.version_no == 2

    def test_shadow_kind_rejected(self, db):
        rule = UnifiedRule(
            id=uuid.uuid4(),
            rule_kind="reconciliation",
            code="VER-SHADOW",
            name="影子",
            status="draft",
            source="db",
            engine_type="ufa_ast",
        )
        db.add(rule)
        db.commit()
        with pytest.raises(ValueError, match="迁出"):
            create_version_snapshot(db, rule)


class TestDiffVersions:
    def test_diff_detects_changes(self, db):
        rule = _seed_cls_rule(db)
        v1 = create_version_snapshot(db, rule, change_summary="v1")
        rule.name = "改名后"
        db.flush()
        v2 = create_version_snapshot(db, rule, change_summary="v2")
        diffs = diff_versions(v1, v2)
        assert "name" in diffs


class TestRollback:
    def test_rollback_creates_new_version(self, db):
        admin = seed_user(db, username="ver_admin", role="admin")
        rule = _seed_cls_rule(db, code="RB-CLS")
        v1 = create_version_snapshot(db, rule, change_summary="初始")
        rule.name = "改过"
        create_version_snapshot(db, rule, change_summary="改")
        _, new_v, approval = rollback_to_version(
            db, rule.id, v1.id, requested_by=admin.id, reason="回滚测试"
        )
        assert new_v.version_no == 3
        assert approval.action == "rollback"

    def test_rollback_shadow_rejected(self, db):
        admin = seed_user(db, username="ver_admin2", role="admin")
        rule = UnifiedRule(
            id=uuid.uuid4(),
            rule_kind="extraction",
            code="RB-EXT",
            name="影子提取",
            status="active",
            source="db",
            engine_type="regex",
        )
        db.add(rule)
        db.commit()
        with pytest.raises(ValueError, match="迁出"):
            rollback_to_version(
                db, rule.id, uuid.uuid4(), requested_by=admin.id, reason="x"
            )


class TestPublishDisable:
    def test_publish_and_disable(self, db):
        requester = seed_user(db, username="pub_req", role="rule_admin")
        reviewer = seed_user(db, username="pub_rev", role="reviewer")
        rule = _seed_cls_rule(db, code="PUB-CLS")
        create_version_snapshot(db, rule)
        publish_rule(db, rule.id, requested_by=requester.id, approved_by=reviewer.id)
        db.refresh(rule)
        assert rule.status == "active"
        assert rule.enabled is True
        disable_rule(db, rule.id, requested_by=requester.id, approved_by=reviewer.id)
        db.refresh(rule)
        assert rule.enabled is False


class TestRulesetRevision:
    def test_increment(self, db):
        admin = seed_user(db, username="rev_admin", role="admin")
        before = get_current_ruleset_revision(db)
        _increment_ruleset_revision(db, admin.id, "test")
        after = get_current_ruleset_revision(db)
        assert after == (before or 0) + 1
