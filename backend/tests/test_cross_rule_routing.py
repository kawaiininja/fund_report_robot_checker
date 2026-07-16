"""Cross-period rule routing: foreign-period internal formulas stay out of scope."""

from decimal import Decimal
from unittest.mock import MagicMock

from fund_extractor.reconciliation.engine import ReconciliationEngine
from fund_extractor.reconciliation.models import ReconciliationRule
from fund_extractor.ufa.address import ExtractedField
from fund_extractor.ufa.store import UFAStore


def _engine() -> ReconciliationEngine:
    return ReconciliationEngine(data_loader=MagicMock(), sink=MagicMock())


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
