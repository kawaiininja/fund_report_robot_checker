"""Format Channel U reconciliation rows into auditor-friendly issue text."""

from __future__ import annotations

from typing import Protocol


class UfaIssueRow(Protocol):
    rule_code: str
    rule_name: str
    formula: str
    status: str
    severity: str
    left_value: str | None
    right_value: str | None
    diff_value: str | None
    message: str | None


RECON_SCOPE_SHEETS = {
    "current": "当期勾稽",
    "cross": "跨期勾稽",
    "accounting": "账务数据勾稽",
    "audit": "审计报告勾稽",
}


def resolve_reconciliation_scope(scope: str) -> str:
    return RECON_SCOPE_SHEETS.get(scope, scope)


def format_ufa_issue_title(row: UfaIssueRow) -> str:
    label = row.rule_name or row.rule_code
    code = ""
    if row.rule_code and row.rule_code not in {label, row.rule_name}:
        code = f" · {row.rule_code}"
    base = f"数据稽核：{label}{code}"
    if row.status == "field_missing":
        return f"[提取缺失] {base}"
    if row.status == "formula_parse_failed":
        return f"[规则配置错误] {base}"
    if row.status in {"skipped", "evaluation_failed"}:
        return f"[系统警示] {base}"
    return base


def format_ufa_issue_description(row: UfaIssueRow) -> str:
    """Structured description: ruleCode → formula → values → diff → message."""
    parts: list[str] = []
    if row.rule_code:
        parts.append(row.rule_code)
    elif row.rule_name:
        parts.append(row.rule_name)

    if row.formula:
        parts.append(f"公式 {row.formula}")

    if row.left_value is not None and row.right_value is not None:
        parts.append(f"左值 {row.left_value}，右值 {row.right_value}")

    if row.diff_value:
        parts.append(f"差值 {row.diff_value}")

    if row.message:
        msg = row.message.strip()
        if msg and msg not in parts and not any(msg in p for p in parts):
            parts.append(msg)

    return "；".join(parts) if parts else (row.message or row.formula or row.rule_code or "")


def format_ufa_issue_diff(row: UfaIssueRow) -> str:
    if row.diff_value:
        return f"差值: {row.diff_value}"
    if row.status == "skipped":
        return "状态: 已跳过"
    if row.status == "field_missing":
        return "状态: 字段缺失"
    if row.status == "formula_parse_failed":
        return "状态: 公式解析失败（需规则管理员修复）"
    return ""


def map_ufa_issue_severity(row: UfaIssueRow) -> str:
    if row.status in {"skipped", "formula_parse_failed"}:
        return "skip"
    if row.status in {"failed", "evaluation_failed"}:
        return row.severity or "warning"
    if row.status == "field_missing":
        return "info"
    return row.severity or "warning"
