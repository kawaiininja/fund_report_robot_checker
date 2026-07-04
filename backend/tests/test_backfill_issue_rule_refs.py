"""统一规则治理阶段四 步骤 4.3：issue 回填脚本测试。"""
import uuid

import pytest

from app.models.models import AuditIssue, UnifiedRule, Rule
from scripts.rule_migration.category_seed import seed_categories
from scripts.rule_migration.issue_backfill import backfill_issues
from tests.conftest import seed_fund, seed_report, seed_rule, seed_issue


class TestBackfillIssueRuleRefs:
    """issue 回填测试。"""

    def test_backfill_matches_by_rule_id(self, db):
        """旧 Rule.id → UnifiedRule.code 匹配。"""
        seed_categories(db)
        # 创建旧 Rule
        old_rule = seed_rule(db, code="BACKFILL-001", name="回填测试")
        # 创建对应 UnifiedRule（同 code）
        ur = UnifiedRule(
            id=uuid.uuid4(), rule_kind="reconciliation", code="BACKFILL-001",
            name="统一回填", status="active", source="db", engine_type="regex",
        )
        db.add(ur)
        db.commit()

        # 创建 issue 引用旧 rule_id
        fund = seed_fund(db)
        report = seed_report(db, fund)
        issue = seed_issue(db, report, rule_id=old_rule.id)

        
        stats = backfill_issues(db)

        assert stats["backfilled"] >= 1
        db.refresh(issue)
        assert issue.unified_rule_id == ur.id

    def test_backfill_idempotent(self, db):
        """已有 unified_rule_id 的不重复回填。"""
        seed_categories(db)
        old_rule = seed_rule(db, code="IDEM-001")
        ur = UnifiedRule(
            id=uuid.uuid4(), rule_kind="reconciliation", code="IDEM-001",
            name="幂等", status="active", source="db", engine_type="regex",
        )
        db.add(ur)
        db.commit()

        fund = seed_fund(db)
        report = seed_report(db, fund)
        issue = seed_issue(db, report, rule_id=old_rule.id)
        # 手动设置 unified_rule_id
        issue.unified_rule_id = ur.id
        db.commit()

        
        stats = backfill_issues(db)

        # 不应再回填
        assert stats["backfilled"] == 0

    def test_backfill_no_match(self, db):
        """无对应 UnifiedRule 的 issue 标记 no_match。"""
        seed_categories(db)
        old_rule = seed_rule(db, code="NOMATCH-001")
        # 不创建对应 UnifiedRule

        fund = seed_fund(db)
        report = seed_report(db, fund)
        seed_issue(db, report, rule_id=old_rule.id)

        
        stats = backfill_issues(db)

        assert stats["no_match"] >= 1

    def test_backfill_rule_version_null(self, db):
        """历史 issue 回填后 rule_version_id 为 null。"""
        seed_categories(db)
        old_rule = seed_rule(db, code="VERNULL-001")
        ur = UnifiedRule(
            id=uuid.uuid4(), rule_kind="reconciliation", code="VERNULL-001",
            name="版本null", status="active", source="db", engine_type="regex",
        )
        db.add(ur)
        db.commit()

        fund = seed_fund(db)
        report = seed_report(db, fund)
        issue = seed_issue(db, report, rule_id=old_rule.id)

        
        backfill_issues(db)

        db.refresh(issue)
        assert issue.unified_rule_id == ur.id
        assert issue.rule_version_id is None  # 历史 issue 无版本
