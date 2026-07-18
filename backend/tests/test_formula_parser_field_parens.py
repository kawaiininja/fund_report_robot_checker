"""字段名括号后缀解析测试（P1-G6）

账务勾稽公式中字段名携带括号后缀（单位/备注），如 `公允价值(元)`，
解析器应将其整体识别为 FieldRef 而非函数调用。
样例取自 docs/migration/formula_compat_failures.csv 的真实失败公式。
"""

import pytest

from fund_extractor.reconciliation.formula_ast import FieldRef, FunctionCall
from fund_extractor.reconciliation.formula_parser import (
    FormulaParseError,
    FormulaParser,
)


@pytest.fixture
def parser():
    return FormulaParser()


class TestFieldNameParenSuffix:
    def test_unit_suffix_yuan(self, parser):
        eq = parser.parse(
            "账务_债券类别投资组合_债券品种_中期票据_债券市值 = "
            "8.5 期末按债券品种分类的债券投资组合_中期票据_公允价值(元)"
        )
        assert isinstance(eq.right, FieldRef)
        assert eq.right.token == "8.5 期末按债券品种分类的债券投资组合_中期票据_公允价值(元)"

    def test_unit_suffix_zhang(self, parser):
        eq = parser.parse(
            "账务_前十大债券_5.0_数量 = "
            "8.6 期末按公允价值占基金资产净值比例大小排序的前五名债券投资明细_5_数量(张)"
        )
        assert isinstance(eq.right, FieldRef)
        assert eq.right.token.endswith("数量(张)")

    def test_quoted_hyphen_note_suffix(self, parser):
        eq = parser.parse("账务_利润表_净利润 = 2.1 利润表_本期利润(净亏损以“-”号填列)")
        assert isinstance(eq.right, FieldRef)
        assert eq.right.token == "2.1 利润表_本期利润(净亏损以“-”号填列)"

    def test_suffix_in_arithmetic_expression(self, parser):
        eq = parser.parse("某字段 = 甲_公允价值(元) + 乙_公允价值(元)")
        assert isinstance(eq.right.left, FieldRef)
        assert eq.right.left.token == "甲_公允价值(元)"
        assert eq.right.right.token == "乙_公允价值(元)"

    def test_all_80_failure_samples_parse(self, parser):
        """回归门禁: P0 审计失败的 80 条公式（已冻结为夹具）全部可解析。"""
        from pathlib import Path

        fixture = (
            Path(__file__).resolve().parent
            / "fixtures" / "formulas_with_paren_fields.txt"
        )
        formulas = [line for line in fixture.read_text(encoding="utf-8").splitlines() if line.strip()]
        assert len(formulas) == 80
        for formula in formulas:
            parser.parse(formula)


class TestFunctionCallsStillWork:
    def test_round(self, parser):
        eq = parser.parse("某字段 = ROUND(甲 + 乙, 2)")
        assert isinstance(eq.right, FunctionCall)
        assert eq.right.name == "ROUND"

    def test_sum_min(self, parser):
        assert isinstance(parser.parse("某字段 = SUM(甲)").right, FunctionCall)
        assert isinstance(parser.parse("某字段 = MIN(甲, 乙)").right, FunctionCall)

    def test_field_suffix_inside_function_arg(self, parser):
        eq = parser.parse("某字段 = ROUND(甲_公允价值(元) / 乙, 4)")
        func = eq.right
        assert isinstance(func, FunctionCall)
        assert isinstance(func.args[0].left, FieldRef)
        assert func.args[0].left.token == "甲_公允价值(元)"


class TestInvalidParenUsageStillRejected:
    def test_expression_in_parens_after_ident_is_not_field_suffix(self, parser):
        with pytest.raises(FormulaParseError):
            parser.parse("某字段 = 甲(1 + 2)")

    def test_empty_parens_after_ident(self, parser):
        with pytest.raises(FormulaParseError):
            parser.parse("某字段 = 甲()")

    def test_comma_in_parens_after_ident(self, parser):
        with pytest.raises(FormulaParseError):
            parser.parse("某字段 = 甲(乙, 丙)")
