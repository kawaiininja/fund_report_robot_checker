from fund_extraction.extractors.share_changes import extract_share_changes

from .conftest import MockReader


def test_share_changes_full_fields(meta_annual):
    tables = [
        {
            "index": 0,
            "headers": ["项目", "金额（份）"],
            "rows": [
                ["报告期期初基金份额总额", "412,345,678.90"],
                ["报告期期间基金总申购份额", "123,456,789.01"],
                ["报告期期间基金总赎回份额", "98,765,432.10"],
                ["报告期期末基金份额总额", "437,036,035.81"],
            ],
        }
    ]
    reader = MockReader(tables)
    rows = extract_share_changes(reader, meta_annual)
    assert len(rows) == 1
    sc = rows[0]
    assert sc.begin_share == "412,345,678.90"
    assert sc.subscription_share == "123,456,789.01"
    assert sc.redemption_share == "98,765,432.10"
    assert sc.end_share == "437,036,035.81"
