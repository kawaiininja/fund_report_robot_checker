"""Tests for money market fund (货币型基金) extraction and reconciliation.

Validates:
1. Note 7.4.7.2 adaptive column extraction for money market funds (账面价值/影子定价/偏离金额).
2. Note 7.4.7.2 fair value aliasing (UFA-20, UFA-23).
3. Section 3.1 item alias mapping (本期净值收益率 ↔ 本期基金份额净值增长率 for UFA-K497, UFA-K499).
4. DataCleaner percent detection guard on amount columns (按实际利率计算的账面价值).
"""

from decimal import Decimal

from fund_extractor.cleaning.cleaner import DataCleaner
from fund_extractor.config.models import ExtractRule
from fund_extractor.extraction.field_extractor import FieldExtractor
from fund_extractor.reconciliation.evaluator import FormulaEvaluator
from fund_extractor.ufa.address import ExtractedField
from fund_extractor.ufa.store import UFAStore


class DummyExtractionRules:
    def get_rule(self, report_type: str, table_name: str) -> ExtractRule | None:
        if "7.4.7.2" in table_name:
            return ExtractRule(
                table_name=table_name,
                total_cols=5,
                item_col="A",
                data_start_col="B",
                item_start_row=3,
                column_names=["成本", "应计利息", "公允价值", "公允价值变动"],
                split_col="B",
                split_keyword="上年度",
            )
        return None

    def get_rule_31(self, share_count: int):
        return None


def test_money_fund_7472_adaptive_extraction_and_recon():
    """Verify that money market fund Note 7.4.7.2 extracts fair value equivalent from 账面价值."""
    grid = [
        ["项目", "项目", "本期末  2024年12月31日", "本期末  2024年12月31日", "本期末  2024年12月31日", "本期末  2024年12月31日"],
        ["项目", "项目", "按实际利率计算的账面价值", "影子定价", "偏离金额", "偏离度（%）"],
        ["债券", "交易所市场", "930,181,307.40", "928,691,214.81", "-1,490,092.59", "-0.0010"],
        ["债券", "银行间市场", "62,154,371,575.15", "62,215,470,226.89", "61,098,651.74", "0.0416"],
        ["债券", "合计", "63,084,552,882.55", "63,144,161,441.70", "59,608,559.15", "0.0406"],
        ["资产支持证券", "资产支持证券", "-", "-", "-", "-"],
        ["合计", "合计", "63,084,552,882.55", "63,144,161,441.70", "59,608,559.15", "0.0406"],
        ["项目", "项目", "上年度末  2023年12月31日", "上年度末  2023年12月31日", "上年度末  2023年12月31日", "上年度末  2023年12月31日"],
        ["项目", "项目", "按实际利率计算的账面价值", "影子定价", "偏离金额", "偏离度（%）"],
        ["债券", "交易所市场", "669,196,862.09", "669,191,946.86", "-4,915.23", "0.0000"],
        ["债券", "银行间市场", "67,403,852,351.27", "67,467,378,723.50", "63,526,372.23", "0.0394"],
        ["债券", "合计", "68,073,049,213.36", "68,136,570,670.36", "63,521,457.00", "0.0394"],
        ["资产支持证券", "资产支持证券", "-", "-", "-", "-"],
        ["合计", "合计", "68,073,049,213.36", "68,136,570,670.36", "63,521,457.00", "0.0394"],
    ]

    extractor = FieldExtractor(extraction_rules=DummyExtractionRules())
    fields = extractor.extract(
        report_type="年报",
        table_name="7.4.7.2 交易性金融资产",
        share=None,
        sub_table=None,
        row_range=(0, len(grid)),
        col_range=(0, 6),
        grid=grid,
    )

    store = UFAStore()
    for f in fields:
        store.add(f)

    # Add 7.1 balance sheet fields (本年度 and 上年度)
    store.add(ExtractedField(
        table_name="7.1 资产负债表",
        item="交易性金融资产",
        period="本年度",
        raw_value="63,084,552,882.55",
        numeric_value=Decimal("63084552882.55"),
        ufa="7.1 资产负债表_交易性金融资产_本年度",
    ))
    store.add(ExtractedField(
        table_name="7.1 资产负债表",
        item="交易性金融资产",
        period="上年度",
        raw_value="68,073,049,213.36",
        numeric_value=Decimal("68073049213.36"),
        ufa="7.1 资产负债表_交易性金融资产_上年度",
    ))

    evaluator = FormulaEvaluator()

    # UFA-23 (本年度)
    res23 = evaluator.evaluate_formula(
        "7.1 资产负债表_交易性金融资产_本年度 = 7.4.7.2 交易性金融资产_合计_公允价值本年度",
        store,
    )
    assert res23.status == "pass", f"Expected pass for UFA-23 on money fund, got: {res23}"
    assert res23.left_value == Decimal("63084552882.55")
    assert res23.right_value == Decimal("63084552882.55")

    # UFA-20 (上年度)
    res20 = evaluator.evaluate_formula(
        "7.1 资产负债表_交易性金融资产_上年度 = 7.4.7.2 交易性金融资产_合计_公允价值上年度",
        store,
    )
    assert res20.status == "pass", f"Expected pass for UFA-20 on money fund, got: {res20}"
    assert res20.left_value == Decimal("68073049213.36")
    assert res20.right_value == Decimal("68073049213.36")


def test_money_fund_31_yield_rate_alias_recon():
    """Verify that 3.1 本期净值收益率 matches formula requesting 本期基金份额净值增长率."""
    store = UFAStore()
    # Extracted from money market fund 3.1 table
    store.add(ExtractedField(
        table_name="3.1 主要会计数据和财务指标",
        share="（份额一）",
        item="本期净值收益率",
        period="本年度",
        raw_value="1.6201%",
        numeric_value=Decimal("0.016201"),
        ufa="3.1 主要会计数据和财务指标_（份额一）_本期净值收益率_本年度",
    ))
    store.add(ExtractedField(
        table_name="3.1 主要会计数据和财务指标",
        share="（份额二）",
        item="本期净值收益率",
        period="本年度",
        raw_value="1.8629%",
        numeric_value=Decimal("0.018629"),
        ufa="3.1 主要会计数据和财务指标_（份额二）_本期净值收益率_本年度",
    ))

    # Q4 report field in cross-period namespace
    store.add(ExtractedField(
        table_name="3.2.1 基金份额净值增长率及同期业绩比较基准",
        share="（份额一）",
        item="过去一年_份额净值增长率",
        period="过去一年",
        raw_value="1.6201%",
        numeric_value=Decimal("0.016201"),
        ufa="4季度报_3.2.1 基金份额净值增长率及同期业绩比较基准_（份额一）_过去一年_份额净值增长率",
    ))
    store.add(ExtractedField(
        table_name="3.2.1 基金份额净值增长率及同期业绩比较基准",
        share="（份额二）",
        item="过去一年_份额净值增长率",
        period="过去一年",
        raw_value="1.8629%",
        numeric_value=Decimal("0.018629"),
        ufa="4季度报_3.2.1 基金份额净值增长率及同期业绩比较基准_（份额二）_过去一年_份额净值增长率",
    ))

    evaluator = FormulaEvaluator()
    res1 = evaluator.evaluate_formula(
        "3.1 主要会计数据和财务指标_本期基金份额净值增长率_本年度（份额一） = 四季报_3.2.1 基金份额净值增长率及同期业绩比较基准（份额一）_过去一年_份额净值增长率",
        store,
    )
    assert res1.status == "pass", f"Expected pass for UFA-K497, got {res1}"
    assert res1.left_value == Decimal("0.016201")
    assert res1.right_value == Decimal("0.016201")

    res2 = evaluator.evaluate_formula(
        "3.1 主要会计数据和财务指标_本期基金份额净值增长率_本年度（份额二） = 四季报_3.2.1 基金份额净值增长率及同期业绩比较基准（份额二）_过去一年_份额净值增长率",
        store,
    )
    assert res2.status == "pass", f"Expected pass for UFA-K499, got {res2}"
    assert res2.left_value == Decimal("0.018629")
    assert res2.right_value == Decimal("0.018629")


def test_cleaner_does_not_divide_carrying_value_by_100():
    """Verify DataCleaner does not treat '按实际利率计算的账面价值' as percent."""
    cleaner = DataCleaner()
    val = cleaner.clean("63,084,552,882.55", column_name="按实际利率计算的账面价值")
    assert val == Decimal("63084552882.55")

    # Regular percent should still convert
    pct = cleaner.clean("1.6201%", column_name="份额净值增长率")
    assert pct == Decimal("0.016201")
