"""Tests for fund registry collection scope missing-table issues."""

from app.services.channel_u_service import _missing_collection_table_issues
from app.services.ufa.address import ExtractedField
from app.services.ufa.config.fund_registry import FundRegistry
from app.services.ufa.config.models import FundInfo, ReportType


class _StubRegistry:
    def __init__(self):
        self.funds = {"021937": FundInfo(fund_code="021937", fund_name="测试基金")}
        self.fund_tables = {
            "021937": {
                ReportType.ANNUAL: ["2.1 基金基本情况", "7.1 资产负债表"],
            }
        }

    def has_fund(self, fund_code: str) -> bool:
        return fund_code in self.funds

    def get_tables(self, fund_code: str, report_type: ReportType) -> list[str]:
        return self.fund_tables.get(fund_code, {}).get(report_type, [])


def test_missing_collection_table_issues_detects_gap():
    registry = _StubRegistry()
    fields = [
        ExtractedField(
            table_name="2.1 基金基本情况",
            share=None,
            sub_table=None,
            item="基金名称",
            period="本年度",
            column_name="",
            raw_value="测试",
            numeric_value=None,
            ufa="test",
        )
    ]
    issues = _missing_collection_table_issues("021937", "年报", fields, registry)
    assert len(issues) == 1
    assert "7.1 资产负债表" in issues[0].title
    assert issues[0].rule_code == "UFA-SCOPE-MISSING"


def test_missing_collection_table_issues_skips_unknown_fund():
    registry = _StubRegistry()
    issues = _missing_collection_table_issues("999999", "年报", [], registry)
    assert issues == []
