#!/usr/bin/env python3
"""Run Channel U on a real DOCX sample and print extraction/reconciliation stats.

Usage:
    cd backend
    python scripts/run_channel_u_diagnostic.py
    python scripts/run_channel_u_diagnostic.py --fund-code 001071 --report-type 年报 --period 2025
    python scripts/run_channel_u_diagnostic.py --path /path/to/report.docx --fund-code 001071
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
from collections import Counter
from datetime import date
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

    logging.basicConfig(level=logging.WARNING)
    for name in ("sqlalchemy.engine", "app.services.ufa"):
        logging.getLogger(name).setLevel(logging.WARNING)


def _period_end(period: str, report_type: str) -> date:
    import re

    if re.fullmatch(r"\d{4}Q[1-4]", period or ""):
        year = int(period[:4])
        quarter = int(period[-1])
        month = quarter * 3
        day = 30 if month in {6, 9} else 31
        return date(year, month, day)
    year = int((period or "2025")[:4])
    if report_type == "中报":
        return date(year, 6, 30)
    return date(year, 12, 31)


def main() -> int:
    parser = argparse.ArgumentParser(description="Channel U diagnostic on real DOCX")
    parser.add_argument("--fund-code", default="001071")
    parser.add_argument("--report-type", default="年报", choices=["年报", "中报", "季报"])
    parser.add_argument("--period", default="2025")
    parser.add_argument("--path", type=Path, default=None, help="Explicit DOCX path")
    args = parser.parse_args()

    from app.core.config import settings
    from app.core.database import SessionLocal
    from app.models.models import Fund, UFAExtractionRun, UFAFieldValue, UFAReconciliationResult, UFAReconciliationRun
    from app.services.channel_u_service import run_channel_u
    from app.services.ufa.fund_extractor_bridge import fund_extractor_status
    from app.services.ufa.rules_manager import get_ufa_rules_manager
    from tests.conftest import seed_fund, seed_report
    from tests.ufa_e2e_helpers import discover_sample_report, load_ufa_rules_for_e2e, report_center_dir

    load_ufa_rules_for_e2e()
    rules_dir = settings.resolved_ufa_rules_dir()
    fx = fund_extractor_status()

    sample_path = args.path
    if sample_path is None:
        sample = discover_sample_report(report_type=args.report_type, period=args.period)
        if sample is None or sample["fund_code"] != args.fund_code:
            sample = discover_sample_report(report_type=args.report_type, period=None)
        if sample is None:
            print(f"ERROR: 未在 {report_center_dir()} 找到 {args.report_type} 样例")
            return 1
        sample_path = sample["path"]
        args.fund_code = sample["fund_code"]
        args.period = sample["period"]

    if not sample_path.exists():
        print(f"ERROR: 文件不存在 {sample_path}")
        return 1

    db = SessionLocal()
    try:
        fund = db.query(Fund).filter(Fund.code == args.fund_code).first()
        if fund is None:
            fund = seed_fund(db, code=args.fund_code, name=f"基金_{args.fund_code}")
        report = seed_report(db, fund=fund, report_type=args.report_type)
        report.period_end = _period_end(args.period, args.report_type)
        db.commit()
        db.refresh(report)

        result = run_channel_u(db=db, report=report, file_path=sample_path)
        db.commit()
        if result is None:
            print("ERROR: Channel U 返回 None（可能非 DOCX）")
            return 1

        extract_run = db.query(UFAExtractionRun).filter_by(id=result.extract_run_id).one()
        fields = db.query(UFAFieldValue).filter_by(run_id=extract_run.id).all()
        recon_runs = db.query(UFAReconciliationRun).filter_by(extract_run_id=extract_run.id).all()
        recon_ids = [r.id for r in recon_runs]
        recon_results = db.query(UFAReconciliationResult).filter(
            UFAReconciliationResult.run_id.in_(recon_ids)
        ).all()

        status_counts = Counter(r.status for r in recon_results)
        scope_missing = [i for i in result.issues if i.rule_code == "UFA-SCOPE-MISSING"]
        with_table = sum(1 for i in result.issues if i.node_id.startswith("table_"))

        report_json = {
            "sample": str(sample_path),
            "report_id": str(report.id),
            "rules_dir": str(rules_dir),
            "extract_pipeline": fx,
            "extraction": {
                "engine": extract_run.summary.get("extraction_engine", extract_run.summary.get("engine")),
                "fields_persisted": len(fields),
                "tables_found": extract_run.summary.get("tables_found"),
                "tables_named": extract_run.summary.get("tables_named"),
                "tables_scope_skipped": extract_run.summary.get("tables_scope_skipped"),
            },
            "reconciliation": {
                "runs": [
                    {
                        "scope": rr.scope,
                        "status": rr.status,
                        "total": rr.rules_total,
                        "passed": rr.rules_passed,
                        "failed": rr.rules_failed,
                        "skipped": rr.rules_skipped,
                    }
                    for rr in recon_runs
                ],
                "status_counts": dict(status_counts),
            },
            "issues": {
                "total": len(result.issues),
                "scope_missing_tables": len(scope_missing),
                "with_table_highlight": with_table,
            },
        }

        print(json.dumps(report_json, ensure_ascii=False, indent=2))

        print("\n--- 采集清单缺失表 ---")
        for issue in scope_missing[:10]:
            print(f"  {issue.title}")

        failed = [r for r in recon_results if r.status == "failed"][:5]
        if failed:
            print("\n--- 失败公式样例 ---")
            for r in failed:
                print(f"  {r.rule_code}: L={r.left_value} R={r.right_value} diff={r.diff_value}")

        return 0
    finally:
        db.close()


if __name__ == "__main__":
    raise SystemExit(main())
