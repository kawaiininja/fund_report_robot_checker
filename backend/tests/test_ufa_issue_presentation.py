"""Tests for Channel U issue presentation helpers."""

from types import SimpleNamespace

from app.services.ufa.issue_presentation import (
    format_ufa_issue_description,
    format_ufa_issue_title,
    map_ufa_issue_severity,
)


def _row(**kwargs):
    defaults = {
        "rule_code": "UFA-SHARE-001",
        "rule_name": "份额变动勾稽",
        "formula": "SHARE_BEGIN + SHARE_SUB - SHARE_RED = SHARE_END",
        "status": "failed",
        "severity": "danger",
        "left_value": "110.00",
        "right_value": "105.00",
        "diff_value": "5.00",
        "message": None,
    }
    defaults.update(kwargs)
    return SimpleNamespace(**defaults)


def test_format_description_includes_rule_name_and_values():
    text = format_ufa_issue_description(_row())
    assert "份额变动勾稽" in text
    assert "110.00" in text
    assert "105.00" in text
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


def test_map_severity_marks_skipped_as_skip():
    assert map_ufa_issue_severity(_row(status="skipped")) == "skip"


def test_title_prefixes_system_warning_for_skipped():
    title = format_ufa_issue_title(_row(status="skipped"))
    assert title.startswith("[系统警示]")
    assert "份额变动勾稽" in title
