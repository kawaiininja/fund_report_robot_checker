"""规则测试 fixtures。"""

import json
from pathlib import Path

import pytest

from app.services.rule_models import RuleContext, StandardizedReportData

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture
def sample_extracted() -> dict:
    path = FIXTURES / "sample_extracted.json"
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    return {
        "report_info": {
            "fund_name": "测试混合基金",
            "report_type": "年报",
            "fund_code": "040008",
        },
        "financial_indicators": {
            "class_a": {
                "nav_per_share_end": 1.234,
                "nav_end": 100000000.0,
                "profit": 5000000.0,
                "realized_income": 3000000.0,
                "distributable_profit": 2000000.0,
                "retained_earnings": 2500000.0,
            }
        },
        "share_changes": {
            "class_a": {
                "opening_shares": 80000000.0,
                "subscription_shares": 5000000.0,
                "redemption_shares": 2000000.0,
                "closing_shares": 83000000.0,
            }
        },
        "balance_sheet": {
            "total_assets": 100000000.0,
            "total_liabilities": 10000000.0,
            "total_equity": 90000000.0,
        },
        "equity_changes": {"closing_net_assets": 90000000.0},
    }


@pytest.fixture
def rule_context(sample_extracted) -> RuleContext:
    return RuleContext(
        report_id="00000000-0000-0000-0000-000000000099",
        report_type="annual",
        sections=[],
        extracted_data=sample_extracted,
    )
