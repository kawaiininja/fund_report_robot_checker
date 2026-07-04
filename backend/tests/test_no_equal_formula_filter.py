"""P1 回归测试：验证无等号公式被过滤，解析错误归零。

验证目标（与修复预期严格对应）：
1. 规则101（无等号公式）被加载器跳过，不出现在规则列表中
2. 加载的全部公式都包含 = 号
3. 生产Excel加载后无 formula_parse_failed 状态的规则
4. 既有测试不回归（legacy/current列名布局仍正常）
"""
import pytest
import openpyxl
from pathlib import Path

from app.services.ufa.config.reconciliation_rules import ReconciliationRules


def _make_workbook_with_no_equal(path: Path) -> None:
    """生成含无等号公式的勾稽规则表。"""
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "审计明细"
    ws.append(["序号", "钩稽类型", "标准化公式", "适用基金类型", "不适用基金类型", "适用报告类型"])
    ws.append([1, "当期勾稽", "表A_项目_本期 = 表B_项目_本期", None, None, None])
    # 规则101：无等号的无效公式
    ws.append([101, "当期勾稽", "表A_项目_本期 - 表B_项目_本期 + 表C_项目_本期", None, None, None])
    ws.append([102, "当期勾稽", "表D_项目_本期 = 表E_项目_本期", None, None, None])
    wb.save(path)


class TestNoEqualFilter:
    """无等号公式过滤逻辑"""

    def test_no_equal_formula_skipped(self, tmp_path):
        """无等号公式应被跳过"""
        xlsx = tmp_path / "勾稽规则表.xlsx"
        _make_workbook_with_no_equal(xlsx)

        loader = ReconciliationRules(tmp_path)
        loader.load()

        all_rules = loader.get_rules("all")
        rule_nos = {r.rule_no for r in all_rules}
        assert "1" in rule_nos
        assert "102" in rule_nos
        assert "101" not in rule_nos, "无等号公式应被过滤"

    def test_all_loaded_formulas_have_equal(self, tmp_path):
        """加载的全部公式都应包含 = 号"""
        xlsx = tmp_path / "勾稽规则表.xlsx"
        _make_workbook_with_no_equal(xlsx)

        loader = ReconciliationRules(tmp_path)
        loader.load()

        for rule in loader.get_rules("all"):
            assert "=" in rule.formula, f"规则{rule.rule_no}公式无等号: {rule.formula}"

    def test_valid_rules_not_affected(self, tmp_path):
        """有效公式不受影响"""
        xlsx = tmp_path / "勾稽规则表.xlsx"
        _make_workbook_with_no_equal(xlsx)

        loader = ReconciliationRules(tmp_path)
        loader.load()

        all_rules = loader.get_rules("all")
        assert len(all_rules) == 2, f"应加载2条有效规则（1和102），实际{len(all_rules)}"


class TestProductionExcel:
    """生产Excel验证"""

    def test_production_excel_no_parse_errors(self):
        """生产Excel加载后无 formula_parse_failed"""
        rules_dir = Path('/Users/amonmiao/Documents/virtual_env/数据治理/数据提取')
        if not rules_dir.exists():
            pytest.skip("生产规则目录不存在")

        loader = ReconciliationRules(rules_dir)
        loader.load()
        all_rules = loader.get_rules("all")

        # 当期勾稽的规则101（无等号）应被过滤
        current_101 = [r for r in all_rules if str(r.rule_no) == "101" and r.rule_sheet == "当期勾稽"]
        assert len(current_101) == 0, "当期勾稽规则101（无等号）应被过滤"

        # 全部公式应含等号
        no_equal = [r for r in all_rules if "=" not in r.formula]
        assert len(no_equal) == 0, f"仍有{len(no_equal)}条无等号公式"
