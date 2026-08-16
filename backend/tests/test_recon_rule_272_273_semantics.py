"""UFA-272/273 货币资金勾稽口径回归测试。

背景（2026-08-16 误报事故）：中报规则 272/273 原以「活期存款」为锚点
（272: 资产负债表货币资金=活期存款；273: 活期存款=合计），隐含"货币资金
全部为活期"假设。非货币基金恰好无定期存款而碰巧通过；货币基金（如 007746/
040038 2024 中报）结构性持有大额定期存款，必然双失败产生 danger 级误报。

修复：对齐年报口径（51/397: 资产负债表=合计；107: 合计=活期+定期+其他）。

本测试守卫两件事：
1. Excel 导入源（docs/rule_engine/勾稽规则表.xlsx 当期勾稽 272/273）保持
   合计口径，防止旧公式被重新导入复发；
2. 修正后公式在引擎 AST 求值下：货币基金形态（含定期存款）通过，
   旧口径公式在同一数据下失败（记录修复必要性）。
"""

from decimal import Decimal
from pathlib import Path

import pytest

openpyxl = pytest.importorskip("openpyxl")

from fund_extractor.reconciliation.formula_ast import BinaryOp, Equation, FieldRef
from fund_extractor.reconciliation.formula_parser import FormulaParser

_EXCEL_PATH = (
    Path(__file__).resolve().parents[2] / "docs" / "rule_engine" / "勾稽规则表.xlsx"
)

FORMULA_272 = "中报_6.1 资产负债表_货币资金_本期末 = 中报_6.4.7.1 货币资金_合计_本期末"
FORMULA_273 = (
    "中报_6.4.7.1 货币资金_合计_本期末 = "
    "中报_6.4.7.1 货币资金_活期存款_本期末 "
    "+ 中报_6.4.7.1 货币资金_定期存款_本期末 "
    "+ 中报_6.4.7.1 货币资金_其他存款_本期末"
)
OLD_FORMULA_272 = (
    "中报_6.1 资产负债表_货币资金_本期末 = 中报_6.4.7.1 货币资金_活期存款_本期末"
)

# 货币基金典型形态：活期占小头、定期占大头（对标 007746 2024 中报结构）
MONEY_FUND_FIELDS = {
    "中报_6.1 资产负债表_货币资金_本期末": Decimal("11211589.46"),
    "中报_6.4.7.1 货币资金_活期存款_本期末": Decimal("1125878.94"),
    "中报_6.4.7.1 货币资金_定期存款_本期末": Decimal("10085710.52"),
    "中报_6.4.7.1 货币资金_其他存款_本期末": Decimal("0"),
    "中报_6.4.7.1 货币资金_合计_本期末": Decimal("11211589.46"),
}


def _read_excel_formulas() -> dict[str, str]:
    wb = openpyxl.load_workbook(_EXCEL_PATH, read_only=True)
    try:
        ws = wb["当期勾稽"]
        return {
            str(row[0].value): str(row[1].value)
            for row in ws.iter_rows(values_only=False)
            if row[0].value in ("272", "273")
        }
    finally:
        wb.close()


def _eval_expr(expr, values):
    if isinstance(expr, FieldRef):
        return values[expr.token]
    if isinstance(expr, BinaryOp):
        left = _eval_expr(expr.left, values)
        right = _eval_expr(expr.right, values)
        if expr.op == "+":
            return left + right
        if expr.op == "-":
            return left - right
        raise NotImplementedError(f"op {expr.op}")
    raise NotImplementedError(f"expr {expr!r}")


def _eval_equation(formula: str, values: dict) -> Decimal:
    eq = FormulaParser().parse(formula)
    assert isinstance(eq, Equation)
    return _eval_expr(eq.left, values) - _eval_expr(eq.right, values)


def test_excel_source_uses_total_anchor():
    """Excel 导入源 272/273 必须保持合计口径（防止旧公式重导入复发）。"""
    formulas = _read_excel_formulas()
    assert set(formulas) == {"272", "273"}, f"272/273 行缺失: {sorted(formulas)}"
    assert formulas["272"].replace(" ", "") == FORMULA_272.replace(" ", ""), (
        f"272 公式回退为非合计口径: {formulas['272']}"
    )
    normalized_273 = formulas["273"].replace(" ", "")
    for token in (
        "货币资金_合计_本期末",
        "货币资金_活期存款_本期末",
        "货币资金_定期存款_本期末",
        "货币资金_其他存款_本期末",
    ):
        assert token in normalized_273, f"273 缺少分项 {token}: {formulas['273']}"


def test_new_formulas_pass_on_money_fund_shape():
    """货币基金形态（活期+定期≠0）下新公式差值为 0。"""
    assert abs(_eval_equation(FORMULA_272, MONEY_FUND_FIELDS)) <= Decimal("0.01")
    assert abs(_eval_equation(FORMULA_273, MONEY_FUND_FIELDS)) <= Decimal("0.01")


def test_old_formula_fails_on_money_fund_shape():
    """旧口径公式在同一数据下失败 —— 记录本次修复的必要性。"""
    diff = _eval_equation(OLD_FORMULA_272, MONEY_FUND_FIELDS)
    assert abs(diff) > Decimal("0.01"), "货币基金形态下旧公式应产生误报差值"


def test_new_formulas_parse():
    """两条公式可被引擎解析（语法守卫）。"""
    parser = FormulaParser()
    parser.parse(FORMULA_272)
    parser.parse(FORMULA_273)
