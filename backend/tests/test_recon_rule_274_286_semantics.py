"""UFA-274/286 利润表锚定合计口径回归测试（275/287 已删除）。

背景（2026-08-16，继 UFA-272/273 货币基金误报后的预防性加固）：
中报规则 274/286 原把利润表科目锚到附注分项而非合计（274:
股票投资收益=买卖股票差价收入；286: 股利收益=股票投资产生的股利收益），
275/287 为「分项=合计」恒真假设。与 272/273 同一病灶：数据形态打破
隐含假设时产生误报——FOF 基金（012896）股利收益全部来自基金投资，
286/287 当时仅靠引擎对披露空值「-」走 skipped 才未爆发。

修复（决策：严格对齐年报口径）：
- 274 → 利润表_其中：股票投资收益 = 6.4.7.10.1 合计（对标年报 83/84）
- 286 → 利润表_股利收益 = 6.4.7.14 合计（对标年报 89/90）
- 275/287 删除（年报无对应规则）
- 276 不动（与年报传递链 83/84+327 语义等价）

本测试守卫：
1. Excel 导入源 274/286 保持合计口径、275/287 不再存在（防旧公式重导入）；
2. 新公式在 FOF 形态（股利收益来自基金投资）与打新形态（申购差价
   收入非零）下通过，旧口径公式在同一数据下失败。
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

FORMULA_274 = "中报_6.2 利润表_其中：股票投资收益_本期末 = 中报_6.4.7.10.1 股票投资收益项目构成_合计_本期末"
FORMULA_286 = "中报_6.2 利润表_股利收益_本期末 = 中报_6.4.7.14 股利收益_合计_本期末"
# 276 决策为保持原样（跨附注合计=10.2 计算值），与年报 110/394 传递链等价；守卫防误改
FORMULA_276 = "中报_6.4.7.10.1 股票投资收益项目构成_合计_本期末 = 中报_6.4.7.10.2 股票投资收益——买卖股票差价收入_买卖股票差价收入_本期末"
OLD_FORMULA_274 = "中报_6.2 利润表_其中：股票投资收益_本期末 = 中报_6.4.7.10.1 股票投资收益项目构成_股票投资收益——买卖股票差价收入_本期末"
OLD_FORMULA_286 = "中报_6.2 利润表_股利收益_本期末 = 中报_6.4.7.14 股利收益_股票投资产生的股利收益_本期末"

# FOF 形态（对标 012896 2024 中报）：股利收益全部来自基金投资
FOF_FIELDS = {
    "中报_6.2 利润表_股利收益_本期末": Decimal("204453.96"),
    "中报_6.4.7.14 股利收益_股票投资产生的股利收益_本期末": Decimal("0"),
    "中报_6.4.7.14 股利收益_基金投资产生的股利收益_本期末": Decimal("204453.96"),
    "中报_6.4.7.14 股利收益_合计_本期末": Decimal("204453.96"),
}

# 打新形态：股票投资收益含非零申购差价收入，合计 ≠ 买卖差价
IPO_FIELDS = {
    "中报_6.2 利润表_其中：股票投资收益_本期末": Decimal("1200000.00"),
    "中报_6.4.7.10.1 股票投资收益项目构成_股票投资收益——买卖股票差价收入_本期末": Decimal("1000000.00"),
    "中报_6.4.7.10.1 股票投资收益项目构成_合计_本期末": Decimal("1200000.00"),
}


def _read_excel_formulas() -> dict[str, str]:
    wb = openpyxl.load_workbook(_EXCEL_PATH, read_only=True)
    try:
        ws = wb["当期勾稽"]
        return {
            str(row[0].value): str(row[1].value)
            for row in ws.iter_rows(values_only=False)
            if row[0].value in ("274", "275", "276", "286", "287")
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


def test_excel_source_aligned_and_pruned():
    """Excel 当期勾稽：274/286 保持合计口径，275/287 已删除，276 保持原样。"""
    formulas = _read_excel_formulas()
    assert "275" not in formulas, f"275 应已删除: {formulas.get('275')}"
    assert "287" not in formulas, f"287 应已删除: {formulas.get('287')}"
    assert formulas["274"].replace(" ", "") == FORMULA_274.replace(" ", ""), (
        f"274 公式回退为分项口径: {formulas['274']}"
    )
    assert formulas["286"].replace(" ", "") == FORMULA_286.replace(" ", ""), (
        f"286 公式回退为分项口径: {formulas['286']}"
    )
    assert formulas.get("276", "").replace(" ", "") == FORMULA_276.replace(" ", ""), (
        f"276 决策为保持原样，公式被意外改动: {formulas.get('276')}"
    )


def test_new_286_passes_on_fof_shape():
    """FOF 形态下新 286（锚定合计）差值为 0。"""
    assert abs(_eval_equation(FORMULA_286, FOF_FIELDS)) <= Decimal("0.01")


def test_old_286_fails_on_fof_shape():
    """旧 286（锚定股票投资分项）在 FOF 形态下误报 —— 记录修复必要性。"""
    diff = _eval_equation(OLD_FORMULA_286, FOF_FIELDS)
    assert abs(diff) > Decimal("0.01"), "FOF 形态下旧 286 应产生误报差值"


def test_new_274_passes_on_ipo_shape():
    """打新形态下新 274（锚定合计）差值为 0。"""
    assert abs(_eval_equation(FORMULA_274, IPO_FIELDS)) <= Decimal("0.01")


def test_old_274_fails_on_ipo_shape():
    """旧 274（锚定买卖差价分项）在打新形态下误报。"""
    diff = _eval_equation(OLD_FORMULA_274, IPO_FIELDS)
    assert abs(diff) > Decimal("0.01"), "打新形态下旧 274 应产生误报差值"


def test_new_formulas_parse():
    """两条新公式可被引擎解析（语法守卫）。"""
    parser = FormulaParser()
    parser.parse(FORMULA_274)
    parser.parse(FORMULA_286)
