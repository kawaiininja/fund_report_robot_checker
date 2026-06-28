"""Tests for UFARulesManager and reload API."""

from app.services.ufa.reconciliation.formula_cache import FormulaAstCache
from app.services.ufa.reconciliation.formula_parser import FormulaParser
from app.services.ufa.reconciliation.models import ReconciliationRule
from app.services.ufa.rules_manager import UFARulesManager


def test_manager_loads_builtin_rules_without_rules_dir():
    manager = UFARulesManager()
    snapshot = manager.load_at_startup(None)

    rules = manager.get_reconciliation_rules("current")
    assert len(rules) >= 3
    assert snapshot.ast_cache is not None
    assert snapshot.rules_dir is None


def test_manager_collects_formula_parse_errors():
    manager = UFARulesManager()
    bad_rule = ReconciliationRule(
        formula="A + = B",
        rule_sheet="当期勾稽",
        rule_no="BAD-001",
    )
    cache = FormulaAstCache(FormulaParser())
    cache.precompile([bad_rule.formula])

    errors = manager._collect_parse_errors([bad_rule], cache)
    assert len(errors) == 1
    assert errors[0].rule_no == "BAD-001"
    assert errors[0].rule_sheet == "当期勾稽"


def test_manager_reload_returns_status_dict():
    manager = UFARulesManager()
    manager.load_at_startup(None)
    result = manager.reload()

    assert result["loaded"] is True
    assert result["reconciliation_current"] >= 3
    assert "parse_errors" in result


def test_ufa_rules_status_endpoint(client):
    response = client.get("/api/rules/ufa/status")
    assert response.status_code == 200
    body = response.json()
    assert "reconciliation_current" in body


def test_ufa_rules_reload_endpoint(client):
    response = client.post("/api/rules/ufa-reload")
    assert response.status_code == 200
    body = response.json()
    assert body["loaded"] is True
    assert body["reconciliation_current"] >= 3
