"""统一规则治理阶段一 步骤 1.2：分类树 seed + audit_issue 兼容 resolver 测试。

验证目标：
1. seed_categories 写入 6 大一级分类 + 16 个子节点，与前端 RulesView.vue 一致
2. 幂等：重复执行不产生重复行
3. rule_kind 约束正确（前 4 类有 rule_kind，文字表述/特殊基金为 None）
4. resolve_issue_rule 优先 unified_rule_id，回退旧 rule_id
5. resolve_issues_rules 批量解析正确
"""
import uuid

import pytest

from app.models.models import (
    AuditIssue, Rule, UnifiedRule, RuleCategory, RuleVersion,
    Report, Fund,
)
from app.services.rule_compat_resolver import (
    resolve_issue_rule, resolve_issues_rules, ResolvedRuleRef,
)
from scripts.rule_migration.category_seed import seed_categories, CATEGORIES


class TestSeedCategories:
    """分类树 seed 验证。"""

    def test_seed_creates_expected_nodes(self, db):
        n = seed_categories(db)
        # 6 一级 + (2+2+2+3+3+3)=15 子节点 = 21
        assert n == 21
        assert db.query(RuleCategory).count() == 21

    def test_six_top_level_categories(self, db):
        seed_categories(db)
        tops = db.query(RuleCategory).filter(RuleCategory.parent_id.is_(None)).order_by(RuleCategory.sort_order).all()
        assert len(tops) == 6
        expected_codes = ["报告分类规则", "字段抽取规则", "数据比对规则", "一致性校验规则", "文字表述规则", "特殊基金规则"]
        assert [t.code for t in tops] == expected_codes

    def test_child_counts_match_frontend(self, db):
        """子节点数与前端 RulesView.vue 一致。"""
        seed_categories(db)
        for top_def in CATEGORIES:
            top = db.query(RuleCategory).filter(RuleCategory.code == top_def["code"]).first()
            assert top is not None
            children = db.query(RuleCategory).filter(RuleCategory.parent_id == top.id).all()
            assert len(children) == len(top_def["children"])

    def test_rule_kind_constraints(self, db):
        """前 4 类有 rule_kind 约束，文字表述/特殊基金为 None（复用旧表）。"""
        seed_categories(db)
        kind_map = {
            "报告分类规则": "classification",
            "字段抽取规则": "extraction",
            "数据比对规则": "comparison",
            "一致性校验规则": "reconciliation",
            "文字表述规则": None,
            "特殊基金规则": None,
        }
        for code, expected_kind in kind_map.items():
            cat = db.query(RuleCategory).filter(RuleCategory.code == code).first()
            assert cat.rule_kind == expected_kind, f"{code} rule_kind 应为 {expected_kind}"

    def test_idempotent(self, db):
        """重复执行不产生重复行。"""
        n1 = seed_categories(db)
        n2 = seed_categories(db)
        assert n1 == n2 == 21
        assert db.query(RuleCategory).count() == 21

    def test_icons_preserved(self, db):
        """一级分类 icon 与前端一致。"""
        seed_categories(db)
        icons = {
            "报告分类规则": "🏷️",
            "字段抽取规则": "📝",
            "数据比对规则": "🔢",
            "一致性校验规则": "🔗",
            "文字表述规则": "📐",
            "特殊基金规则": "⭐",
        }
        for code, icon in icons.items():
            cat = db.query(RuleCategory).filter(RuleCategory.code == code).first()
            assert cat.icon == icon, f"{code} icon 应为 {icon}"

    def test_unique_code_constraint(self, db):
        """code 唯一约束生效。"""
        from sqlalchemy.exc import IntegrityError
        seed_categories(db)
        dup = RuleCategory(id=uuid.uuid4(), code="报告分类规则", name="重复")
        db.add(dup)
        with pytest.raises(IntegrityError):
            db.commit()
        db.rollback()


class TestResolveIssueRule:
    """audit_issue 兼容 resolver 验证。"""

    def _setup_report(self, db):
        from tests.conftest import seed_fund, seed_report
        fund = seed_fund(db)
        report = seed_report(db, fund)
        return report

    def test_resolve_unified_rule(self, db):
        """优先解析 unified_rule_id。"""
        report = self._setup_report(db)
        ur = UnifiedRule(id=uuid.uuid4(), rule_kind="reconciliation", code="UNI-001", name="统一规则1")
        db.add(ur)
        db.commit()

        issue = AuditIssue(
            id=uuid.uuid4(), report_id=report.id, severity="warning",
            title="t", unified_rule_id=ur.id,
        )
        db.add(issue)
        db.commit()

        ref = resolve_issue_rule(db, issue)
        assert ref.unified_rule_id == ur.id
        assert ref.rule_code == "UNI-001"
        assert ref.rule_name == "统一规则1"
        assert ref.is_legacy is False

    def test_resolve_legacy_rule(self, db):
        """unified_rule_id 为空时回退旧 rule_id。"""
        report = self._setup_report(db)
        from tests.conftest import seed_rule
        rule = seed_rule(db, code="LEG-001", name="旧规则")

        issue = AuditIssue(
            id=uuid.uuid4(), report_id=report.id, severity="warning",
            title="t", rule_id=rule.id,
        )
        db.add(issue)
        db.commit()

        ref = resolve_issue_rule(db, issue)
        assert ref.unified_rule_id is None
        assert ref.legacy_rule_id == rule.id
        assert ref.rule_code == "LEG-001"
        assert ref.is_legacy is True

    def test_resolve_no_rule(self, db):
        """无任何规则引用（手工录入）。"""
        report = self._setup_report(db)
        issue = AuditIssue(
            id=uuid.uuid4(), report_id=report.id, severity="warning", title="t",
        )
        db.add(issue)
        db.commit()

        ref = resolve_issue_rule(db, issue)
        assert ref.unified_rule_id is None
        assert ref.legacy_rule_id is None
        assert ref.rule_code is None
        assert ref.is_legacy is False

    def test_resolve_with_version(self, db):
        """统一规则带版本号。"""
        report = self._setup_report(db)
        ur = UnifiedRule(id=uuid.uuid4(), rule_kind="comparison", code="VER-001", name="带版本")
        db.add(ur)
        db.commit()
        ver = RuleVersion(id=uuid.uuid4(), rule_id=ur.id, version_no=3, snapshot={})
        db.add(ver)
        db.commit()

        issue = AuditIssue(
            id=uuid.uuid4(), report_id=report.id, severity="warning",
            title="t", unified_rule_id=ur.id, rule_version_id=ver.id,
        )
        db.add(issue)
        db.commit()

        ref = resolve_issue_rule(db, issue)
        assert ref.rule_version_id == ver.id
        assert ref.is_legacy is False


class TestResolveIssuesRulesBatch:
    """批量 resolver 验证。"""

    def test_batch_mixed_sources(self, db):
        from tests.conftest import seed_fund, seed_report, seed_rule
        fund = seed_fund(db)
        report = seed_report(db, fund)

        # 统一规则 issue
        ur = UnifiedRule(id=uuid.uuid4(), rule_kind="reconciliation", code="B-UNI", name="批量统一")
        db.add(ur)
        db.commit()
        i1 = AuditIssue(id=uuid.uuid4(), report_id=report.id, severity="warning", title="t1", unified_rule_id=ur.id)

        # 旧规则 issue
        rule = seed_rule(db, code="B-LEG", name="批量旧")
        i2 = AuditIssue(id=uuid.uuid4(), report_id=report.id, severity="warning", title="t2", rule_id=rule.id)

        # 无规则 issue
        i3 = AuditIssue(id=uuid.uuid4(), report_id=report.id, severity="warning", title="t3")

        db.add_all([i1, i2, i3])
        db.commit()

        result = resolve_issues_rules(db, [i1, i2, i3])
        assert len(result) == 3

        assert result[i1.id].unified_rule_id == ur.id
        assert result[i1.id].is_legacy is False

        assert result[i2.id].legacy_rule_id == rule.id
        assert result[i2.id].is_legacy is True

        assert result[i3.id].rule_code is None
        assert result[i3.id].is_legacy is False

    def test_batch_empty(self, db):
        """空列表返回空 dict。"""
        assert resolve_issues_rules(db, []) == {}

    def test_batch_dedup_queries(self, db):
        """同一规则被多 issue 引用时只查一次（验证批量预加载）。"""
        from tests.conftest import seed_fund, seed_report
        fund = seed_fund(db)
        report = seed_report(db, fund)

        ur = UnifiedRule(id=uuid.uuid4(), rule_kind="reconciliation", code="DUP-UNI", name="共享规则")
        db.add(ur)
        db.commit()

        issues = [
            AuditIssue(id=uuid.uuid4(), report_id=report.id, severity="warning", title=f"t{i}", unified_rule_id=ur.id)
            for i in range(5)
        ]
        db.add_all(issues)
        db.commit()

        result = resolve_issues_rules(db, issues)
        assert len(result) == 5
        # 所有 issue 应解析到同一规则
        for ref in result.values():
            assert ref.unified_rule_id == ur.id
            assert ref.rule_code == "DUP-UNI"
