"""Tests for Channel U issue presentation helpers."""

from types import SimpleNamespace

from app.services.ufa.issue_presentation import (
    format_ufa_issue_description,
    format_ufa_issue_title,
    map_ufa_issue_severity,
)


def _row(**kwargs):
    defaults = {
        "rule_code": "TEST-SCOPE-001",
        "rule_name": "测试规则",
        "formula": "A == B",
        "status": "failed",
        "severity": "danger",
        "left_value": "110.00",
        "right_value": "105.00",
        "diff_value": "5.00",
        "message": None,
    }
    defaults.update(kwargs)
    return SimpleNamespace(**defaults)


def test_format_description_leads_with_rule_code_formula_and_values():
    text = format_ufa_issue_description(_row())
    assert text.startswith("TEST-SCOPE-001；公式 A == B；")
    assert "左值 110.00，右值 105.00" in text
    assert "差值 5.00" in text


def test_format_description_uses_message_for_skipped_rows():
    text = format_ufa_issue_description(_row(
        status="skipped",
        left_value=None,
        right_value=None,
        diff_value=None,
        message="缺少跨期底稿，无法比对",
    ))
    assert "缺少跨期底稿" in text
    assert text.startswith("TEST-SCOPE-001；公式")


def test_map_severity_marks_skipped_and_config_errors_as_skip():
    assert map_ufa_issue_severity(_row(status="skipped")) == "skip"
    assert map_ufa_issue_severity(_row(status="formula_parse_failed")) == "skip"


def test_title_includes_rule_code_and_prefixes_system_warning():
    title = format_ufa_issue_title(_row(status="skipped"))
    assert title.startswith("[系统警示]")
    assert "测试规则" in title
    assert "TEST-SCOPE-001" in title


def test_title_prefixes_config_error_for_formula_parse_failed():
    title = format_ufa_issue_title(_row(status="formula_parse_failed", rule_name="跨期勾稽"))
    assert title.startswith("[规则配置错误]")
    assert "跨期勾稽 · TEST-SCOPE-001" in title
