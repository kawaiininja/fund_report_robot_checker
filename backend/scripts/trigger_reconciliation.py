#!/usr/bin/env python3
"""
Trigger reconciliation for reports that have extraction runs.
"""
import logging
import sys
import os
from pathlib import Path
from decimal import Decimal

# Add python paths
sys.path.insert(0, str(Path(__file__).parent.parent))
from app.services.ufa.fund_extractor_bridge import ensure_fund_extractor_path
ensure_fund_extractor_path()

logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(message)s')
log = logging.getLogger(__name__)

os.environ.setdefault('DATABASE_URL', 'postgresql://audit:auditpwd123@localhost:5432/auditdb')

from app.core.database import SessionLocal
from app.models.models import (
    Report, Fund, UFAExtractionRun, UFAReconciliationRun, UFAReconciliationResult, SystemConfig
)
from app.services.ufa.rules_manager import get_ufa_rules_manager
from app.services.ufa.pg_data_loader import PostgresDataLoader
from app.services.ufa.pg_sink import PostgresReconciliationSink
from fund_extractor.reconciliation.engine import ReconciliationEngine
from sqlalchemy import or_

def _is_new_fund(fund, report) -> bool:
    # simple implementation matching channel_u_service.py
    if not fund or not fund.established_date:
        return False
    # Check if report period end is close to established date
    try:
        from datetime import datetime
        est = fund.established_date
        if isinstance(est, str):
            est = datetime.strptime(est, "%Y-%m-%d").date()
        # if report is within 6 months of establishment
        # let's check report period_end
        pend = report.period_end
        if isinstance(pend, str):
            pend = datetime.strptime(pend, "%Y-%m-%d").date()
        diff = (pend - est).days
        return diff >= 0 and diff < 180
    except Exception:
        return False

def run_recon_for_report(db, report: Report, extract_run: UFAExtractionRun):
    rules_manager = get_ufa_rules_manager()
    rules = rules_manager.get_reconciliation_rules("current")
    cross_rules = rules_manager.get_reconciliation_rules("cross")
    
    fund = report.fund
    fund_type = (fund.type or "") if fund else ""
    is_new_fund = _is_new_fund(fund, report)
    
    data_loader = PostgresDataLoader(db)
    sink = PostgresReconciliationSink(db, report.id)
    
    tolerance_val = Decimal("0.01")
    tolerance_config = db.query(SystemConfig).filter_by(key="ufa_reconciliation_tolerance").first()
    if tolerance_config:
        try:
            tolerance_val = Decimal(tolerance_config.value)
        except Exception:
            pass
            
    engine = ReconciliationEngine(data_loader=data_loader, sink=sink, tolerance=tolerance_val)
    
    # 1. Current scope
    log.info(f"Running current scope recon for report {report.id} ({report.report_type})")
    summary = engine.reconcile_run(
        extract_run_id=str(extract_run.id),
        rules=rules,
        scope="current",
        fund_type=fund_type,
        is_new_fund=is_new_fund,
        fund_registry=rules_manager.get_fund_registry(),
        ast_cache=rules_manager.get_ast_cache(),
    )
    
    # 2. Cross scope
    if cross_rules:
        log.info(f"Running cross scope recon for report {report.id} ({report.report_type})")
        engine.reconcile_run(
            extract_run_id=str(extract_run.id),
            rules=cross_rules,
            scope="cross",
            fund_type=fund_type,
            is_new_fund=is_new_fund,
            fund_registry=rules_manager.get_fund_registry(),
            ast_cache=rules_manager.get_ast_cache(),
        )
    engine.close()
    
    # Verify results
    recon_runs = db.query(UFAReconciliationRun).filter(
        UFAReconciliationRun.extract_run_id == extract_run.id
    ).all()
    for run in recon_runs:
        log.info(f"  Recon Run: {run.id} | scope={run.scope} | total={run.rules_total} | passed={run.rules_passed} | failed={run.rules_failed}")

def main():
    from app.core.config import settings
    # Initialize rules manager
    rm = get_ufa_rules_manager()
    log.info("Loading UFA rules...")
    rm.load_at_startup(settings.UFA_RULES_DIR)
    
    db = SessionLocal()
    try:
        quarterly_reports = db.query(Report).filter(
            Report.status == '待复核',
            or_(Report.report_type.in_(['q1', 'q2', 'q3', 'q4']))
        ).all()
        
        log.info(f"Found {len(quarterly_reports)} quarterly reports in pending review status.")
        
        for r in quarterly_reports:
            fund = db.query(Fund).filter(Fund.id == r.fund_id).first()
            fname = fund.name if fund else '?'
            extract_run = db.query(UFAExtractionRun).filter(UFAExtractionRun.report_id == r.id).first()
            if not extract_run:
                log.info(f"Report {r.id} ({fname}) has no extraction run, skipping.")
                continue
                
            # Clean up old recon runs if any
            old_runs = db.query(UFAReconciliationRun).filter(UFAReconciliationRun.report_id == r.id).all()
            for run in old_runs:
                db.delete(run)
            db.flush()
            
            log.info(f"Processing reconciliation for {fname} ({r.report_type}) - Period: {r.period_end}")
            run_recon_for_report(db, r, extract_run)
            db.commit()
            
    finally:
        db.close()

if __name__ == '__main__':
    main()
