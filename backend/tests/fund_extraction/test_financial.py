from fund_extraction.extractors.financial import extract_financial_indicators

from .conftest import MockReader


def test_financial_indicators(meta_annual):
    tables = [
        {
            "index": 0,
            "headers": ["指标", "2024年", "2023年"],
            "rows": [
                ["本期已实现收益", "170,257,295.34", "193,380,532.32"],
                ["本期利润", "204,876,351.62", "153,638,307.98"],
                ["期末基金资产净值", "4,942,890,965.74", "4,500,000,000.00"],
            ],
        }
    ]
    reader = MockReader(tables)
    # inject keyword in full text via table title in first row
    tables[0]["headers"] = ["主要会计数据和财务指标", "2024年", "2023年"]
    rows = extract_financial_indicators(reader, meta_annual)
    assert len(rows) >= 2
    names = {r.indicator_name for r in rows}
    assert any("收益" in n or "利润" in n or "净值" in n for n in names)
