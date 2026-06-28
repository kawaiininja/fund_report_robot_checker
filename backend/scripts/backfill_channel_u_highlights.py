#!/usr/bin/env python3
"""Backfill Channel U table highlight positions for an existing report."""

from __future__ import annotations

import argparse

from app.core.database import SessionLocal
from app.models.models import AuditIssue, UFAExtractionRun, UFAReconciliationResult, UFAReconciliationRun
from app.services.ufa.table_index import build_ufa_table_index_lookup, resolve_table_index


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
    recon_run_ids = [
        row.id
        for row in db.query(UFAReconciliationRun)
        .filter(UFAReconciliationRun.extract_run_id == extract_run.id)
        .all()
    ]
    results = (
        db.query(UFAReconciliationResult)
        .filter(UFAReconciliationResult.run_id.in_(recon_run_ids))
        .all()
    )

    updated_results = 0
    result_by_signature: dict[tuple[str, str, str], UFAReconciliationResult] = {}
    for row in results:
        if row.source_table_index is None:
            index = resolve_table_index(row.formula or "", [], lookup)
            if index is not None:
                row.source_table_index = index
                updated_results += 1
        left = row.left_value or ""
        right = row.right_value or ""
        diff = row.diff_value or ""
        result_by_signature[(left, right, diff)] = row

    updated_issues = 0
    issues = (
        db.query(AuditIssue)
        .filter(AuditIssue.report_id == report_id, AuditIssue.section == "Channel U")
        .all()
    )
    for issue in issues:
        if issue.highlight_pos:
            continue
        desc = issue.description or ""
        matched = None
        for row in results:
            if row.source_table_index is None:
                continue
            left = row.left_value or ""
            right = row.right_value or ""
            if left and left in desc and (not right or right in desc or "右值 0" in desc):
                matched = row
                break
        if matched and matched.source_table_index is not None:
            issue.highlight_pos = {
                "type": "table",
                "nodeId": f"table_{matched.source_table_index}",
            }
            updated_issues += 1

    db.commit()
    return {
        "lookup_size": len(lookup),
        "updated_results": updated_results,
        "updated_issues": updated_issues,
        "issues_total": len(issues),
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
