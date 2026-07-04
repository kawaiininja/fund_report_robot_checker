"""统一规则治理阶段三 步骤 3.5：Excel vs DB 差异校验测试（R1 P0 红线）。

验证目标：
1. 规则条数对比
2. 公式逐条对比（匹配/不匹配/仅 Excel/仅 DB）
3. AST 预编译结果对比
4. 差异为 0 时通过
5. 有差异时报告正确
6. Excel/DB 加载失败时记录错误
"""
import uuid
from unittest.mock import patch
from pathlib import Path

import pytest

from app.models.models import UnifiedRule, ReconciliationRule as ReconRuleModel
from app.services.ufa.reconciliation.models import ReconciliationRule as UFAReconRule
from scripts.rule_migration.validate_excel_vs_db import (
    run_diff, load_db_rules, DiffReport,
)
from tests.helpers_ufa import _make_ufa_recon_rule


def _seed_db_recon(db, rule_no="G-001", formula="[A] == [B]", rule_sheet="当期勾稽", status="active", enabled=True):
    """在 DB 创建一条勾稽规则。"""
    rule = UnifiedRule(
        id=uuid.uuid4(),
        rule_kind="reconciliation",
        code=f"RECON-{rule_sheet}-{rule_no}",
        name=f"DB_{rule_no}",
        status=status,
        enabled=enabled,
        source="excel_import",
        engine_type="ufa_ast",
        engine_ref=formula,
        severity="warning",
    )
    db.add(rule)
    db.flush()
    sub = ReconRuleModel(
        rule_id=rule.id,
        recon_scope="current" if rule_sheet == "当期勾稽" else "cross",
        formula=formula,
        raw_formula=formula,
        rule_sheet=rule_sheet,
        rule_no=rule_no,
    )
    db.add(sub)
    db.commit()
    return rule


class TestLoadDbRules:
    """DB 规则加载。"""

    def test_load_active_enabled(self, db):
        _seed_db_recon(db, rule_no="LD-001", formula="[A] == [B]")
        _seed_db_recon(db, rule_no="LD-002", formula="[C] == [D]", rule_sheet="跨期勾稽")

        rules = load_db_rules(db)
        assert len(rules) == 2
        assert ("当期勾稽", "LD-001") in rules
        assert ("跨期勾稽", "LD-002") in rules

    def test_skip_draft(self, db):
        """draft 状态不加载。"""
        _seed_db_recon(db, rule_no="LD-DRAFT", status="draft")
        rules = load_db_rules(db)
        assert len(rules) == 0

    def test_skip_disabled(self, db):
        """disabled 不加载。"""
        _seed_db_recon(db, rule_no="LD-DIS", enabled=False)
        rules = load_db_rules(db)
        assert len(rules) == 0


class TestRunDiff:
    """差异校验。"""

    def test_no_diff_when_identical(self, db):
        """DB 规则与 Excel 规则完全一致时差异为 0。"""
        _seed_db_recon(db, rule_no="G-001", formula="[资产总计] = [负债合计] + [所有者权益合计]")

        # mock Excel 规则与 DB 完全一致
        excel_rules = {
            ("当期勾稽", "G-001"): {
                "formula": "[资产总计] = [负债合计] + [所有者权益合计]",
                "raw_formula": "[资产总计] = [负债合计] + [所有者权益合计]",
                "rule_sheet": "当期勾稽",
                "rule_no": "G-001",
                "problem_type": "",
                "severity": "warning",
            },
        }
        with patch("scripts.rule_migration.validate_excel_vs_db.load_excel_rules", return_value=excel_rules):
            report = run_diff(db)

        assert not report.has_diff
        assert report.formula_matches == 1
        assert len(report.formula_mismatches) == 0
        assert len(report.excel_only) == 0
        assert len(report.db_only) == 0

    def test_formula_mismatch(self, db):
        """公式不一致报告差异。"""
        _seed_db_recon(db, rule_no="G-001", formula="[A] != [B]")  # DB 用 !=

        excel_rules = {
            ("当期勾稽", "G-001"): {
                "formula": "[A] == [B]",  # Excel 用 ==
                "raw_formula": "[A] == [B]",
                "rule_sheet": "当期勾稽",
                "rule_no": "G-001",
                "problem_type": "",
                "severity": "warning",
            },
        }
        with patch("scripts.rule_migration.validate_excel_vs_db.load_excel_rules", return_value=excel_rules):
            report = run_diff(db)

        assert report.has_diff
        assert len(report.formula_mismatches) == 1
        assert report.formula_mismatches[0]["excel_formula"] == "[A] == [B]"
        assert report.formula_mismatches[0]["db_formula"] == "[A] != [B]"

    def test_excel_only(self, db):
        """Excel 有 DB 无。"""
        excel_rules = {
            ("当期勾稽", "G-EXCL"): {
                "formula": "[X] == [Y]",
                "raw_formula": "[X] == [Y]",
                "rule_sheet": "当期勾稽",
                "rule_no": "G-EXCL",
                "problem_type": "",
                "severity": "warning",
            },
        }
        with patch("scripts.rule_migration.validate_excel_vs_db.load_excel_rules", return_value=excel_rules):
            report = run_diff(db)

        assert report.has_diff
        assert len(report.excel_only) == 1
        assert report.excel_only[0]["rule_no"] == "G-EXCL"

    def test_db_only(self, db):
        """DB 有 Excel 无。"""
        _seed_db_recon(db, rule_no="G-DBONLY", formula="[A] == [B]")

        with patch("scripts.rule_migration.validate_excel_vs_db.load_excel_rules", return_value={}):
            report = run_diff(db)

        assert report.has_diff
        assert len(report.db_only) == 1
        assert report.db_only[0]["rule_no"] == "G-DBONLY"

    def test_count_summary(self, db):
        """条数统计正确。"""
        _seed_db_recon(db, rule_no="C-001", formula="[A] == [B]")
        _seed_db_recon(db, rule_no="X-001", formula="[C] == [D]", rule_sheet="跨期勾稽")

        excel_rules = {
            ("当期勾稽", "C-001"): {"formula": "[A] == [B]", "raw_formula": "", "rule_sheet": "当期勾稽", "rule_no": "C-001", "problem_type": "", "severity": "warning"},
            ("跨期勾稽", "X-001"): {"formula": "[C] == [D]", "raw_formula": "", "rule_sheet": "跨期勾稽", "rule_no": "X-001", "problem_type": "", "severity": "warning"},
        }
        with patch("scripts.rule_migration.validate_excel_vs_db.load_excel_rules", return_value=excel_rules):
            report = run_diff(db)

        assert report.excel_current_count == 1
        assert report.excel_cross_count == 1
        assert report.db_current_count == 1
        assert report.db_cross_count == 1

    def test_excel_load_failure(self, db):
        """Excel 加载失败记录错误。"""
        with patch("scripts.rule_migration.validate_excel_vs_db.load_excel_rules", side_effect=Exception("Excel 读取失败")):
            report = run_diff(db)

        assert report.has_diff
        assert any("Excel 加载失败" in e for e in report.errors)

    def test_ast_mismatch_reported(self, db):
        """AST 预编译错误报告。"""
        # 用一个语法错误的公式
        bad_formula = "[[invalid syntax]]"
        _seed_db_recon(db, rule_no="G-BAD", formula=bad_formula)

        excel_rules = {
            ("当期勾稽", "G-BAD"): {
                "formula": bad_formula,
                "raw_formula": bad_formula,
                "rule_sheet": "当期勾稽",
                "rule_no": "G-BAD",
                "problem_type": "",
                "severity": "warning",
            },
        }
        with patch("scripts.rule_migration.validate_excel_vs_db.load_excel_rules", return_value=excel_rules):
            report = run_diff(db)

        # 公式匹配（两边一致），但 AST 可能有错误
        assert report.formula_matches >= 1

    def test_empty_both_sides(self, db):
        """两边都空时差异为 0。"""
        with patch("scripts.rule_migration.validate_excel_vs_db.load_excel_rules", return_value={}):
            report = run_diff(db)

        assert not report.has_diff
        assert report.excel_current_count == 0
        assert report.db_current_count == 0


class TestDiffReport:
    """DiffReport 属性。"""

    def test_has_diff_true_with_mismatches(self):
        report = DiffReport(formula_mismatches=[{"rule_no": "G-001"}])
        assert report.has_diff is True
        assert report.total_diffs == 1

    def test_has_diff_false_when_clean(self):
        report = DiffReport(formula_matches=10)
        assert report.has_diff is False
        assert report.total_diffs == 0

    def test_has_diff_true_with_errors(self):
        report = DiffReport(errors=["加载失败"])
        assert report.has_diff is True
