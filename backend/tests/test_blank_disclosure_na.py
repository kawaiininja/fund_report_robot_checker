"""方案 A′：披露空值（-）语义分流。

R1 blank 除数 → skipped
R2 滚动窗 / 上年度 blank + 护栏 → skipped
R3 本年度等应有值 blank → field_missing
R4 真 0 / placeholder 除数 → evaluation_failed
R5 N/A 窗双侧 blank → skipped（消除 0=0 伪 pass）
"""

from decimal import Decimal

from fund_extractor.reconciliation.evaluator import FormulaEvaluator
from fund_extractor.ufa.address import ExtractedField
from fund_extractor.ufa.store import UFAStore


def _add(store: UFAStore, ufa: str, raw: str, numeric: Decimal | None = None) -> None:
    store.add(
        ExtractedField(
            table_name=ufa.split("_", 1)[0],
            item=ufa,
            period="",
            raw_value=raw,
            numeric_value=numeric,
            ufa=ufa,
        )
    )


class TestBlankDivisorR1:
    def test_blank_beginning_shares_divisor_is_skipped(self):
        """UFA-160/170：期初份额 `-` 作除数 → skipped，非 division by zero。"""
        store = UFAStore()
        _add(store, "3.1 主要会计数据和财务指标_（份额三）_期末可供分配利润_上年度", "-", None)
        _add(store, "3.1 主要会计数据和财务指标_（份额三）_期末可供分配基金份额利润_上年度", "-", None)
        _add(store, "10 开放式基金份额变动_本报告期期初基金份额总额_（份额三）", "-", None)
        result = FormulaEvaluator().evaluate_formula(
            "ROUND(3.1 主要会计数据和财务指标_期末可供分配基金份额利润_上年度（份额三）,4)"
            "=ROUND(3.1 主要会计数据和财务指标_期末可供分配利润_上年度（份额三）"
            "/10 开放式基金份额变动_本报告期期初基金份额总额_（份额三）,4)",
            store,
        )
        assert result.status == "skipped"
        assert "除数" in (result.message or "") or "披露空值" in (result.message or "")

    def test_real_zero_divisor_still_evaluation_failed(self):
        store = UFAStore()
        _add(store, "A_本年度", "1", Decimal("1"))
        _add(store, "10 开放式基金份额变动_本报告期期初基金份额总额_（份额一）", "0", Decimal("0"))
        result = FormulaEvaluator().evaluate_formula(
            "ROUND(A_本年度,4)=ROUND(A_本年度"
            "/10 开放式基金份额变动_本报告期期初基金份额总额_（份额一）,4)",
            store,
        )
        assert result.status == "evaluation_failed"
        assert result.message == "division by zero"

    def test_placeholder_divisor_still_evaluation_failed(self):
        """有表无字段 → placeholder 0 作除数，仍 evaluation_failed。"""
        store = UFAStore()
        _add(store, "10 开放式基金份额变动_本报告期期末基金份额总额_（份额一）", "100", Decimal("100"))
        _add(store, "A_本年度", "1", Decimal("1"))
        # 期初字段未写入 store，但同表其他字段在 → placeholder
        result = FormulaEvaluator().evaluate_formula(
            "ROUND(A_本年度,4)=ROUND(A_本年度"
            "/10 开放式基金份额变动_本报告期期初基金份额总额_（份额一）,4)",
            store,
        )
        assert result.status == "evaluation_failed"
        assert result.message == "division by zero"

    def test_nz_blank_divisor_keeps_evaluation_failed(self):
        """NZ 语义优先：吞掉 blank 后除零仍 evaluation_failed。"""
        store = UFAStore()
        _add(store, "A_本年度", "1", Decimal("1"))
        _add(store, "B_本年度", "-", None)
        result = FormulaEvaluator().evaluate_formula(
            "A_本年度 = A_本年度 / NZ(B_本年度)",
            store,
        )
        assert result.status == "evaluation_failed"
        assert result.message == "division by zero"


class TestNaWindowBlankR2R5:
    def test_rolling_window_blank_with_current_evidence_is_skipped(self):
        """UFA-14：过去一年 `-`，同份额本年度有值 → skipped。"""
        store = UFAStore()
        _add(
            store,
            "3.1 主要会计数据和财务指标_（份额三）_本期基金份额净值增长率_本年度",
            "1.07%",
            Decimal("0.010700"),
        )
        _add(
            store,
            "3.2.1 基金份额净值增长率及同期业绩比较基准_（份额三）_过去一年_份额净值增长率",
            "-",
            None,
        )
        result = FormulaEvaluator().evaluate_formula(
            "3.1 主要会计数据和财务指标_本期基金份额净值增长率_本年度（份额三） = "
            "3.2.1 基金份额净值增长率及同期业绩比较基准（份额三）_过去一年_份额净值增长率",
            store,
        )
        assert result.status == "skipped"
        assert "披露空值" in (result.message or "")

    def test_prior_year_blank_new_share_is_skipped(self):
        """新份额：上年度 `-` 且期初份额亦 `-` → skipped。"""
        store = UFAStore()
        _add(
            store,
            "3.1 主要会计数据和财务指标_（份额三）_期末可供分配利润_本年度",
            "100",
            Decimal("100"),
        )
        _add(
            store,
            "3.1 主要会计数据和财务指标_（份额三）_期末可供分配利润_上年度",
            "-",
            None,
        )
        _add(store, "10 开放式基金份额变动_本报告期期初基金份额总额_（份额三）", "-", None)
        result = FormulaEvaluator().evaluate_formula(
            "3.1 主要会计数据和财务指标_期末可供分配利润_本年度（份额三） = "
            "3.1 主要会计数据和财务指标_期末可供分配利润_上年度（份额三）",
            store,
        )
        assert result.status == "skipped"

    def test_prior_year_blank_mature_share_stays_field_missing(self):
        """成熟份额：上年度 blank 但期初份额有值 → 真缺口 field_missing。"""
        store = UFAStore()
        _add(
            store,
            "3.1 主要会计数据和财务指标_（份额一）_期末可供分配利润_本年度",
            "100",
            Decimal("100"),
        )
        _add(
            store,
            "3.1 主要会计数据和财务指标_（份额一）_期末可供分配利润_上年度",
            "-",
            None,
        )
        _add(
            store,
            "10 开放式基金份额变动_本报告期期初基金份额总额_（份额一）",
            "749902646.74",
            Decimal("749902646.74"),
        )
        result = FormulaEvaluator().evaluate_formula(
            "3.1 主要会计数据和财务指标_期末可供分配利润_本年度（份额一） = "
            "3.1 主要会计数据和财务指标_期末可供分配利润_上年度（份额一）",
            store,
        )
        assert result.status == "field_missing"

    def test_bilateral_prior_year_blank_is_skipped_not_pass(self):
        """R5：N/A 窗双侧 blank 不再 0=0 pass。"""
        store = UFAStore()
        _add(store, "A_上年度", "-", None)
        _add(store, "B_上年度", "-", None)
        result = FormulaEvaluator().evaluate_formula("A_上年度 = B_上年度", store)
        assert result.status == "skipped"

    def test_current_year_blank_still_field_missing(self):
        """R3 回归：本年度应有值却 `-` → field_missing。"""
        store = UFAStore()
        _add(store, "股票投资_本期末", "5515326963.8", Decimal("5515326963.8"))
        _add(store, "股票_公允价值本年度", "—", None)
        result = FormulaEvaluator().evaluate_formula(
            "股票投资_本期末 = 股票_公允价值本年度",
            store,
        )
        assert result.status == "field_missing"
