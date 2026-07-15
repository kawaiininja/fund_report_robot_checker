#!/usr/bin/env python3
"""Backfill Channel U highlight_pos / recon provenance for existing reports.

Fixes historical rows where AuditIssue.highlight_pos was null because
audit_pipeline only persisted recon when node_id was non-empty. Without
recon.ruleCode+scope the workbench cannot dedupe UFA synthetics.
"""

from __future__ import annotations

import argparse
import re
from decimal import Decimal, InvalidOperation

from app.core.database import SessionLocal
from app.models.models import (
    AuditIssue,
    UFAExtractionRun,
    UFAReconciliationResult,
    UFAReconciliationRun,
)
from app.services.ufa.table_index import build_ufa_table_index_lookup, resolve_table_index

_LEFT_RIGHT_RE = re.compile(r"左值\s*([^，,；;]+)[，,]\s*右值\s*([^；;]+)")
_DUP_RE = re.compile(r"duplicate UFA values ignored:\s*\d+", re.I)


def _norm_num(value: str | None) -> str:
    text = (value or "").strip()
    if not text or text in {"—", "-"}:
        return ""
    try:
        normalized = format(Decimal(text), "f")
    except (InvalidOperation, ValueError):
        return text
    if "." in normalized:
        normalized = normalized.rstrip("0").rstrip(".")
    return normalized or "0"


def _issue_value_key(description: str) -> tuple[str, str] | None:
    match = _LEFT_RIGHT_RE.search(description or "")
    if not match:
        return None
    return _norm_num(match.group(1)), _norm_num(match.group(2))


def _recon_payload(row: UFAReconciliationResult, scope: str) -> dict:
    return {
        "formula": row.formula or "",
        "leftValue": row.left_value,
        "rightValue": row.right_value,
        "status": row.status,
        "ruleCode": row.rule_code,
        "ruleName": row.rule_name or "",
        "scope": scope,
    }


def backfill_report(db, report_id: str) -> dict[str, int]:
    extract_run = (
        db.query(UFAExtractionRun)
        .filter(UFAExtractionRun.report_id == report_id)
        .order_by(UFAExtractionRun.created_at.desc())
        .first()
    )
    if extract_run is None:
        raise RuntimeError(f"未找到 UFA 提取记录: {report_id}")

    lookup = build_ufa_table_index_lookup(db, extract_run.id)
    recon_runs = (
        db.query(UFAReconciliationRun)
        .filter(UFAReconciliationRun.extract_run_id == extract_run.id)
        .all()
    )
    recon_run_ids = [row.id for row in recon_runs]
    scope_by_run = {row.id: row.scope or "current" for row in recon_runs}

    results = (
        db.query(UFAReconciliationResult)
        .filter(UFAReconciliationResult.run_id.in_(recon_run_ids))
        .all()
    )

    updated_results = 0
    by_values: dict[tuple[str, str, str], UFAReconciliationResult] = {}
    by_message: dict[str, UFAReconciliationResult] = {}
    scope_for_row: dict[str, str] = {}
    for row in results:
        if row.source_table_index is None:
            index = resolve_table_index(row.formula or "", [], lookup)
            if index is not None:
                row.source_table_index = index
                updated_results += 1

        scope = scope_by_run.get(row.run_id, "current")
        scope_for_row[str(row.id)] = scope

        left = _norm_num(row.left_value)
        right = _norm_num(row.right_value)
        if left or right:
            by_values[(scope, left, right)] = row

        if row.message:
            dup = _DUP_RE.search(row.message)
            if dup:
                by_message[dup.group(0).lower()] = row

    updated_issues = 0
    issues = (
        db.query(AuditIssue)
        .filter(AuditIssue.report_id == report_id)
        .all()
    )
    for issue in issues:
        existing = issue.highlight_pos if isinstance(issue.highlight_pos, dict) else None
        if existing and existing.get("recon", {}).get("ruleCode"):
            continue

        matched: UFAReconciliationResult | None = None
        desc = issue.description or ""
        title = issue.title or ""
        blob = f"{title} {desc}"

        value_key = _issue_value_key(desc)
        if value_key is not None:
            left, right = value_key
            preferred_scope = "cross" if "跨期" in blob else "current" if "当期" in blob else None
            if preferred_scope and (preferred_scope, left, right) in by_values:
                matched = by_values[(preferred_scope, left, right)]
            else:
                for scope in ("cross", "current"):
                    if (scope, left, right) in by_values:
                        matched = by_values[(scope, left, right)]
                        break

        if matched is None:
            dup = _DUP_RE.search(blob)
            if dup:
                matched = by_message.get(dup.group(0).lower())

        if matched is None:
            continue

        pos = dict(existing or {})
        if matched.source_table_index is not None:
            pos["type"] = "table"
            pos["nodeId"] = f"table_{matched.source_table_index}"
        else:
            pos.setdefault("type", "recon")
            pos.setdefault("nodeId", "")
        pos["recon"] = _recon_payload(
            matched,
            scope_for_row.get(str(matched.id), "current"),
        )
        issue.highlight_pos = pos
        updated_issues += 1

    db.commit()
    return {
        "lookup_size": len(lookup),
        "updated_results": updated_results,
        "updated_issues": updated_issues,
        "issues_total": len(issues),
        "actionable_results": len(by_values) + len(by_message),
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("report_id")
    args = parser.parse_args()

    db = SessionLocal()
    try:
        summary = backfill_report(db, args.report_id)
        print(summary)
        return 0
    finally:
        db.close()


if __name__ == "__main__":
    raise SystemExit(main())
