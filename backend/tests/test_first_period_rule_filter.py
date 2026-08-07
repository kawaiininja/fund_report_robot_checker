"""首期报告无上年度可比列：引用 …_上年度/_前年度 字段的规则应判 N/A 跳过。

回归背景：021937（2025-03-11 成立）2025 中报/年报均为首期报告，资产负债表
等表不存在「上年度」列；当期/跨期规则引用这些字段全部 field_missing，
在问题中心产生 45 条「[提取缺失] 数据稽核」误报。

修复：规则引用的字段若以上年度/前年度期间标签结尾，且基金成立日晚于该
上年度末（基金在该年度不存在），规则判 N/A——current scope 静默跳过，
cross scope 落 skipped_missing_history（不产生问题）。
"""

from datetime import date
from decimal import Decimal
from unittest.mock import MagicMock

from fund_extractor.reconciliation.data_loader import ExtractionRunMeta
from fund_extractor.reconciliation.engine import ReconciliationEngine
from fund_extractor.reconciliation.models import ReconciliationRule
from fund_extractor.ufa.address import ExtractedField
from fund_extractor.ufa.store import UFAStore

FIRST_YEAR_FUND = date(2025, 3, 11)   # 021937：2025 年为首期
MATURE_FUND = date(2019, 6, 6)        # 007213：早已成立，上年度列存在


def _engine(year: int = 2025) -> ReconciliationEngine:
    engine = ReconciliationEngine(data_loader=MagicMock(), sink=MagicMock())
    engine.data_loader._extract_year.return_value = year
    return engine


def _meta(report_type: str, period: str) -> ExtractionRunMeta:
    return ExtractionRunMeta(
        run_id="run-1",
        fund_code="021937",
        report_type=report_type,
        period=period,
        source_file="x.docx",
        status="success",
    )


def _semi_store() -> UFAStore:
    """首期中报提取结果：6.1/6.3 只有本期列。"""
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
            item="二、本期期初净资产_净资产合计本年度",
            period="",
            raw_value="10",
            numeric_value=Decimal("10"),
            ufa="6.3 净资产变动表_二、本期期初净资产_净资产合计本年度",
        )
    )
    return store


def _annual_store() -> UFAStore:
    store = UFAStore()
    store.add(
        ExtractedField(
            table_name="7.4.7.2 交易性金融资产",
            item="股票_公允价值",
            period="上年度",
            raw_value="10",
            numeric_value=Decimal("10"),
            ufa="7.4.7.2 交易性金融资产_股票_公允价值上年度",
        )
    )
    return store


# ---- current scope ----


def test_current_scope_skips_prior_year_rule_on_first_period_semi():
    """首期中报：引用 中报_…_上年度 的当期规则判 N/A。"""
    engine = _engine()
    rules = [
        ReconciliationRule(
            formula=(
                "中报_6.3 净资产变动表_二、本期期初净资产_净资产合计本年度"
                " = 中报_6.1 资产负债表_净资产合计_上年度"
            ),
            rule_no="271",
            rule_sheet="当期勾稽",
            remark="中报",
        ),
    ]
    active, _, _ = engine._filter_rules_for_context(
        rules=rules,
        scope="current",
        current_store=_semi_store(),
        available_prefixes=set(),
        meta=_meta(report_type="中报", period="2025"),
        establish_date=FIRST_YEAR_FUND,
    )
    assert active == []


def test_current_scope_keeps_prior_year_rule_for_mature_fund():
    """成立多年的基金：中报上年度列存在，规则照常执行。"""
    engine = _engine()
    rules = [
        ReconciliationRule(
            formula=(
                "中报_6.3 净资产变动表_二、本期期初净资产_净资产合计本年度"
                " = 中报_6.1 资产负债表_净资产合计_上年度"
            ),
            rule_no="271",
            rule_sheet="当期勾稽",
            remark="中报",
        ),
    ]
    active, _, _ = engine._filter_rules_for_context(
        rules=rules,
        scope="current",
        current_store=_semi_store(),
        available_prefixes=set(),
        meta=_meta(report_type="中报", period="2025"),
        establish_date=MATURE_FUND,
    )
    assert [r.rule_no for r in active] == ["271"]


def test_current_scope_keeps_current_period_rule_on_first_period_semi():
    """首期中报：仅引用本期列的规则不受影响。"""
    engine = _engine()
    rules = [
        ReconciliationRule(
            formula=(
                "中报_6.1 资产负债表_净资产合计_本期末"
                " = 中报_6.3 净资产变动表_二、本期期初净资产_净资产合计本年度"
            ),
            rule_no="264",
            rule_sheet="当期勾稽",
            remark="中报",
        ),
    ]
    active, _, _ = engine._filter_rules_for_context(
        rules=rules,
        scope="current",
        current_store=_semi_store(),
        available_prefixes=set(),
        meta=_meta(report_type="中报", period="2025"),
        establish_date=FIRST_YEAR_FUND,
    )
    assert [r.rule_no for r in active] == ["264"]


def test_current_scope_keeps_rule_when_establish_date_unknown():
    """成立日期缺失时保守放行（维持现状，由归因模块兜底）。"""
    engine = _engine()
    rules = [
        ReconciliationRule(
            formula=(
                "中报_6.3 净资产变动表_二、本期期初净资产_净资产合计本年度"
                " = 中报_6.1 资产负债表_净资产合计_上年度"
            ),
            rule_no="271",
            rule_sheet="当期勾稽",
            remark="中报",
        ),
    ]
    active, _, _ = engine._filter_rules_for_context(
        rules=rules,
        scope="current",
        current_store=_semi_store(),
        available_prefixes=set(),
        meta=_meta(report_type="中报", period="2025"),
        establish_date=None,
    )
    assert [r.rule_no for r in active] == ["271"]


# ---- cross scope ----

_CROSS_FORMULA = (
    "7.4.7.2 交易性金融资产_股票_公允价值上年度"
    " = 中报_6.1 资产负债表_其中：股票投资_上年度"
)


def _cross_rule() -> ReconciliationRule:
    return ReconciliationRule(
        formula=_CROSS_FORMULA,
        rule_no="K206",
        rule_sheet="跨期勾稽",
    )


def test_cross_scope_skips_prior_year_rule_on_first_period_annual():
    """首期年报：跨期规则两侧都是上年度字段，中报侧无上年度列 → N/A。"""
    engine = _engine()
    active, _, skipped_hist = engine._filter_rules_for_context(
        rules=[_cross_rule()],
        scope="cross",
        current_store=_annual_store(),
        available_prefixes={"中报"},
        meta=_meta(report_type="年报", period="2025"),
        establish_date=FIRST_YEAR_FUND,
    )
    assert active == []
    assert len(skipped_hist) == 1
    assert skipped_hist[0][0].rule_no == "K206"
    assert "上年度" in skipped_hist[0][1]


def test_cross_scope_keeps_prior_year_rule_for_mature_fund():
    engine = _engine()
    active, _, skipped_hist = engine._filter_rules_for_context(
        rules=[_cross_rule()],
        scope="cross",
        current_store=_annual_store(),
        available_prefixes={"中报"},
        meta=_meta(report_type="年报", period="2025"),
        establish_date=MATURE_FUND,
    )
    assert [r.rule_no for r in active] == ["K206"]
    assert skipped_hist == []


def test_glued_prior_year_segment_detected():
    """粘合式期间标签（净资产合计上年度）同样识别。"""
    engine = _engine()
    assert engine._rule_references_unavailable_prior_year(
        ReconciliationRule(
            formula=(
                "中报_6.3 净资产变动表_一、上期期末净资产_净资产合计上年度"
                " = 中报_6.1 资产负债表_净资产合计_上年度"
            ),
            rule_no="X1",
            rule_sheet="当期勾稽",
        ),
        FIRST_YEAR_FUND,
        _meta(report_type="中报", period="2025"),
    ) is True


def test_history_prefix_base_year_resolution():
    """年报 2025 跨期公式引用 去年报_…_上年度：基年 2024，上年度=2023。

    基金 2024-06 成立：去年报（2024）存在但其上年度（2023）不存在 → N/A。
    """
    engine = _engine()
    assert engine._rule_references_unavailable_prior_year(
        ReconciliationRule(
            formula=(
                "7.1 资产负债表_货币资金_上年度"
                " = 去年报_7.1 资产负债表_货币资金_上年度"
            ),
            rule_no="X2",
            rule_sheet="跨期勾稽",
        ),
        date(2024, 6, 1),
        _meta(report_type="年报", period="2025"),
    ) is True
