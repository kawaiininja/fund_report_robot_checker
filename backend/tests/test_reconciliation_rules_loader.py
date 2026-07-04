"""P0-1 回归测试：验证勾稽规则表列名映射修复。

验证目标（与修复预期严格对应）：
1. 当 Excel "审计明细" sheet 使用新列名布局（钩稽类型/标准化公式/适用基金类型/不适用基金类型/适用报告类型）时，
   ReconciliationRules 能正确加载全部规则，不跳过任何行。
2. 当期勾稽与跨期勾稽分类正确挂载。
3. 适用基金类型/不适用基金类型/适用报告类型元数据被正确解析。
4. 向后兼容：legacy 列名布局（Sheet/原公式/问题类型/严重级别）仍能正常加载。
5. 不存在的 Excel 文件返回空规则（不抛异常）。
"""
import pytest
import openpyxl
from pathlib import Path

from app.services.ufa.config.reconciliation_rules import ReconciliationRules


# ---- 测试用 Excel 生成工具 ----

def _make_legacy_audit_workbook(path: Path) -> None:
    """生成 legacy 列名布局的勾稽规则表。"""
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "审计明细"
    ws.append(["Sheet", "序号", "原公式", "标准化公式", "问题类型", "严重级别"])
    ws.append(["当期勾稽", "1", "A = B", "表A_项目1_本期 = 表B_项目1_本期", "金额不等", "warning"])
    ws.append(["当期勾稽", "2", "C = D", "表C_项目2_本期 = 表D_项目2_本期", "", "danger"])
    ws.append(["跨期勾稽", "1", "E = 去年_E", "表E_项目_本期 = 去年年报_表E_项目_本期", "", "warning"])
    wb.save(path)


def _make_current_audit_workbook(path: Path) -> None:
    """生成当前列名布局的勾稽规则表（与生产 docs/勾稽规则表.xlsx 一致）。"""
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "审计明细"
    ws.append(["序号", "钩稽类型", "标准化公式", "适用基金类型", "不适用基金类型", "适用报告类型"])
    ws.append([
        1, "当期勾稽",
        "2.1 基金基本情况_报告期末份额_（份额一） = 7.4.7.7 实收基金_（份额一）_本期末_基金份额",
        None, None, None,
    ])
    ws.append([
        2, "当期勾稽",
        "3.1 主要会计数据_本期利润_本年度 = 7.2 利润表_本期利润_本年度",
        "股票型", "债券型", None,
    ])
    ws.append([
        3, "跨期勾稽",
        "10 开放式基金份额变动_期末份额_（份额一） = 去年年报_10 开放式基金份额变动_期末份额_（份额一）",
        None, None, None,
    ])
    wb.save(path)


class TestLegacyColumnLayout:
    """向后兼容：legacy 列名布局仍能正常加载。"""

    def test_legacy_columns_load_all_rules(self, tmp_path):
        xlsx = tmp_path / "勾稽规则表.xlsx"
        _make_legacy_audit_workbook(xlsx)

        loader = ReconciliationRules(tmp_path)
        loader.load()

        all_rules = loader.get_rules("all")
        assert len(all_rules) == 3, f"legacy 布局应加载3条规则，实际 {len(all_rules)}"
        current = loader.get_rules("current")
        cross = loader.get_rules("cross")
        assert len(current) == 2
        assert len(cross) == 1

    def test_legacy_formula_and_metadata(self, tmp_path):
        xlsx = tmp_path / "勾稽规则表.xlsx"
        _make_legacy_audit_workbook(xlsx)

        loader = ReconciliationRules(tmp_path)
        loader.load()

        rule = loader.get_rules("current")[0]
        assert rule.rule_no == "1"
        assert rule.raw_formula == "A = B"
        assert "表A_项目1_本期" in rule.formula
        assert rule.problem_type == "金额不等"
        assert rule.severity == "warning"


class TestCurrentColumnLayout:
    """当前列名布局（与生产 Excel 一致）能正确加载。"""

    def test_current_columns_load_all_rules(self, tmp_path):
        xlsx = tmp_path / "勾稽规则表.xlsx"
        _make_current_audit_workbook(xlsx)

        loader = ReconciliationRules(tmp_path)
        loader.load()

        all_rules = loader.get_rules("all")
        assert len(all_rules) == 3, f"当前布局应加载3条规则，实际 {len(all_rules)}"

    def test_current_columns_scope_split(self, tmp_path):
        xlsx = tmp_path / "勾稽规则表.xlsx"
        _make_current_audit_workbook(xlsx)

        loader = ReconciliationRules(tmp_path)
        loader.load()

        current = loader.get_rules("current")
        cross = loader.get_rules("cross")
        assert len(current) == 2, f"当期勾稽应有2条，实际 {len(current)}"
        assert len(cross) == 1, f"跨期勾稽应有1条，实际 {len(cross)}"

    def test_current_columns_formula_preserved(self, tmp_path):
        xlsx = tmp_path / "勾稽规则表.xlsx"
        _make_current_audit_workbook(xlsx)

        loader = ReconciliationRules(tmp_path)
        loader.load()

        rule1 = loader.get_rules("current")[0]
        assert "2.1 基金基本情况" in rule1.formula
        assert "7.4.7.7 实收基金" in rule1.formula
        assert rule1.rule_sheet == "当期勾稽"
        assert rule1.rule_no == "1"

    def test_current_columns_metadata_parsed(self, tmp_path):
        """适用基金类型/不适用基金类型从审计明细行直接读取。"""
        xlsx = tmp_path / "勾稽规则表.xlsx"
        _make_current_audit_workbook(xlsx)

        loader = ReconciliationRules(tmp_path)
        loader.load()

        current_rules = loader.get_rules("current")
        # 第2条规则有适用/不适用基金类型
        rule2 = [r for r in current_rules if r.rule_no == "2"][0]
        assert "股票型" in rule2.applicable_fund_types
        assert "债券型" in rule2.excluded_fund_types

    def test_current_columns_no_rule_skipped(self, tmp_path):
        """关键验证：不因列名不匹配而跳过任何规则。"""
        xlsx = tmp_path / "勾稽规则表.xlsx"
        _make_current_audit_workbook(xlsx)

        loader = ReconciliationRules(tmp_path)
        loader.load()

        all_rules = loader.get_rules("all")
        # 确保没有规则被跳过（之前 bug 导致全部跳过）
        assert len(all_rules) > 0, "修复后不应有规则被跳过"
        rule_nos = {r.rule_no for r in all_rules}
        assert rule_nos == {"1", "2", "3"}, f"规则序号不匹配: {rule_nos}"


class TestEdgeCases:
    """边界条件。"""

    def test_missing_workbook_returns_empty(self, tmp_path):
        loader = ReconciliationRules(tmp_path)
        loader.load()
        assert loader.get_rules("all") == []

    def test_unknown_scope_returns_all(self, tmp_path):
        """未知 scope 返回全部规则（get_rules 的 fallback 行为）。"""
        xlsx = tmp_path / "勾稽规则表.xlsx"
        _make_current_audit_workbook(xlsx)

        loader = ReconciliationRules(tmp_path)
        loader.load()
        # get_rules 对未知 scope 走 all 分支，返回全部
        all_rules = loader.get_rules("all")
        unknown_rules = loader.get_rules("nonexistent")
        assert len(unknown_rules) == len(all_rules)
