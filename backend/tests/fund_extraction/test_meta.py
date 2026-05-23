from fund_extraction.meta import (
    infer_fund_code,
    infer_report_type,
    should_skip_quarterly_for_expense_holder,
)


def test_infer_fund_code_from_filename():
    assert infer_fund_code("040001_annual_report.docx") == "040001"


def test_infer_report_type_annual():
    assert infer_report_type("040001_annual_report.docx") == "年度报告"


def test_skip_quarterly():
    assert should_skip_quarterly_for_expense_holder("第1季度报告") is True
    assert should_skip_quarterly_for_expense_holder("年度报告") is False
