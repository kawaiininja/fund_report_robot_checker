"""UFA-K628/629 份额三年报窗口跨期复利连续性勾稽守卫测试。

背景（2026-08-18）：跨期规则 622-625 仅覆盖份额一/二，040038（华安日日鑫，
A/B/H 三份额）的份额三（H 类）在年报/四季报窗口（vs 去年报，过去一年）无
跨期复利规则，而其基准列在 2024 三季报已发生口径断裂（K627 已确认真异常），
四季报-623/625 的 failed 即该断裂在年报窗口的回声。新增 628（份额三净值
收益率版）/629（份额三业绩比较基准版）补齐缺口；G-四季报-628/629 变体因
canonical 映射（年报∩季报交集）未覆盖份额三而由手工双写补齐。

本测试守卫三件事：
1. Excel 导入源（docs/rule_engine/勾稽规则表.xlsx 跨期勾稽 628/629）保持
   份额三公式锚点（去年报参照期 + 过去一年窗口），防止误改复发；
2. 公式在引擎求值下：040038 四季报形态（净值链完整、基准链断裂）K628 通过、
   K629 失败（记录真异常检出能力）；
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
FORMULA_628 = (
    f"ROUND((1 + {_BASE}_自基金合同生效起至今_份额净值增长率) "
    f"/ (1 + 去年报_{_BASE}_自基金合同生效起至今_份额净值增长率) - 1, 4) "
    f"= {_BASE}_过去一年_份额净值增长率"
)
FORMULA_629 = (
    f"ROUND((1 + {_BASE}_自基金合同生效起至今_业绩比较基准收益率) "
    f"/ (1 + 去年报_{_BASE}_自基金合同生效起至今_业绩比较基准收益率) - 1, 4) "
    f"= {_BASE}_过去一年_业绩比较基准收益率"
)

# 040038 华安日日鑫 2024 四季报/2023 年报 份额三（H 类）实际披露值
SHARE3_FIELDS = {
    f"{_BASE}_自基金合同生效起至今_份额净值增长率": "0.216756",
    f"去年报_{_BASE}_自基金合同生效起至今_份额净值增长率": "0.197357",
    f"{_BASE}_过去一年_份额净值增长率": "0.016202",
    f"{_BASE}_自基金合同生效起至今_业绩比较基准收益率": "0.112179",
    f"去年报_{_BASE}_自基金合同生效起至今_业绩比较基准收益率": "0.078914",
    f"{_BASE}_过去一年_业绩比较基准收益率": "0.013537",
}

_BASE1 = "3.2.1 基金份额净值增长率及同期业绩比较基准（份额一）"
SHARE1_ONLY_FIELDS = {
    f"{_BASE1}_自基金合同生效起至今_业绩比较基准收益率": "0.163442",
    f"去年报_{_BASE1}_自基金合同生效起至今_业绩比较基准收益率": "0.119924",
    f"{_BASE1}_过去一年_业绩比较基准收益率": "0.013537",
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
            if row[0] in ("628", "629"):
                result[str(row[0])] = (str(row[1] or ""), str(row[9] or ""))
        return result
    finally:
        wb.close()


def test_excel_source_contains_share3_annual_rules():
    """Excel 导入源 628/629 必须保持份额三锚点 + 年报适用类型。"""
    rows = _read_excel_rows()
    assert set(rows) == {"628", "629"}, f"628/629 行缺失: {sorted(rows)}"
    assert rows["628"][0].replace(" ", "") == FORMULA_628.replace(" ", ""), (
        f"628 公式被改动: {rows['628'][0]}"
    )
    assert rows["629"][0].replace(" ", "") == FORMULA_629.replace(" ", ""), (
        f"629 公式被改动: {rows['629'][0]}"
    )
    assert rows["628"][1] == "年报", f"628 适用报告类型应为年报: {rows['628'][1]}"
    assert rows["629"][1] == "年报", f"629 适用报告类型应为年报: {rows['629'][1]}"


def test_formulas_parse():
    """两条公式可被引擎解析（语法守卫）。"""
    parser = FormulaParser()
    parser.parse(FORMULA_628)
    parser.parse(FORMULA_629)


def test_k628_passes_and_k629_fails_on_040038_shape():
    """份额三净值链完整 → K628 通过；基准链断裂（Q3 口径切换遗留）→ K629 失败。"""
    evaluator = FormulaEvaluator()
    store = _build_store(SHARE3_FIELDS)

    result_628 = evaluator.evaluate_formula(FORMULA_628, store)
    assert result_628.status == "pass", (
        f"K628 应通过（净值链复利连续）: {result_628.status} "
        f"左={result_628.left_value} 右={result_628.right_value}"
    )

    result_629 = evaluator.evaluate_formula(FORMULA_629, store)
    assert result_629.status == "failed", (
        f"K629 应失败（基准口径断裂真异常）: {result_629.status} "
        f"左={result_629.left_value} 右={result_629.right_value}"
    )


def test_share3_missing_fund_reports_field_missing():
    """无份额三的基金（如 007746/518880）求值为 field_missing，不产生误报。"""
    evaluator = FormulaEvaluator()
    store = _build_store(SHARE1_ONLY_FIELDS)
    for formula in (FORMULA_628, FORMULA_629):
        result = evaluator.evaluate_formula(formula, store)
        assert result.status == "field_missing", (
            f"无份额三数据时应为 field_missing: {formula[:30]}… → {result.status}"
        )
