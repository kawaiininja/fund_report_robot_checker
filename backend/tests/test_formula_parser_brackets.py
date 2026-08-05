"""公式编辑器 [字段] 方括号引用归一化测试。

前端公式编辑器以 [ufa_address] 包裹字段引用（insertKey），
解析器应将方括号剥离为裸字段名，使 validate / dry-run 与手写裸字段名等价。
未闭合或空方括号保持字面量（与前端正则提取行为一致）。
"""

import pytest

from fund_extractor.reconciliation.formula_ast import FieldRef
from fund_extractor.reconciliation.formula_parser import FormulaParser


@pytest.fixture
def parser():
    return FormulaParser()


class TestBracketFieldRefs:
    def test_single_bracketed_field_stripped(self, parser):
        eq = parser.parse("[资产总计] = 100")
        assert isinstance(eq.left, FieldRef)
        assert eq.left.token == "资产总计"

    def test_both_sides_and_arithmetic_stripped(self, parser):
        eq = parser.parse("[甲_公允价值(元)] = [乙_公允价值(元)] + [丙]")
        assert isinstance(eq.left, FieldRef)
        assert eq.left.token == "甲_公允价值(元)"
        assert isinstance(eq.right.left, FieldRef)
        assert eq.right.left.token == "乙_公允价值(元)"
        assert isinstance(eq.right.right, FieldRef)
        assert eq.right.right.token == "丙"

    def test_bracketed_field_with_quoted_hyphen_suffix(self, parser):
        eq = parser.parse("[账务_利润表_净利润] = [2.1 利润表_本期利润(净亏损以“-”号填列)]")
        assert isinstance(eq.right, FieldRef)
        assert eq.right.token == "2.1 利润表_本期利润(净亏损以“-”号填列)"

    def test_bare_formula_unchanged(self, parser):
        """回归：既有裸字段公式（无方括号）解析结果不变。"""
        eq = parser.parse("资产总计 = 负债合计 + 所有者权益")
        assert isinstance(eq.left, FieldRef)
        assert eq.left.token == "资产总计"
        assert eq.right.left.token == "负债合计"
        assert eq.right.right.token == "所有者权益"

    def test_brackets_inside_function_args_stripped(self, parser):
        """函数参数内的 [字段] 引用同样剥离（剥离先于函数归一化与等号切分）。"""
        eq = parser.parse("[合计] = SUM([甲], [乙]) + ROUND([丙], 2)")
        assert isinstance(eq.left, FieldRef)
        assert eq.left.token == "合计"
        assert eq.right.left.name == "SUM"
        assert eq.right.left.args[0].token == "甲"
        assert eq.right.left.args[1].token == "乙"
        assert eq.right.right.name == "ROUND"
        assert eq.right.right.args[0].token == "丙"

    def test_unclosed_bracket_kept_literal(self, parser):
        """未闭合方括号不剥离，token 保持字面量（后续表现为字段不存在）。"""
        eq = parser.parse("[资产总计 = 100")
        assert isinstance(eq.left, FieldRef)
        assert eq.left.token == "[资产总计"

    def test_empty_brackets_kept_literal(self, parser):
        eq = parser.parse("[] = 100")
        assert isinstance(eq.left, FieldRef)
        assert eq.left.token == "[]"
