"""统一规则治理阶段三 步骤 3.2：版本管理服务测试。

验证目标：
1. create_version_snapshot 创建版本快照（含子表完整数据）
2. diff_versions 对比两个版本差异
3. rollback_to_version 以历史快照生成新递增版本（不改历史）
4. publish_rule draft→active（双人原则，提交人≠复核人）
5. disable/enable/archive 状态机
6. validate_status_transition 合法性校验
7. _increment_ruleset_revision 递增全局修订号
8. RuleApproval 审批记录写入
"""
import uuid

import pytest

from app.models.models import (
    UnifiedRule, RuleVersion, RuleApproval, RulesetRevision,
    ReconciliationRule as ReconciliationRuleModel,
)
from app.services.rule_version_service import (
    create_version_snapshot, list_versions, diff_versions,
    rollback_to_version, publish_rule, disable_rule, enable_rule, archive_rule,
    validate_status_transition, get_current_ruleset_revision, list_approvals,
    _increment_ruleset_revision,
)
from tests.conftest import seed_user


def _seed_recon_rule(db, code="VER-TEST-001", formula="[A] == [B]"):
    """创建一条勾稽规则用于版本测试。"""
    rule = UnifiedRule(
        id=uuid.uuid4(),
        rule_kind="reconciliation",
        code=code,
        name=f"版本测试_{code}",
        status="draft",
        source="db",
        engine_type="ufa_ast",
        engine_ref=formula,
    )
    db.add(rule)
    db.flush()

    sub = ReconciliationRuleModel(
        rule_id=rule.id,
        recon_scope="current",
        formula=formula,
        raw_formula=formula,
        rule_sheet="当期勾稽",
        rule_no="T-001",
    )
    db.add(sub)
    db.commit()
    return rule


class TestStatusTransition:
    """状态机校验。"""

    def test_valid_transitions(self):
        assert validate_status_transition("draft", "active") is True
        assert validate_status_transition("active", "deprecated") is True
        assert validate_status_transition("deprecated", "archived") is True
        assert validate_status_transition("deprecated", "active") is True  # 回滚到 active

    def test_invalid_transitions(self):
        assert validate_status_transition("draft", "deprecated") is False
        assert validate_status_transition("archived", "active") is False  # 终态
        assert validate_status_transition("active", "archived") is False  # 需先 deprecated


class TestCreateVersionSnapshot:
    """版本快照创建。"""

    def test_create_snapshot(self, db):
        rule = _seed_recon_rule(db)
        version = create_version_snapshot(db, rule, change_summary="测试快照")

        assert version.version_no == 1
        assert version.snapshot is not None
        assert version.snapshot["code"] == "VER-TEST-001"
        assert version.snapshot["engine_ref"] == "[A] == [B]"
        assert version.snapshot["reconciliation_detail"]["formula"] == "[A] == [B]"
        assert rule.current_version_id == version.id

    def test_version_no_increments(self, db):
        rule = _seed_recon_rule(db)
        v1 = create_version_snapshot(db, rule, change_summary="v1")
        v2 = create_version_snapshot(db, rule, change_summary="v2")

        assert v1.version_no == 1
        assert v2.version_no == 2
        assert rule.current_version_id == v2.id

    def test_snapshot_includes_subtable(self, db):
        rule = _seed_recon_rule(db, formula="[X] == [Y]")
        version = create_version_snapshot(db, rule)

        snap = version.snapshot
        assert "reconciliation_detail" in snap
        assert snap["reconciliation_detail"]["formula"] == "[X] == [Y]"
        assert snap["reconciliation_detail"]["rule_sheet"] == "当期勾稽"


class TestDiffVersions:
    """版本差异对比。"""

    def test_diff_detects_changes(self, db):
        rule = _seed_recon_rule(db, formula="[A] == [B]")
        v1 = create_version_snapshot(db, rule, change_summary="v1")

        # 修改公式
        rule.engine_ref = "[A] != [B]"
        sub = db.query(ReconciliationRuleModel).filter(
            ReconciliationRuleModel.rule_id == rule.id
        ).first()
        sub.formula = "[A] != [B]"
        db.flush()

        v2 = create_version_snapshot(db, rule, change_summary="v2")

        diffs = diff_versions(v1, v2)
        assert "engine_ref" in diffs
        assert diffs["engine_ref"]["old"] == "[A] == [B]"
        assert diffs["engine_ref"]["new"] == "[A] != [B]"

    def test_diff_no_changes(self, db):
        rule = _seed_recon_rule(db)
        v1 = create_version_snapshot(db, rule)
        v2 = create_version_snapshot(db, rule)

        diffs = diff_versions(v1, v2)
        assert len(diffs) == 0


class TestRollback:
    """版本回滚。"""

    def test_rollback_creates_new_version(self, db):
        from tests.conftest import seed_user
        admin = seed_user(db, username="admin_rb", role="admin")

        rule = _seed_recon_rule(db, formula="[A] == [B]")
        v1 = create_version_snapshot(db, rule, change_summary="初始")

        # 修改后创建 v2
        rule.engine_ref = "[A] != [B]"
        db.flush()
        v2 = create_version_snapshot(db, rule, change_summary="修改")

        # 回滚到 v1
        rule, new_version, approval = rollback_to_version(
            db, rule.id, v1.id,
            requested_by=admin.id,
            reason="公式错误，回滚到初始版本",
        )

        # 新版本号应为 3（v1=1, v2=2, rollback=3）
        assert new_version.version_no == 3
        assert rule.current_version_id == new_version.id

        # 新版本快照内容应与 v1 一致
        assert new_version.snapshot["engine_ref"] == "[A] == [B]"

        # v1/v2 历史快照未被修改
        db.refresh(v1)
        db.refresh(v2)
        assert v1.snapshot["engine_ref"] == "[A] == [B]"
        assert v2.snapshot["engine_ref"] == "[A] != [B]"

        # 审批记录
        assert approval.action == "rollback"
        assert approval.status == "approved"

    def test_rollback_increments_ruleset_revision(self, db):
        from tests.conftest import seed_user
        admin = seed_user(db, username="admin_rev", role="admin")

        rule = _seed_recon_rule(db)
        v1 = create_version_snapshot(db, rule)

        rev_before = get_current_ruleset_revision(db)

        rollback_to_version(
            db, rule.id, v1.id,
            requested_by=admin.id,
            reason="测试修订号",
        )

        rev_after = get_current_ruleset_revision(db)
        assert rev_after == rev_before + 1


class TestPublishRule:
    """发布规则 draft→active。"""

    def test_publish_success(self, db):
        from tests.conftest import seed_user
        requester = seed_user(db, username="ra1", role="rule_admin")
        approver = seed_user(db, username="rv1", role="reviewer")

        rule = _seed_recon_rule(db)
        rule, approval = publish_rule(
            db, rule.id,
            requested_by=requester.id,
            approved_by=approver.id,
            reason="首次发布",
        )

        assert rule.status == "active"
        assert approval.action == "publish"
        assert approval.status == "approved"
        assert approval.requested_by == requester.id
        assert approval.approved_by == approver.id

    def test_publish_same_person_rejected(self, db):
        from tests.conftest import seed_user
        user = seed_user(db, username="same_person", role="rule_admin")

        rule = _seed_recon_rule(db)
        with pytest.raises(ValueError, match="双人原则"):
            publish_rule(
                db, rule.id,
                requested_by=user.id,
                approved_by=user.id,
            )

    def test_publish_invalid_status(self, db):
        from tests.conftest import seed_user
        requester = seed_user(db, username="ra2", role="rule_admin")
        approver = seed_user(db, username="rv2", role="reviewer")

        rule = _seed_recon_rule(db)
        rule.status = "archived"
        db.commit()

        with pytest.raises(ValueError, match="非法状态转换"):
            publish_rule(
                db, rule.id,
                requested_by=requester.id,
                approved_by=approver.id,
            )


class TestDisableEnableArchive:
    """禁用/启用/归档。"""

    def test_disable_then_enable(self, db):
        from tests.conftest import seed_user
        r1 = seed_user(db, username="dis_ra", role="rule_admin")
        r2 = seed_user(db, username="dis_rv", role="reviewer")

        rule = _seed_recon_rule(db)
        rule.status = "active"
        db.commit()

        # 禁用
        rule, _ = disable_rule(db, rule.id, requested_by=r1.id, approved_by=r2.id, reason="测试禁用")
        assert rule.enabled is False

        # 启用
        rule, _ = enable_rule(db, rule.id, requested_by=r1.id, approved_by=r2.id, reason="测试启用")
        assert rule.enabled is True

    def test_archive(self, db):
        from tests.conftest import seed_user
        admin = seed_user(db, username="arch_admin", role="admin")

        rule = _seed_recon_rule(db)
        rule.status = "deprecated"
        db.commit()

        rule, approval = archive_rule(db, rule.id, requested_by=admin.id, reason="废弃")
        assert rule.status == "archived"
        assert approval.action == "archive"

    def test_archive_from_active_fails(self, db):
        from tests.conftest import seed_user
        admin = seed_user(db, username="arch_fail", role="admin")

        rule = _seed_recon_rule(db)
        rule.status = "active"
        db.commit()

        with pytest.raises(ValueError, match="非法状态转换"):
            archive_rule(db, rule.id, requested_by=admin.id)


class TestRulesetRevision:
    """全局修订号。"""

    def test_increment(self, db):
        from tests.conftest import seed_user
        user = seed_user(db, username="rev_user", role="admin")

        rev_before = get_current_ruleset_revision(db)
        new_rev = _increment_ruleset_revision(db, user.id, "测试")
        rev_after = get_current_ruleset_revision(db)

        assert new_rev == rev_before + 1
        assert rev_after == new_rev

    def test_increment_multiple(self, db):
        from tests.conftest import seed_user
        user = seed_user(db, username="rev_multi", role="admin")

        r1 = _increment_ruleset_revision(db, user.id, "第一次")
        r2 = _increment_ruleset_revision(db, user.id, "第二次")
        r3 = _increment_ruleset_revision(db, user.id, "第三次")

        assert r2 == r1 + 1
        assert r3 == r2 + 1


class TestListVersionsAndApprovals:
    """版本列表与审批记录查询。"""

    def test_list_versions_descending(self, db):
        rule = _seed_recon_rule(db)
        create_version_snapshot(db, rule, change_summary="v1")
        create_version_snapshot(db, rule, change_summary="v2")

        versions = list_versions(db, rule.id)
        assert len(versions) == 2
        assert versions[0].version_no == 2  # 降序
        assert versions[1].version_no == 1

    def test_list_approvals(self, db):
        from tests.conftest import seed_user
        r1 = seed_user(db, username="la_ra", role="rule_admin")
        r2 = seed_user(db, username="la_rv", role="reviewer")

        rule = _seed_recon_rule(db)
        publish_rule(db, rule.id, requested_by=r1.id, approved_by=r2.id, reason="发布")

        approvals = list_approvals(db, rule.id)
        assert len(approvals) == 1
        assert approvals[0].action == "publish"
