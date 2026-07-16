"""Percent/rate numeric scale healing for cross-period consistency."""

from decimal import Decimal

from fund_extractor.cleaning.cleaner import DataCleaner, heal_percent_numeric, is_percent_field_text


def test_is_percent_field_detects_proportion_and_growth():
    assert is_percent_field_text("占基金总资产的比例")
    assert is_percent_field_text("基金份额累计净值增长率")
    assert not is_percent_field_text("公允价值", "本期末")
    # Must NOT treat interest-rate risk amount tables as percents.
    assert not is_percent_field_text(
        "合计本年度",
        "7.4.13.4.1.1 利率风险敞口_交易性金融资产_合计本年度",
    )


def test_heal_leaves_already_converted_annual_values():
    healed = heal_percent_numeric(
        "80.63",
        Decimal("0.806300"),
        "占基金总资产的比例",
        "8.1 期末基金资产组合情况_权益投资_占基金总资产的比例",
    )
    assert healed == Decimal("0.806300")


def test_heal_converts_legacy_quarterly_percent_numerics():
    healed = heal_percent_numeric(
        "80.63",
        Decimal("80.630000"),
        "占基金总资产的比例",
        "四季报_5.1 报告期末基金资产组合情况_权益投资_占基金总资产的比例",
    )
    assert healed == Decimal("0.8063")


def test_heal_converts_legacy_growth_rate():
    healed = heal_percent_numeric(
        "29.70",
        Decimal("29.700000"),
        "份额净值增长率",
        "四季报_3.2.1 …_自基金合同生效起至今_份额净值增长率",
    )
    assert healed == Decimal("0.2970")


def test_heal_ignores_non_percent_amounts():
    amount = Decimal("5515326963.800000")
    assert (
        heal_percent_numeric(
            "5,515,326,963.80",
            amount,
            "本期末",
            "6.1 资产负债表_其中：股票投资_本期末",
        )
        == amount
    )


def test_cleaner_still_converts_by_column_keyword():
    assert DataCleaner().clean("100.00", "占基金总资产的比例（%）") == Decimal("1.00")
