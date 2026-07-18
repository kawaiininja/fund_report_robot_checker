"""一致性校验脚本测试（硬切后 phase2 检查独立表）。"""
from app.models.models import (
    ClassificationRule,
    ExtElementRule,
    ReconCurrentRule,
)
from scripts.rule_migration.category_seed import seed_categories
from app.services.rule_migration.classification_rule_importer import import_classification_rules
from scripts.rule_migration.validate_consistency import (
    run_validation, check_phase1, check_phase2, _check_classification_dry_run,
)


class TestPhase1Validation:
    def test_phase1_passes_with_seed(self, db):
        seed_categories(db)
        report = check_phase1(db)
        assert report.scope == "phase1"
        assert report.all_passed
        assert report.passed_count == 4

    def test_phase1_fails_without_categories(self, db):
        report = check_phase1(db)
        node_check = next(c for c in report.checks if "21" in c.name)
        assert not node_check.passed


class TestPhase2Validation:
    def test_phase2_fails_without_standalone_data(self, db):
        seed_categories(db)
        report = check_phase2(db)
        ext_check = next(c for c in report.checks if "ext_*" in c.name)
        assert not ext_check.passed
        cls_check = next(c for c in report.checks if "classification_rule" in c.name)
        assert not cls_check.passed

    def test_phase2_passes_with_standalone_and_classification(self, db):
        seed_categories(db)
        db.add(ExtElementRule(report_type="年报", table_name="资产负债表"))
        db.add(ReconCurrentRule(rule_no="1", formula="[A]==[B]"))
        db.commit()
        import_classification_rules(db)

        report = check_phase2(db)
        prod_check = next(c for c in report.checks if "production_enabled" in c.name)
        assert prod_check.passed
        dryrun_check = next(c for c in report.checks if "dry-run" in c.name)
        assert dryrun_check.passed
        shadow_check = next(c for c in report.checks if "影子行" in c.name)
        assert shadow_check.passed

    def test_phase2_fails_on_production_enabled_true(self, db):
        seed_categories(db)
        db.add(ExtElementRule(report_type="年报", table_name="t"))
        db.add(ReconCurrentRule(rule_no="1", formula="[A]==[B]"))
        db.commit()
        import_classification_rules(db)
        sub = db.query(ClassificationRule).first()
        sub.production_enabled = True
        db.commit()

        report = check_phase2(db)
        prod_check = next(c for c in report.checks if "production_enabled" in c.name)
        assert not prod_check.passed


class TestClassificationDryRun:
    def test_dry_run_consistent(self, db):
        seed_categories(db)
        import_classification_rules(db)
        result = _check_classification_dry_run(db)
        assert result.passed

    def test_dry_run_no_rules(self, db):
        result = _check_classification_dry_run(db)
        assert result.passed
        assert "跳过" in result.detail


class TestRunValidation:
    def test_run_all_scopes(self, db):
        seed_categories(db)
        reports = run_validation("all", db)
        assert len(reports) == 2
        assert reports[0].scope == "phase1"
        assert reports[1].scope == "phase2"
