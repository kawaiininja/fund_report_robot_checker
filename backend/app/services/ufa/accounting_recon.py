"""账务数据勾稽编排：scope="accounting"，引擎按当期 store 评估（含账务字段）。"""

from __future__ import annotations

import logging
from decimal import Decimal, InvalidOperation

from sqlalchemy.orm import Session

from app.models.models import (
    Report, SystemConfig, UFAExtractionRun, UFAFieldValue, UFAReconciliationRun,
)
from app.services.ufa.account_service import ACCOUNT_CATEGORY
from app.services.ufa.fund_extractor_bridge import ensure_fund_extractor_path

ensure_fund_extractor_path()

from app.services.ufa.pg_data_loader import PostgresDataLoader  # noqa: E402
from app.services.ufa.pg_sink import PostgresReconciliationSink  # noqa: E402
from app.services.ufa.rules_manager import get_ufa_rules_manager  # noqa: E402
from fund_extractor.reconciliation.engine import ReconciliationEngine  # noqa: E402

logger = logging.getLogger(__name__)


def _is_new_fund(fund, report) -> bool:
    if fund is None or fund.established_date is None or report.period_end is None:
        return False
    return (report.period_end - fund.established_date).days < 365


def run_accounting_reconciliation(db: Session, report: Report, extract_run: UFAExtractionRun) -> dict | None:
    """对该 extract_run 执行账务数据勾稽（replace 语义：先删旧 accounting 运行）。"""
    has_fields = db.query(UFAFieldValue).filter_by(
        run_id=extract_run.id, category=ACCOUNT_CATEGORY,
    ).count() > 0
    if not has_fields:
        return None

    rules_manager = get_ufa_rules_manager()
    rules = rules_manager.get_reconciliation_rules("accounting")
    if not rules:
        logger.info("[accounting-recon] 无账务数据勾稽规则，跳过")
        return None

    old_runs = db.query(UFAReconciliationRun).filter_by(
        extract_run_id=extract_run.id, scope="accounting",
    ).all()
    for old in old_runs:
        db.delete(old)
    db.flush()

    fund = report.fund
    fund_type = (fund.type or "") if fund else ""
    tolerance_val = Decimal("0.01")
    tolerance_config = db.query(SystemConfig).filter_by(key="ufa_reconciliation_tolerance").first()
    if tolerance_config:
        try:
            tolerance_val = Decimal(tolerance_config.value)
        except InvalidOperation:
            logger.warning("Invalid tolerance %s, fallback 0.01", tolerance_config.value)

    engine = ReconciliationEngine(
        data_loader=PostgresDataLoader(db),
        sink=PostgresReconciliationSink(db, report.id),
        tolerance=tolerance_val,
    )
    try:
        summary = engine.reconcile_run(
            extract_run_id=str(extract_run.id),
            rules=rules,
            scope="accounting",
            fund_type=fund_type,
            is_new_fund=_is_new_fund(fund, report),
            fund_registry=rules_manager.get_fund_registry(),
            ast_cache=rules_manager.get_ast_cache(),
        )
    finally:
        engine.close()

    db.commit()
    return {
        "recon_run_id": str(summary.recon_run_id),
        "rules_total": summary.rules_total,
        "rules_passed": summary.rules_passed,
        "rules_failed": summary.rules_failed,
        "rules_skipped": summary.rules_skipped,
    }
