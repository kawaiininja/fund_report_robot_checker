"""P3: Retention cleanup for high-volume UFA field value rows."""

from __future__ import annotations

import argparse
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))


def main() -> int:
    parser = argparse.ArgumentParser(description="Clean old UFA extraction/reconciliation rows")
    parser.add_argument("--keep-days", type=int, default=90, help="Keep runs newer than N days")
    parser.add_argument("--dry-run", action="store_true", help="Count only, do not delete")
    args = parser.parse_args()

    from app.core.database import SessionLocal
    from app.models.models import UFAExtractionRun, UFAFieldValue, UFAReconciliationResult, UFAReconciliationRun

    cutoff = datetime.now(timezone.utc) - timedelta(days=args.keep_days)
    db = SessionLocal()
    try:
        old_runs = db.query(UFAExtractionRun).filter(UFAExtractionRun.created_at < cutoff).all()
        run_ids = [run.id for run in old_runs]
        if not run_ids:
            print(f"No UFA runs older than {args.keep_days} days")
            return 0

        field_count = db.query(UFAFieldValue).filter(UFAFieldValue.run_id.in_(run_ids)).count()
        recon_runs = db.query(UFAReconciliationRun).filter(
            UFAReconciliationRun.extract_run_id.in_(run_ids)
        ).all()
        recon_run_ids = [row.id for row in recon_runs]
        result_count = 0
        if recon_run_ids:
            result_count = db.query(UFAReconciliationResult).filter(
                UFAReconciliationResult.run_id.in_(recon_run_ids)
            ).count()

        print(
            f"{'[dry-run] ' if args.dry_run else ''}"
            f"runs={len(run_ids)} fields={field_count} "
            f"recon_runs={len(recon_run_ids)} recon_results={result_count}"
        )
        if args.dry_run:
            return 0

        if recon_run_ids:
            db.query(UFAReconciliationResult).filter(
                UFAReconciliationResult.run_id.in_(recon_run_ids)
            ).delete(synchronize_session=False)
            db.query(UFAReconciliationRun).filter(
                UFAReconciliationRun.id.in_(recon_run_ids)
            ).delete(synchronize_session=False)
        db.query(UFAFieldValue).filter(UFAFieldValue.run_id.in_(run_ids)).delete(synchronize_session=False)
        db.query(UFAExtractionRun).filter(UFAExtractionRun.id.in_(run_ids)).delete(synchronize_session=False)
        db.commit()
        print("Cleanup complete")
        return 0
    finally:
        db.close()


if __name__ == "__main__":
    raise SystemExit(main())
