from fund_extraction.normalize import (
    extract_amount,
    extract_date_cn,
    is_header_cell,
    is_pure_holder_count,
    values_equal,
)


def test_extract_amount():
    assert extract_amount("4,942,890,965.74") == "4,942,890,965.74"


def test_extract_date_cn():
    assert extract_date_cn("截至 2024 年 12 月 31 日") == "2024-12-31"


def test_holder_count():
    assert is_pure_holder_count("32,863")


def test_header_cell_total_not_header():
    assert is_header_cell("合计") is False


def test_values_equal_numeric():
    assert values_equal("1,234.56", "1234.56", numeric=True)
