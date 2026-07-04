"""统一规则治理阶段二 步骤 2.4：一致性校验脚本测试。

验证目标：
1. phase1 校验：分类树 21 节点 / 6 大一级 / audit_issue 兼容字段 / unified_rule 可查询
2. phase2 校验：提取规则落库 / fingerprint 完整 / 子表 1:1 / 分类规则 production_enabled=false / dry-run 一致性
3. 黄金用例集目录检查
4. 无数据时给出明确提示
"""
import uuid

import pytest

from app.models.models import UnifiedRule, ExtractionRule, ClassificationRule
from scripts.rule_migration.category_seed import seed_categories
from app.services.rule_migration.extraction_rule_importer import import_extraction_rules_from_ufa
from app.services.rule_migration.classification_rule_importer import import_classification_rules
from scripts.rule_migration.validate_consistency import (
    run_validation, check_phase1, check_phase2, _check_classification_dry_run,
)
from tests.helpers_ufa import make_ufa_extraction_rules


class TestPhase1Validation:
    """阶段一校验。"""

    def test_phase1_passes_with_seed(self, db):
        seed_categories(db)
        report = check_phase1(db)

        assert report.scope == "phase1"
        assert report.all_passed
        assert report.passed_count == 4

    def test_phase1_fails_without_categories(self, db):
        """无分类树时校验失败。"""
        report = check_phase1(db)
        # 分类树节点数 != 21
        node_check = next(c for c in report.checks if "21" in c.name)
        assert not node_check.passed


class TestPhase2Validation:
    """阶段二校验。"""

    def test_phase2_fails_without_imports(self, db):
        """未导入规则时校验失败（提示运行导入脚本）。"""
        seed_categories(db)
        report = check_phase2(db)

        ext_check = next(c for c in report.checks if "extraction_rule" in c.name)
        assert not ext_check.passed
        assert "003_import" in ext_check.detail

        cls_check = next(c for c in report.checks if "classification_rule" in c.name)
        assert not cls_check.passed

    def test_phase2_passes_after_imports(self, db):
        """导入提取规则 + 分类规则后校验通过。"""
        seed_categories(db)
        # 导入提取规则
        ufa_rules = make_ufa_extraction_rules()
        import_extraction_rules_from_ufa(db, ufa_rules)
        # 导入分类规则
        import_classification_rules(db)

        report = check_phase2(db)

        # production_enabled 检查应通过
        prod_check = next(c for c in report.checks if "production_enabled" in c.name)
        assert prod_check.passed

        # dry-run 一致性检查应通过
        dryrun_check = next(c for c in report.checks if "dry-run" in c.name)
        assert dryrun_check.passed

    def test_phase2_fails_on_production_enabled_true(self, db):
        """production_enabled=true 违反红线时校验失败。"""
        seed_categories(db)
        import_classification_rules(db)

        # 手动设置一条 production_enabled=true
        sub = db.query(ClassificationRule).first()
        sub.production_enabled = True
        db.commit()

        report = check_phase2(db)
        prod_check = next(c for c in report.checks if "production_enabled" in c.name)
        assert not prod_check.passed
        assert "1 条已启用生产" in prod_check.detail

    def test_extraction_fingerprint_completeness(self, db):
        """提取规则 fingerprint 完整性。"""
        seed_categories(db)
        ufa_rules = make_ufa_extraction_rules()
        import_extraction_rules_from_ufa(db, ufa_rules)

        report = check_phase2(db)
        fp_check = next(c for c in report.checks if "fingerprint" in c.name)
        assert fp_check.passed

    def test_extraction_subtable_completeness(self, db):
        """提取规则子表 1:1 完整。"""
        seed_categories(db)
        ufa_rules = make_ufa_extraction_rules()
        import_extraction_rules_from_ufa(db, ufa_rules)

        report = check_phase2(db)
        sub_check = next(c for c in report.checks if "1:1" in c.name)
        assert sub_check.passed


class TestClassificationDryRun:
    """分类规则 dry-run 一致性检查。"""

    def test_dry_run_consistent(self, db):
        seed_categories(db)
        import_classification_rules(db)
        result = _check_classification_dry_run(db)
        assert result.passed
        assert "一致" in result.detail

    def test_dry_run_no_rules(self, db):
        """无分类规则时跳过。"""
        result = _check_classification_dry_run(db)
        assert result.passed
        assert "跳过" in result.detail


class TestRunValidation:
    """run_validation 集成。"""

    def test_run_all_scopes(self, db):
        seed_categories(db)
        reports = run_validation("all", db)
        assert len(reports) == 2
        assert reports[0].scope == "phase1"
        assert reports[1].scope == "phase2"

    def test_run_phase1_only(self, db):
        seed_categories(db)
        reports = run_validation("phase1", db)
        assert len(reports) == 1
        assert reports[0].scope == "phase1"
