"""Excel vs 独立勾稽表差异校验测试。"""
from unittest.mock import patch

from app.models.models import ReconCurrentRule, ReconCrossRule
from scripts.rule_migration.validate_excel_vs_db import (
    run_diff, load_db_rules,
)


def _seed_raw(db, rule_no="G-001", formula="[A] == [B]", sheet="当期勾稽"):
    model = ReconCurrentRule if sheet == "当期勾稽" else ReconCrossRule
    db.add(model(rule_no=rule_no, formula=formula))
    db.commit()


class TestLoadDbRules:
    def test_load_from_raw_tables(self, db):
        _seed_raw(db, rule_no="LD-001", formula="[A] == [B]")
        _seed_raw(db, rule_no="LD-002", formula="[C] == [D]", sheet="跨期勾稽")
        rules = load_db_rules(db)
        assert ("当期勾稽", "LD-001") in rules
        assert ("跨期勾稽", "LD-002") in rules


class TestRunDiff:
    def test_no_diff_when_identical(self, db):
        formula = "[资产总计] = [负债合计] + [所有者权益合计]"
        _seed_raw(db, rule_no="G-001", formula=formula)
        excel_rules = {
            ("当期勾稽", "G-001"): {
                "formula": formula,
                "raw_formula": formula,
                "rule_sheet": "当期勾稽",
                "rule_no": "G-001",
                "problem_type": "",
                "severity": "warning",
            },
        }
        with patch(
            "scripts.rule_migration.validate_excel_vs_db.load_excel_rules",
            return_value=excel_rules,
        ):
            report = run_diff(db)
        assert not report.has_diff

    def test_detects_formula_mismatch(self, db):
        _seed_raw(db, rule_no="G-001", formula="[A] == [B]")
        excel_rules = {
            ("当期勾稽", "G-001"): {
                "formula": "[A] != [B]",
                "raw_formula": "[A] != [B]",
                "rule_sheet": "当期勾稽",
                "rule_no": "G-001",
                "problem_type": "",
                "severity": "warning",
            },
        }
        with patch(
            "scripts.rule_migration.validate_excel_vs_db.load_excel_rules",
            return_value=excel_rules,
        ):
            report = run_diff(db)
        assert report.has_diff
        assert len(report.formula_mismatches) >= 1
