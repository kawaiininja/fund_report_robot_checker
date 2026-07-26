#!/usr/bin/env python3
"""Rerun cross-scope reconciliation for the 2025 semi report after rule tagging."""
import logging
import sys
import os
from pathlib import Path
from decimal import Decimal

sys.path.insert(0, str(Path(__file__).parent.parent))
from app.services.ufa.fund_extractor_bridge import ensure_fund_extractor_path
ensure_fund_extractor_path()

logging.basicConfig(level=logging.WARNING)
os.environ.setdefault('DATABASE_URL', 'postgresql://audit:auditpwd123@localhost:5432/auditdb')

from app.core.database import SessionLocal
from app.models.models import (
    Report, UFAExtractionRun, UFAReconciliationRun, SystemConfig
)
from app.services.ufa.rules_manager import get_ufa_rules_manager
from app.services.ufa.pg_data_loader import PostgresDataLoader
from app.services.ufa.pg_sink import PostgresReconciliationSink
from fund_extractor.reconciliation.engine import ReconciliationEngine

REPORT_ID = "04282767-475c-4341-a47a-8e2a2c172c21"


def main():
    rm = get_ufa_rules_manager()
    rm.load_at_startup()

    db = SessionLocal()
    try:
        report = db.query(Report).filter(Report.id == REPORT_ID).one()
        extract_run = db.query(UFAExtractionRun).filter(
            UFAExtractionRun.report_id == report.id).first()

        old = db.query(UFAReconciliationRun).filter(
            UFAReconciliationRun.report_id == report.id,
            UFAReconciliationRun.scope == "cross",
        ).all()
        for run in old:
            db.delete(run)
        db.flush()

        tolerance_val = Decimal("0.01")
        cfg = db.query(SystemConfig).filter_by(key="ufa_reconciliation_tolerance").first()
        if cfg:
            tolerance_val = Decimal(cfg.value)

        engine = ReconciliationEngine(
            data_loader=PostgresDataLoader(db),
            sink=PostgresReconciliationSink(db, report.id),
            tolerance=tolerance_val,
        )
        cross_rules = rm.get_reconciliation_rules("cross")
        engine.reconcile_run(
            extract_run_id=str(extract_run.id),
            rules=cross_rules,
            scope="cross",
            fund_type=(report.fund.type or "") if report.fund else "",
            is_new_fund=False,
            fund_registry=rm.get_fund_registry(),
            ast_cache=rm.get_ast_cache(),
        )
        engine.close()
        db.commit()

        runs = db.query(UFAReconciliationRun).filter(
            UFAReconciliationRun.extract_run_id == extract_run.id,
            UFAReconciliationRun.scope == "cross",
        ).all()
        for run in runs:
            print(f"cross run: total={run.rules_total} pass={run.rules_passed} "
                  f"failed={run.rules_failed} skipped={run.rules_skipped}")
    finally:
        db.close()


if __name__ == '__main__':
    main()
