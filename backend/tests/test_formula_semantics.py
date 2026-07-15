"""P1: formula semantic validation + evaluator subset / blank handling."""

from decimal import Decimal

from app.services.ufa.address import ExtractedField
from fund_extractor.reconciliation.evaluator import FormulaEvaluator
from fund_extractor.reconciliation.formula_semantics import (
    is_component_subset_equation,
    semantic_block_message,
    validate_formula_semantics,
)
from fund_extractor.ufa.store import UFAStore


class TestValidateFormulaSemantics:
    def test_code_field_mismatch_708(self):
        formula = (
            "中报_2.1 基金基本情况_基金主代码_（份额二） = "
            "四季报_2 基金产品概况_下属分级基金的交易代码_（份额二）"
        )
        warnings = validate_formula_semantics(formula, rule_no="708", rule_sheet="跨期勾稽")
        assert any(w["warning_type"] == "code_field_mismatch" for w in warnings)

    def test_time_window_and_metric_mismatch_729(self):
        formula = (
            "中报_3.2.1 基金份额净值增长率及同期业绩比较基准（份额二）_"
            "过去三年_业绩比较基准收益率标准差 = "
            "四季报_3.2.1 基金份额净值增长率及同期业绩比较基准（份额二）_"
            "过去六个月_份额净值增长率标准差"
        )
        warnings = validate_formula_semantics(formula, rule_no="729")
        types = {w["warning_type"] for w in warnings}
        assert "time_window_mismatch" in types
        assert "metric_mismatch" in types

    def test_matching_code_fields_ok(self):
        formula = "中报_基金主代码 = 四季报_基金主代码"
        assert validate_formula_semantics(formula) == []

    def test_contract_inception_vs_past_three_years(self):
        formula = (
            "中报_3.2.1 …_自基金合同生效起至今_份额净值增长率标准差 = "
            "四季报_3.2.1 …_过去三年_份额净值增长率标准差"
        )
        warnings = validate_formula_semantics(formula, rule_no="724")
        assert any(w["warning_type"] == "time_window_mismatch" for w in warnings)

    def test_semantic_block_message(self):
        warnings = validate_formula_semantics(
            "中报_基金主代码 = 四季报_交易代码",
            rule_no="1",
        )
        msg = semantic_block_message(warnings)
        assert msg.startswith("规则配置错误（语义校验）")
        assert "基金主代码" in msg


class TestSubsetEquation:
    def test_detects_component_side(self):
        formula = "其他负债_应付交易费用_本期末 = 其他负债_其中：交易所市场_本期末"
        ok, side = is_component_subset_equation(formula)
        assert ok is True
        assert side == "right"

    def test_subset_passes_when_component_le_total(self):
        store = UFAStore()
        store.add(ExtractedField(
            table_name="T", item="应付", period="本期末",
            raw_value="9510892.67", numeric_value=Decimal("9510892.67"),
            ufa="应付交易费用_本期末",
        ))
        store.add(ExtractedField(
            table_name="T", item="交易所", period="本期末",
            raw_value="9508442.67", numeric_value=Decimal("9508442.67"),
            ufa="其中：交易所市场_本期末",
        ))
        result = FormulaEvaluator().evaluate_formula(
            "应付交易费用_本期末 = 其中：交易所市场_本期末",
            store,
        )
        assert result.status == "pass"
        assert "子集口径" in (result.message or "")

    def test_subset_still_fails_when_component_exceeds_total(self):
        store = UFAStore()
        store.add(ExtractedField(
            table_name="T", item="应付", period="本期末",
            raw_value="100", numeric_value=Decimal("100"),
            ufa="应付交易费用_本期末",
        ))
        store.add(ExtractedField(
            table_name="T", item="交易所", period="本期末",
            raw_value="200", numeric_value=Decimal("200"),
            ufa="其中：交易所市场_本期末",
        ))
        result = FormulaEvaluator().evaluate_formula(
            "应付交易费用_本期末 = 其中：交易所市场_本期末",
            store,
        )
        assert result.status == "failed"


class TestBlankAsFieldMissing:
    def test_blank_vs_nonzero_is_field_missing(self):
        store = UFAStore()
        store.add(ExtractedField(
            table_name="T", item="股票投资", period="本期末",
            raw_value="5515326963.8", numeric_value=Decimal("5515326963.8"),
            ufa="股票投资_本期末",
        ))
        store.add(ExtractedField(
            table_name="T", item="公允价值", period="本年度",
            raw_value="—", numeric_value=None,
            ufa="股票_公允价值本年度",
        ))
        result = FormulaEvaluator().evaluate_formula(
            "股票投资_本期末 = 股票_公允价值本年度",
            store,
        )
        assert result.status == "field_missing"
        assert "股票_公允价值本年度" in result.missing_fields
