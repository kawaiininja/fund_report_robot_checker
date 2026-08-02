"""Cross-period rule routing: foreign-period internal formulas stay out of scope."""

from decimal import Decimal
from unittest.mock import MagicMock

from fund_extractor.reconciliation.data_loader import ExtractionRunMeta
from fund_extractor.reconciliation.engine import ReconciliationEngine
from fund_extractor.reconciliation.models import ReconciliationRule
from fund_extractor.ufa.address import ExtractedField
from fund_extractor.ufa.store import UFAStore


def _engine() -> ReconciliationEngine:
    return ReconciliationEngine(data_loader=MagicMock(), sink=MagicMock())


def _meta(*, report_type: str, period: str, fund_code: str = "001071") -> ExtractionRunMeta:
    return ExtractionRunMeta(
        run_id="run-1",
        fund_code=fund_code,
        report_type=report_type,
        period=period,
        source_file="x.docx",
        status="success",
    )


def _quarterly_store() -> UFAStore:
    store = UFAStore()
    store.add(
        ExtractedField(
            table_name="5.1 报告期末基金资产组合情况",
            item="其他资产",
            period="金额",
            raw_value="100",
            numeric_value=Decimal("100"),
            ufa="5.1 报告期末基金资产组合情况_其他资产_金额",
        )
    )
    store.add(
        ExtractedField(
            table_name="5.11.3 其他资产构成",
            item="合计",
            period="金额（元）",
            raw_value="100",
            numeric_value=Decimal("100"),
            ufa="5.11.3 其他资产构成_合计_金额（元）",
        )
    )
    return store


def test_detects_single_prefix_internal_midyear_formula():
    engine = _engine()
    refs = [
        "中报_6.1 资产负债表_其中：股票投资_本期末",
        "中报_6.4.7.2 交易性金融资产_股票_公允价值本年度",
    ]
    assert engine._is_foreign_period_internal_rule(refs) is True


def test_keeps_true_cross_current_vs_midyear():
    engine = _engine()
    refs = [
        "7.1 资产负债表_其中：股票投资_上年度",
        "中报_6.1 资产负债表_其中：股票投资_上年度",
    ]
    assert engine._is_foreign_period_internal_rule(refs) is False


def test_keeps_cross_between_two_history_prefixes():
    engine = _engine()
    refs = [
        "中报_2.1 基金基本情况_基金主代码_（份额二）",
        "四季报_2 基金产品概况_下属分级基金的交易代码_（份额二）",
    ]
    assert engine._is_foreign_period_internal_rule(refs) is False


def test_filter_routes_midyear_internal_out_of_cross_active_set():
    engine = _engine()
    store = UFAStore()
    store.add(
        ExtractedField(
            table_name="7.1 资产负债表",
            item="其中：股票投资",
            period="上年度",
            raw_value="1",
            numeric_value=Decimal("1"),
            ufa="7.1 资产负债表_其中：股票投资_上年度",
        )
    )
    rules = [
        ReconciliationRule(
            formula="中报_6.1 资产负债表_其中：股票投资_本期末 = 中报_6.4.7.2 交易性金融资产_股票_公允价值本年度",
            rule_no="875",
            rule_sheet="跨期勾稽",
        ),
        ReconciliationRule(
            formula="7.1 资产负债表_其中：股票投资_上年度 = 中报_6.1 资产负债表_其中：股票投资_上年度",
            rule_no="900",
            rule_sheet="跨期勾稽",
        ),
    ]
    active, skipped_new, skipped_hist = engine._filter_rules_for_context(
        rules=rules,
        scope="cross",
        current_store=store,
        available_prefixes={"中报"},
    )
    assert [r.rule_no for r in active] == ["900"]
    assert skipped_new == []
    assert skipped_hist == []


def test_self_period_prefixes_for_quarterly_and_semi():
    engine = _engine()
    assert engine._self_period_canonical_prefixes(_meta(report_type="季报", period="2026Q1")) == {
        "1季度报"
    }
    assert "一季报" in engine._self_period_prefix_tokens(_meta(report_type="季报", period="2026Q1"))
    assert engine._self_period_canonical_prefixes(_meta(report_type="中报", period="2025")) == {
        "中报"
    }
    assert engine._self_period_canonical_prefixes(_meta(report_type="年报", period="2025")) == set()


def test_current_scope_keeps_q1_prefixed_internal_formula():
    """Regression: 一季报_A=一季报_B must run in current scope for Q1 reports."""
    engine = _engine()
    store = _quarterly_store()
    rules = [
        ReconciliationRule(
            formula=(
                "一季报_5.1 报告期末基金资产组合情况_其他资产_金额"
                " = 一季报_5.11.3 其他资产构成_合计_金额（元）"
            ),
            rule_no="441",
            rule_sheet="当期勾稽",
            remark="一季报",
        ),
        ReconciliationRule(
            formula=(
                "二季报_5.1 报告期末基金资产组合情况_其他资产_金额"
                " = 二季报_5.11.3 其他资产构成_合计_金额（元）"
            ),
            rule_no="449",
            rule_sheet="当期勾稽",
            remark="二季报",
        ),
        ReconciliationRule(
            formula="7.1 资产负债表_资产总计_本期末 = 7.1 资产负债表_负债和净资产总计_本期末",
            rule_no="ANNUAL-1",
            rule_sheet="当期勾稽",
            remark="年报",
        ),
    ]
    active, skipped_new, skipped_hist = engine._filter_rules_for_context(
        rules=rules,
        scope="current",
        current_store=store,
        available_prefixes=set(),
        meta=_meta(report_type="季报", period="2026Q1"),
    )
    assert [r.rule_no for r in active] == ["441"]
    assert skipped_new == []
    assert skipped_hist == []


def test_current_scope_keeps_semi_prefixed_internal_formula():
    engine = _engine()
    store = UFAStore()
    store.add(
        ExtractedField(
            table_name="6.1 资产负债表",
            item="净资产合计",
            period="本期末",
            raw_value="10",
            numeric_value=Decimal("10"),
            ufa="6.1 资产负债表_净资产合计_本期末",
        )
    )
    store.add(
        ExtractedField(
            table_name="6.3 净资产变动表",
            item="四、本期期末净资产_净资产合计本年度",
            period="",
            raw_value="10",
            numeric_value=Decimal("10"),
            ufa="6.3 净资产变动表_四、本期期末净资产_净资产合计本年度",
        )
    )
    rules = [
        ReconciliationRule(
            formula=(
                "中报_6.1 资产负债表_净资产合计_本期末"
                " = 中报_6.3 净资产变动表_四、本期期末净资产_净资产合计本年度"
            ),
            rule_no="264",
            rule_sheet="当期勾稽",
            remark="中报",
        ),
    ]
    active, _, _ = engine._filter_rules_for_context(
        rules=rules,
        scope="current",
        current_store=store,
        available_prefixes=set(),
        meta=_meta(report_type="中报", period="2025"),
    )
    assert [r.rule_no for r in active] == ["264"]


def test_q1_prefixed_internal_still_routed_out_of_cross():
    """Self-period internals belong to current scope, not cross."""
    engine = _engine()
    store = _quarterly_store()
    rules = [
        ReconciliationRule(
            formula=(
                "一季报_5.1 报告期末基金资产组合情况_其他资产_金额"
                " = 一季报_5.11.3 其他资产构成_合计_金额（元）"
            ),
            rule_no="441",
            rule_sheet="当期勾稽",
        ),
    ]
    active, _, _ = engine._filter_rules_for_context(
        rules=rules,
        scope="cross",
        current_store=store,
        available_prefixes={"1季度报"},
        meta=_meta(report_type="季报", period="2026Q1"),
    )
    assert active == []


def test_self_period_aliases_make_prefixed_formula_evaluable():
    engine = _engine()
    store = _quarterly_store()
    aliased = engine._with_self_period_aliases(
        store, engine._self_period_prefix_tokens(_meta(report_type="季报", period="2026Q1")),
    )
    assert aliased.get("一季报_5.1 报告期末基金资产组合情况_其他资产_金额") == Decimal("100")
    assert aliased.get("1季度报_5.11.3 其他资产构成_合计_金额（元）") == Decimal("100")


def test_current_scope_keeps_semi_rule_with_share_in_table_name():
    """Regression: 公式表名含（份额一）而提取键为 …未分配利润_（份额一）_ 时不得静默丢弃。"""
    engine = _engine()
    store = UFAStore()
    store.add(
        ExtractedField(
            table_name="2.1 基金基本情况",
            item="报告期末下属分级基金的份额总额",
            period="（份额一）",
            raw_value="100",
            numeric_value=Decimal("100"),
            ufa="2.1 基金基本情况_报告期末下属分级基金的份额总额_（份额一）",
        )
    )
    store.add(
        ExtractedField(
            table_name="6.4.7.7 实收基金",
            item="本期末",
            period="基金份额",
            share="（份额一）",
            raw_value="100",
            numeric_value=Decimal("100"),
            ufa="6.4.7.7 实收基金_（份额一）_本期末_基金份额",
        )
    )
    rules = [
        ReconciliationRule(
            formula=(
                "中报_2.1 基金基本情况_报告期末下属分级基金的份额总额_（份额一）"
                " = 中报_6.4.7.7 实收基金（份额一）_本期末_基金份额"
            ),
            rule_no="267",
            applicable_report_types=["中报"],
        ),
    ]
    active, _, _ = engine._filter_rules_for_context(
        rules=rules,
        scope="current",
        current_store=store,
        available_prefixes=set(),
        meta=_meta(report_type="中报", period="2024"),
    )
    assert [r.rule_no for r in active] == ["267"]


def test_cross_scope_skips_annual_period_formula_on_semi_extract():
    """粘合式年度期间标签（实收基金上年度）在中报上必须显式跳过：
    中报 6.3「上年度」列是上年同期可比期间（半年），与年报「本年度」
    全年度口径天然不等，保留评估只会产生伪 failed（2024 中报 25 条）。
    跳过带原因（skipped_hist），不是早先的静默丢弃。"""
    engine = _engine()
    store = UFAStore()
    store.add(
        ExtractedField(
            table_name="6.3 净资产变动表",
            item="一、上期期末净资产",
            period="实收基金上年度",
            raw_value="10",
            numeric_value=Decimal("10"),
            ufa="6.3 净资产变动表_一、上期期末净资产_实收基金上年度",
        )
    )
    rules = [
        ReconciliationRule(
            formula=(
                "7.3 净资产变动表_一、上期期末净资产_实收基金上年度"
                " = 去年报_7.3 净资产变动表_一、上期期末净资产_实收基金本年度"
            ),
            rule_no="113",
        ),
    ]
    active, _, skipped_hist = engine._filter_rules_for_context(
        rules=rules,
        scope="cross",
        current_store=store,
        available_prefixes={"去年年报"},
        meta=_meta(report_type="中报", period="2024"),
    )
    assert active == []
    assert [r.rule_no for r, _ in skipped_hist] == ["113"]
    assert "年度期间" in skipped_hist[0][1]


def test_detects_same_rolling_window_across_periods():
    engine = _engine()
    assert engine._same_rolling_window_across_periods(
        "3.2.1 …（份额一）_过去三个月_份额净值增长率 = "
        "四季报_3.2.1 …（份额一）_过去三个月_份额净值增长率",
        {"4季度报"},
    )
    assert engine._same_rolling_window_across_periods(
        "3.2.1 …_过去三年_业绩表现差额 = 四季报_3.2.1 …_过去三年_业绩表现差额",
        {"4季度报"},
    )
    # Cumulative-from-inception is not a rolling window.
    assert not engine._same_rolling_window_across_periods(
        "3.2.1 …_自基金合同生效起至今_份额净值增长率 = "
        "四季报_3.2.1 …_自基金合同生效起至今_份额净值增长率",
        {"4季度报"},
    )
    # No history prefix → not a cross-period rolling equality.
    assert not engine._same_rolling_window_across_periods(
        "3.2.1 …_过去三个月_A = 3.2.1 …_过去三个月_B",
        set(),
    )


def test_cross_scope_auto_skips_rolling_window_equality():
    """2025Q1: 20 false fails were 3.2.1 过去N月/年 = 四季报 same window."""
    engine = _engine()
    store = UFAStore()
    store.add(
        ExtractedField(
            table_name="3.2.1",
            item="份额净值增长率",
            period="过去三个月",
            raw_value="0.79%",
            numeric_value=Decimal("0.0079"),
            ufa="3.2.1 基金份额净值增长率及同期业绩比较基准_（份额一）_过去三个月_份额净值增长率",
        )
    )
    rules = [
        ReconciliationRule(
            formula=(
                "3.2.1 基金份额净值增长率及同期业绩比较基准（份额一）_"
                "过去三个月_份额净值增长率 = "
                "四季报_3.2.1 基金份额净值增长率及同期业绩比较基准（份额一）_"
                "过去三个月_份额净值增长率"
            ),
            rule_no="501",
            rule_sheet="跨期勾稽",
        ),
        ReconciliationRule(
            formula=(
                "3.2.1 基金份额净值增长率及同期业绩比较基准（份额一）_"
                "自基金合同生效起至今_份额净值增长率 = "
                "四季报_3.2.1 基金份额净值增长率及同期业绩比较基准（份额一）_"
                "自基金合同生效起至今_份额净值增长率"
            ),
            rule_no="509",
            rule_sheet="跨期勾稽",
        ),
    ]
    active, _, skipped_hist = engine._filter_rules_for_context(
        rules=rules,
        scope="cross",
        current_store=store,
        available_prefixes={"4季度报"},
        meta=_meta(report_type="季报", period="2025Q1"),
    )
    assert [r.rule_no for r in active] == ["509"]
    assert [r.rule_no for r, _ in skipped_hist] == ["501"]
    assert "滚动窗口" in skipped_hist[0][1]


def test_cross_scope_skips_annual_anchored_equality_on_semi():
    """2025中报 46 条伪 failed：年报锚定等值规则在中报上恒不成立。

    本期末 = 四季报_期末 仅在本期为年报时日期重合（12-31）；
    上年度末 = 中报_上年度末 在中报本期时 中报_ 解析为去年中报，
    比的是两个不同年末。修复 = applicable_report_types 打标，
    中报本期必须带原因跳过，年报本期保留评估。"""
    engine = _engine()
    store = UFAStore()
    store.add(
        ExtractedField(
            table_name="6.4.7.8 未分配利润",
            item="上年度末",
            period="未分配利润合计",
            share="（份额一）",
            raw_value="100",
            numeric_value=Decimal("100"),
            ufa="6.4.7.8 未分配利润_（份额一）_上年度末_未分配利润合计",
        )
    )
    rules = [
        ReconciliationRule(
            formula=(
                "7.4.7.7 实收基金（份额二）_本期末_基金份额 = "
                "四季报_2 基金产品概况_报告期末下属分级基金的份额总额_（份额二）"
            ),
            rule_no="199",
            rule_sheet="跨期勾稽",
            applicable_report_types=["年报"],
        ),
        ReconciliationRule(
            formula=(
                "7.4.7.8 未分配利润（份额一）_上年度末_未分配利润合计 = "
                "中报_6.4.7.8 未分配利润（份额一）_上年度末_未分配利润合计"
            ),
            rule_no="517",
            rule_sheet="跨期勾稽",
            applicable_report_types=["年报", "三季报", "四季报"],
        ),
    ]
    active, _, skipped_hist = engine._filter_rules_for_context(
        rules=rules,
        scope="cross",
        current_store=store,
        available_prefixes={"4季度报", "中报"},
        meta=_meta(report_type="中报", period="2025"),
    )
    assert active == []
    assert [r.rule_no for r, _ in skipped_hist] == ["199", "517"]
    assert all("不适用本期报告类型" in reason for _, reason in skipped_hist)

    annual_store = UFAStore()
    annual_store.add(
        ExtractedField(
            table_name="7.4.7.7 实收基金",
            item="本期末",
            period="基金份额",
            share="（份额二）",
            raw_value="100",
            numeric_value=Decimal("100"),
            ufa="7.4.7.7 实收基金_（份额二）_本期末_基金份额",
        )
    )
    annual_store.add(
        ExtractedField(
            table_name="7.4.7.7 实收基金",
            item="本期末",
            period="基金份额",
            share="（份额一）",
            raw_value="100",
            numeric_value=Decimal("100"),
            ufa="7.4.7.7 实收基金_（份额一）_本期末_基金份额",
        )
    )
    annual_store.add(
        ExtractedField(
            table_name="7.4.7.8 未分配利润",
            item="上年度末",
            period="未分配利润合计",
            share="（份额一）",
            raw_value="100",
            numeric_value=Decimal("100"),
            ufa="7.4.7.8 未分配利润_（份额一）_上年度末_未分配利润合计",
        )
    )
    active, _, skipped_hist = engine._filter_rules_for_context(
        rules=rules,
        scope="cross",
        current_store=annual_store,
        available_prefixes={"4季度报", "中报"},
        meta=_meta(report_type="年报", period="2024"),
    )
    assert [r.rule_no for r in active] == ["199", "517"]


def test_empty_arts_annual_vs_mid_inferred_as_annual_only():
    """Untagged 7.1…=中报_… must not run on 季报 (empty arts ≠ all types)."""
    engine = _engine()
    store = UFAStore()
    store.add(
        ExtractedField(
            table_name="7.1 资产负债表",
            item="其中：股票投资",
            period="上年度",
            raw_value="1",
            numeric_value=Decimal("1"),
            ufa="7.1 资产负债表_其中：股票投资_上年度",
        )
    )
    rules = [
        ReconciliationRule(
            formula="7.1 资产负债表_其中：股票投资_上年度 = 中报_6.1 资产负债表_其中：股票投资_上年度",
            rule_no="205",
            rule_sheet="跨期勾稽",
        ),
        ReconciliationRule(
            formula=(
                "7.4.7.2 交易性金融资产_股票_公允价值上年度"
                " = 中报_6.1 资产负债表_其中：股票投资_上年度"
            ),
            rule_no="206",
            rule_sheet="跨期勾稽",
            applicable_report_types=["年报"],
        ),
    ]
    active, _, skipped_hist = engine._filter_rules_for_context(
        rules=rules,
        scope="cross",
        current_store=store,
        available_prefixes={"中报"},
        meta=_meta(report_type="季报", period="2024Q1"),
    )
    assert active == []
    assert {r.rule_no for r, _ in skipped_hist} == {"205", "206"}
    assert all("报告类型" in reason for _, reason in skipped_hist)

    annual_store = UFAStore()
    annual_store.add(
        ExtractedField(
            table_name="7.1 资产负债表",
            item="其中：股票投资",
            period="上年度",
            raw_value="1",
            numeric_value=Decimal("1"),
            ufa="7.1 资产负债表_其中：股票投资_上年度",
        )
    )
    active, _, skipped_hist = engine._filter_rules_for_context(
        rules=rules,
        scope="cross",
        current_store=annual_store,
        available_prefixes={"中报"},
        meta=_meta(report_type="年报", period="2024"),
    )
    # 205 is evaluable; 206 needs 7.4.7.2 table which this fixture omits.
    assert [r.rule_no for r in active] == ["205"]
    assert not any(r.rule_no == "205" for r, _ in skipped_hist)


def test_cross_scope_keeps_semi_self_prefixed_cross_rule():
    """G-中报 生成规则的 中报_ 是本期自身前缀，不是缺失的历史报告。

    2024 中报 cross run 里 34 条 G-中报 跨期规则全部被误跳为
    「历史报告缺失，缺失前缀: 中报」——cross scope 的 needed_prefixes
    未像 current scope 那样排除 self_canonical。本期前缀应视为天然可用。
    """
    engine = _engine()
    store = UFAStore()
    store.add(
        ExtractedField(
            table_name="7.1 期末基金资产组合情况",
            item="合计",
            period="占基金总资产的比例",
            raw_value="1",
            numeric_value=Decimal("1"),
            ufa="7.1 期末基金资产组合情况_合计_占基金总资产的比例",
        )
    )
    rules = [
        ReconciliationRule(
            formula=(
                "中报_7.1 期末基金资产组合情况_合计_占基金总资产的比例"
                " = 去年报_8.1 期末基金资产组合情况_合计_占基金总资产的比例"
            ),
            rule_no="G-中报-192",
            rule_sheet="跨期勾稽",
            applicable_report_types=["中报"],
        ),
    ]
    active, _, skipped_hist = engine._filter_rules_for_context(
        rules=rules,
        scope="cross",
        current_store=store,
        available_prefixes={"去年年报"},
        meta=_meta(report_type="中报", period="2024"),
    )
    assert [r.rule_no for r in active] == ["G-中报-192"]
    assert skipped_hist == []


def test_cross_scope_still_skips_when_true_history_missing():
    """排除本期前缀后，真实历史前缀缺失仍须跳过。"""
    engine = _engine()
    store = UFAStore()
    store.add(
        ExtractedField(
            table_name="7.1 期末基金资产组合情况",
            item="合计",
            period="占基金总资产的比例",
            raw_value="1",
            numeric_value=Decimal("1"),
            ufa="7.1 期末基金资产组合情况_合计_占基金总资产的比例",
        )
    )
    rules = [
        ReconciliationRule(
            formula=(
                "中报_7.1 期末基金资产组合情况_合计_占基金总资产的比例"
                " = 去年报_8.1 期末基金资产组合情况_合计_占基金总资产的比例"
            ),
            rule_no="G-中报-192",
            rule_sheet="跨期勾稽",
            applicable_report_types=["中报"],
        ),
    ]
    active, _, skipped_hist = engine._filter_rules_for_context(
        rules=rules,
        scope="cross",
        current_store=store,
        available_prefixes=set(),
        meta=_meta(report_type="中报", period="2024"),
    )
    assert active == []
    assert [r.rule_no for r, _ in skipped_hist] == ["G-中报-192"]
    assert "去年年报" in skipped_hist[0][1]
