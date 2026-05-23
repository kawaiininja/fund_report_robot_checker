"""通用钩稽规则单元测试。"""

import app.services.rules  # noqa: F401 — 注册规则
from app.services.rules.legacy_engine import rule_G044_share_nav_consistency
from app.services.rules.supplemental import (
    rule_G023_equity_change_vs_balance_sheet,
    rule_G051_nav_end_vs_balance_sheet,
)
from app.services.rules_engine import run_rules


def test_G023_pass_when_equity_matches(rule_context):
    issues = rule_G023_equity_change_vs_balance_sheet(rule_context)
    assert issues == []


def test_G023_fail_on_mismatch(rule_context):
    rule_context.standardized_data.equity_changes.closing_net_assets = 1.0
    issues = rule_G023_equity_change_vs_balance_sheet(rule_context)
    assert any(i.rule_code == "G-023" for i in issues)


def test_G051_pass(rule_context):
    rule_context.standardized_data.balance_sheet.total_equity = 102402000.0
    issues = rule_G051_nav_end_vs_balance_sheet(rule_context)
    assert issues == []


def test_run_rules_returns_list(rule_context):
    issues = run_rules(rule_context)
    assert isinstance(issues, list)


def test_G044_import_from_legacy():
    from app.services.rules.legacy_engine import rule_G044_share_nav_consistency
    assert callable(rule_G044_share_nav_consistency)
