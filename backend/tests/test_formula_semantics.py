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

    def test_ufa_488_return_vs_stddev_and_one_month_window(self):
        """Regression: 2024Q3 UFA-488/493 — 收益率 vs 标准差 + 缺「过去一个月」窗口词.

        此前右窗口识别为空、metric 只比标准差族内部，同份额坏公式漏进问题清单。
        """
        formula = (
            "3.2.1 基金份额净值增长率及同期业绩比较基准（份额一）_"
            "过去三个月_业绩比较基准收益率 = "
            "中报_3.2.1 基金份额净值增长率及同期业绩比较基准（份额一）_"
            "过去一个月_业绩比较基准收益率标准差"
        )
        warnings = validate_formula_semantics(formula, rule_no="488", rule_sheet="跨期勾稽")
        types = {w["warning_type"] for w in warnings}
        assert "time_window_mismatch" in types
        assert "metric_mismatch" in types
        assert semantic_block_message(warnings)

    def test_return_vs_stddev_metric_mismatch_76(self):
        formula = (
            "3.2.1 基金份额净值增长率及同期业绩比较基准（份额二）_"
            "过去三个月_份额净值增长率标准差 = "
            "去年报_3.2.1 基金份额净值增长率及同期业绩比较基准（份额二）_"
            "过去三个月_业绩比较基准收益率"
        )
        warnings = validate_formula_semantics(formula, rule_no="76")
        assert any(w["warning_type"] == "metric_mismatch" for w in warnings)

    def test_matching_return_metrics_ok(self):
        formula = (
            "3.2.1 …（份额一）_过去三个月_业绩比较基准收益率 = "
            "四季报_3.2.1 …（份额一）_过去三个月_业绩比较基准收益率"
        )
        assert validate_formula_semantics(formula) == []

    def test_matching_code_fields_ok(self):
        formula = "中报_基金主代码 = 四季报_基金主代码"
        assert validate_formula_semantics(formula) == []

    def test_main_code_vs_primary_trading_code_allowed(self):
        """Regression: 基金主代码 ≡ 主份额交易代码（UFA-555/557/559/561）。

        跨字段等值比对有业务意义，不应按 code_field_mismatch 拦截。"""
        formulas = [
            # UFA-555
            "中报_2.1 基金基本情况_基金主代码_（份额一） = "
            "四季报_2 基金产品概况_下属分级基金的交易代码_（份额一）",
            # UFA-557
            "中报_2.1 基金基本情况_下属分级基金的交易代码_（份额一） = "
            "四季报_2 基金产品概况_基金主代码_（份额一）",
            # UFA-559
            "中报_2.1 基金基本情况_下属分级基金的交易代码_（份额一） = "
            "四季报_2 基金产品概况_基金主代码_（份额二）",
            # UFA-561
            "中报_2.1 基金基本情况_基金主代码_（份额二） = "
            "四季报_2 基金产品概况_下属分级基金的交易代码_（份额一）",
        ]
        for formula in formulas:
            warnings = validate_formula_semantics(formula)
            assert not any(
                w["warning_type"] == "code_field_mismatch" for w in warnings
            ), formula

    def test_main_code_vs_non_primary_trading_code_still_blocked(self):
        """主代码 ≠ 非主份额交易代码（份额二~六），仍按配置错误拦截。"""
        formula = (
            "中报_2.1 基金基本情况_基金主代码_（份额一） = "
            "四季报_2 基金产品概况_下属分级基金的交易代码_（份额二）"
        )
        warnings = validate_formula_semantics(formula)
        assert any(w["warning_type"] == "code_field_mismatch" for w in warnings)

    def test_contract_inception_vs_past_three_years(self):
        formula = (
            "中报_3.2.1 …_自基金合同生效起至今_份额净值增长率标准差 = "
            "四季报_3.2.1 …_过去三年_份额净值增长率标准差"
        )
        warnings = validate_formula_semantics(formula, rule_no="724")
        assert any(w["warning_type"] == "time_window_mismatch" for w in warnings)

    def test_ratio_compounding_continuity_exempt_from_window_check(self):
        """复利连续性勾稽（除法形式）：两侧窗口不同是业务含义，不告警."""
        formula = (
            "(1 + 3.2.1 基金份额净值增长率及同期业绩比较基准（份额一）_自基金合同生效起至今_份额净值增长率) / "
            "(1 + 去年报_3.2.1 基金份额净值增长率及同期业绩比较基准（份额一）_自基金合同生效起至今_份额净值增长率) - 1 = "
            "3.2.1 基金份额净值增长率及同期业绩比较基准（份额一）_过去六个月_份额净值增长率"
        )
        warnings = validate_formula_semantics(formula, rule_no="610")
        assert not any(w["warning_type"] == "time_window_mismatch" for w in warnings)

    def test_plain_equality_window_mismatch_still_blocked(self):
        """普通等值公式的窗口错配仍拦截（除法豁免不影响原校验）."""
        formula = (
            "3.2.1 基金份额净值增长率及同期业绩比较基准（份额一）_自基金合同生效起至今_份额净值增长率 = "
            "四季报_3.2.1 基金份额净值增长率及同期业绩比较基准（份额一）_过去六个月_份额净值增长率"
        )
        warnings = validate_formula_semantics(formula, rule_no="999")
        assert any(w["warning_type"] == "time_window_mismatch" for w in warnings)

    def test_share_class_mismatch_ufa_391(self):
        """Regression: UFA-391 左份额二 vs 右份额一 → 伪「提取缺失」."""
        formula = (
            "3.2.1 基金份额净值增长率及同期业绩比较基准（份额二）_"
            "过去三年_业绩比较基准收益率标准差 = "
            "二季报_3.2.1 基金份额净值增长率及同期业绩比较基准（份额一）_"
            "过去三年_业绩比较基准收益率标准差"
        )
        warnings = validate_formula_semantics(formula, rule_no="391", rule_sheet="跨期勾稽")
        assert any(w["warning_type"] == "share_class_mismatch" for w in warnings)

    def test_same_share_class_ok(self):
        formula = (
            "3.2.1 基金份额净值增长率及同期业绩比较基准（份额二）_"
            "过去三年_业绩比较基准收益率标准差 = "
            "二季报_3.2.1 基金份额净值增长率及同期业绩比较基准（份额二）_"
            "过去三年_业绩比较基准收益率标准差"
        )
        warnings = validate_formula_semantics(formula, rule_no="391")
        assert not any(w["warning_type"] == "share_class_mismatch" for w in warnings)

    def test_share_class_mismatch_exempts_main_code_invariant(self):
        """主代码 ↔ 主份额交易代码跨份额仍放行（与 code_field 豁免一致）."""
        formula = (
            "中报_2.1 基金基本情况_下属分级基金的交易代码_（份额一） = "
            "四季报_2 基金产品概况_基金主代码_（份额二）"
        )
        warnings = validate_formula_semantics(formula)
        assert not any(w["warning_type"] == "share_class_mismatch" for w in warnings)

    def test_share_class_mismatch_exempts_same_field_column_consistency(self):
        """UFA-256: 报告期末基金份额总额 份额一=份额二 是披露列一致性，应放行."""
        formula = (
            "中报_2.1 基金基本情况_报告期末基金份额总额_（份额一） = "
            "中报_2.1 基金基本情况_报告期末基金份额总额_（份额二）"
        )
        warnings = validate_formula_semantics(formula, rule_no="256", rule_sheet="当期勾稽")
        assert not any(w["warning_type"] == "share_class_mismatch" for w in warnings)

    def test_share_class_mismatch_still_blocks_cross_field_metric(self):
        """跨报告前缀 + 跨份额仍拦截（UFA-391 形态）."""
        formula = (
            "3.2.1 基金份额净值增长率及同期业绩比较基准（份额二）_"
            "过去三年_业绩比较基准收益率标准差 = "
            "二季报_3.2.1 基金份额净值增长率及同期业绩比较基准（份额一）_"
            "过去三年_业绩比较基准收益率标准差"
        )
        warnings = validate_formula_semantics(formula, rule_no="391")
        assert any(w["warning_type"] == "share_class_mismatch" for w in warnings)

    def test_semantic_block_message(self):
        warnings = validate_formula_semantics(
            "中报_基金主代码_（份额一） = 四季报_下属分级基金的交易代码_（份额二）",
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

    def test_cross_period_one_sided_blank_is_skipped(self):
        """UFA-390/391: C-share 过去三年 was '-' before 3y window → not 提取缺失.

        Store keys use canonical prefixes (3季度报_) as PostgresDataLoader does;
        formulas keep aliases (三季报_) resolved via UFAStore.PREFIX_MAP.
        """
        store = UFAStore()
        store.add(ExtractedField(
            table_name="3.2.1",
            item="业绩比较基准收益率标准差",
            period="过去三年",
            raw_value="0.59%",
            numeric_value=Decimal("0.005900"),
            ufa="3.2.1 基金份额净值增长率及同期业绩比较基准_（份额二）_过去三年_业绩比较基准收益率标准差",
        ))
        store.add(ExtractedField(
            table_name="3.2.1",
            item="业绩比较基准收益率标准差",
            period="过去三年",
            raw_value="-",
            numeric_value=None,
            ufa="3季度报_3.2.1 基金份额净值增长率及同期业绩比较基准_（份额二）_过去三年_业绩比较基准收益率标准差",
        ))
        result = FormulaEvaluator().evaluate_formula(
            "3.2.1 基金份额净值增长率及同期业绩比较基准（份额二）_"
            "过去三年_业绩比较基准收益率标准差 = "
            "三季报_3.2.1 基金份额净值增长率及同期业绩比较基准（份额二）_"
            "过去三年_业绩比较基准收益率标准差",
            store,
        )
        assert result.status == "skipped"
        assert "披露空值" in (result.message or "")

    def test_cross_period_true_missing_still_field_missing(self):
        """Absent historical field (not a disclosed '-') stays field_missing."""
        store = UFAStore()
        store.add(ExtractedField(
            table_name="3.2.1",
            item="业绩比较基准收益率标准差",
            period="过去三年",
            raw_value="0.59%",
            numeric_value=Decimal("0.005900"),
            ufa="3.2.1 基金份额净值增长率及同期业绩比较基准_（份额二）_过去三年_业绩比较基准收益率标准差",
        ))
        result = FormulaEvaluator().evaluate_formula(
            "3.2.1 基金份额净值增长率及同期业绩比较基准（份额二）_"
            "过去三年_业绩比较基准收益率标准差 = "
            "二季报_3.2.1 基金份额净值增长率及同期业绩比较基准（份额二）_"
            "过去三年_业绩比较基准收益率标准差",
            store,
        )
        assert result.status == "field_missing"
