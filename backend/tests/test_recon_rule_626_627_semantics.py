"""UFA-K626/627 份额三跨期复利连续性勾稽守卫测试。

背景（2026-08-18）：跨期规则 618-621 仅覆盖份额一/二，040038（华安日日鑫，
A/B/H 三份额）的份额三（H 类）无任何跨期复利规则，而其基准列在 2024 中报
→三季报之间同样发生口径断裂（Q3 ≈ 中报 × 1.25，疑似税前/税后切换）。
新增 626（份额三净值收益率版）/627（份额三业绩比较基准版）补齐缺口。

本测试守卫三件事：
1. Excel 导入源（docs/rule_engine/勾稽规则表.xlsx 跨期勾稽 626/627）保持
   份额三公式锚点（中报参照期 + 过去三个月窗口），防止误改复发；
2. 公式在引擎求值下：040038 形态（净值链完整、基准链断裂）K626 通过、
   K627 失败（记录真异常检出能力）；
3. 无份额三的基金（仅份额一/二）求值为 field_missing（不产生误报）。
"""

from decimal import Decimal
from pathlib import Path

import pytest

openpyxl = pytest.importorskip("openpyxl")

from app.services.ufa.address import ExtractedField
from app.services.ufa.store import UFAStore
from fund_extractor.reconciliation.evaluator import FormulaEvaluator
from fund_extractor.reconciliation.formula_parser import FormulaParser

_EXCEL_PATH = (
    Path(__file__).resolve().parents[2] / "docs" / "rule_engine" / "勾稽规则表.xlsx"
)

_BASE = "3.2.1 基金份额净值增长率及同期业绩比较基准（份额三）"
FORMULA_626 = (
    f"ROUND((1 + {_BASE}_自基金合同生效起至今_份额净值增长率) "
    f"/ (1 + 中报_{_BASE}_自基金合同生效起至今_份额净值增长率) - 1, 4) "
    f"= {_BASE}_过去三个月_份额净值增长率"
)
FORMULA_627 = (
    f"ROUND((1 + {_BASE}_自基金合同生效起至今_业绩比较基准收益率) "
    f"/ (1 + 中报_{_BASE}_自基金合同生效起至今_业绩比较基准收益率) - 1, 4) "
    f"= {_BASE}_过去三个月_业绩比较基准收益率"
)

# 040038 华安日日鑫 2024 三季报/中报 份额三（H 类）实际披露值
SHARE3_FIELDS = {
    f"{_BASE}_自基金合同生效起至今_份额净值增长率": "0.212703",
    f"中报_{_BASE}_自基金合同生效起至今_份额净值增长率": "0.208353",
    f"{_BASE}_过去三个月_份额净值增长率": "0.003600",
    f"{_BASE}_自基金合同生效起至今_业绩比较基准收益率": "0.108777",
    f"中报_{_BASE}_自基金合同生效起至今_业绩比较基准收益率": "0.084299",
    f"{_BASE}_过去三个月_业绩比较基准收益率": "0.003403",
}

_BASE1 = "3.2.1 基金份额净值增长率及同期业绩比较基准（份额一）"
SHARE1_ONLY_FIELDS = {
    f"{_BASE1}_自基金合同生效起至今_业绩比较基准收益率": "0.160040",
    f"中报_{_BASE1}_自基金合同生效起至今_业绩比较基准收益率": "0.125310",
    f"{_BASE1}_过去三个月_业绩比较基准收益率": "0.003403",
}


def _build_store(values: dict[str, str]) -> UFAStore:
    store = UFAStore()
    for ufa, raw_value in values.items():
        store.add(ExtractedField(
            table_name="3.2.1 基金份额净值增长率及同期业绩比较基准",
            item=ufa,
            period="",
            raw_value=raw_value,
            numeric_value=Decimal(raw_value),
            ufa=ufa,
        ))
    return store


def _read_excel_rows() -> dict[str, tuple[str, str]]:
    """返回 {序号: (公式, 适用报告类型)}。"""
    wb = openpyxl.load_workbook(_EXCEL_PATH, read_only=True)
    try:
        ws = wb["跨期勾稽"]
        result = {}
        for row in ws.iter_rows(values_only=True):
            if row[0] in ("626", "627"):
                result[str(row[0])] = (str(row[1] or ""), str(row[9] or ""))
        return result
    finally:
        wb.close()


def test_excel_source_contains_share3_rules():
    """Excel 导入源 626/627 必须保持份额三锚点 + 三季报适用类型。"""
    rows = _read_excel_rows()
    assert set(rows) == {"626", "627"}, f"626/627 行缺失: {sorted(rows)}"
    assert rows["626"][0].replace(" ", "") == FORMULA_626.replace(" ", ""), (
        f"626 公式被改动: {rows['626'][0]}"
    )
    assert rows["627"][0].replace(" ", "") == FORMULA_627.replace(" ", ""), (
        f"627 公式被改动: {rows['627'][0]}"
    )
    assert rows["626"][1] == "三季报", f"626 适用报告类型应为三季报: {rows['626'][1]}"
    assert rows["627"][1] == "三季报", f"627 适用报告类型应为三季报: {rows['627'][1]}"


def test_formulas_parse():
    """两条公式可被引擎解析（语法守卫）。"""
    parser = FormulaParser()
    parser.parse(FORMULA_626)
    parser.parse(FORMULA_627)


def test_k626_passes_and_k627_fails_on_040038_shape():
    """份额三净值链完整 → K626 通过；基准链断裂（×1.25 口径切换）→ K627 失败。"""
    evaluator = FormulaEvaluator()
    store = _build_store(SHARE3_FIELDS)

    result_626 = evaluator.evaluate_formula(FORMULA_626, store)
    assert result_626.status == "pass", (
        f"K626 应通过（净值链复利连续）: {result_626.status} "
        f"左={result_626.left_value} 右={result_626.right_value}"
    )

    result_627 = evaluator.evaluate_formula(FORMULA_627, store)
    assert result_627.status == "failed", (
        f"K627 应失败（基准口径断裂真异常）: {result_627.status} "
        f"左={result_627.left_value} 右={result_627.right_value}"
    )


def test_share3_missing_fund_reports_field_missing():
    """无份额三的基金（如 007746/518880）求值为 field_missing，不产生误报。"""
    evaluator = FormulaEvaluator()
    store = _build_store(SHARE1_ONLY_FIELDS)
    for formula in (FORMULA_626, FORMULA_627):
        result = evaluator.evaluate_formula(formula, store)
        assert result.status == "field_missing", (
            f"无份额三数据时应为 field_missing: {formula[:30]}… → {result.status}"
        )
