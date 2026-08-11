"""PostgreSQL persistence for UFA reconciliation runs.

Implements the fund_extractor ReconciliationSink Protocol, writing results
into UFAReconciliationRun and UFAReconciliationResult tables.
"""

from __future__ import annotations

import uuid
from decimal import Decimal

from sqlalchemy.orm import Session

from app.models.models import UFAReconciliationResult, UFAReconciliationRun
from app.services.ufa.table_index import build_ufa_table_index_lookup, resolve_table_index
from fund_extractor.reconciliation.models import ReconciliationResult
from fund_extractor.reconciliation.rule_code import build_rule_code


class PostgresReconciliationSink:
    """Persist reconciliation results into ufa_reconciliation_* tables.

    Implements the fund_extractor ReconciliationSink Protocol.
    """

    def __init__(self, db: Session, report_id: uuid.UUID):
        self.db = db
        self.report_id = report_id
        self._run: UFAReconciliationRun | None = None

    def ensure_schema(self) -> None:
        return

    def begin_reconciliation_run(self, extract_run_id: str, scope: str = "current") -> str:
        self._run = UFAReconciliationRun(
            id=uuid.uuid4(),
            extract_run_id=uuid.UUID(str(extract_run_id)),
            report_id=self.report_id,
            scope=scope,
            status="running",
        )
        self.db.add(self._run)
        self.db.flush()
        return str(self._run.id)

    def write_reconciliation_results(
        self,
        recon_run_id: str,
        results: list[ReconciliationResult],
        rule_meta: list[dict] | None = None,
    ) -> None:
        rule_meta = rule_meta or [{} for _ in results]
        recon_run = self.db.query(UFAReconciliationRun).filter(
            UFAReconciliationRun.id == recon_run_id
        ).first()
        lookup = (
            build_ufa_table_index_lookup(self.db, recon_run.extract_run_id)
            if recon_run is not None
            else {}
        )
        for result, meta in zip(results, rule_meta):
            rule_no = str(meta.get("rule_no") or "").strip()
            rule_sheet = str(meta.get("rule_sheet") or "").strip()
            # 跨期勾稽规则加 K 前缀（UFA-K{no}），与同号的当期勾稽规则区分
            rule_code = build_rule_code(rule_sheet, rule_no)
            extra_data: dict = {}
            if result.missing_fields:
                extra_data["missing_fields"] = result.missing_fields
            if result.placeholder_fields:
                extra_data["placeholder_fields"] = result.placeholder_fields
            if getattr(result, "attribution_reason", None):
                extra_data["attribution_reason"] = result.attribution_reason
            self.db.add(UFAReconciliationResult(
                run_id=uuid.UUID(str(recon_run_id)),
                rule_code=rule_code,
                rule_name=rule_sheet or rule_code,
                formula=result.formula,
                status=result.status,
                severity=_severity_for_status(result.status),
                left_value=_decimal_text(result.left_value),
                right_value=_decimal_text(result.right_value),
                diff_value=_decimal_text(result.diff_value),
                message=result.message or _missing_fields_message(result),
                source_table_index=resolve_table_index(
                    result.formula,
                    result.missing_fields,
                    lookup,
                ),
                extra=extra_data or None,
            ))
        self.db.flush()

    def finish_reconciliation_run(
        self,
        recon_run_id: str,
        status: str,
        summary: dict,
    ) -> None:
        run = self.db.query(UFAReconciliationRun).filter(
            UFAReconciliationRun.id == recon_run_id
        ).first()
        if run is None:
            return
        run.status = status
        run.rules_total = summary.get("rules_total", 0)
        run.rules_passed = summary.get("rules_passed", 0)
        run.rules_failed = summary.get("rules_failed", 0)
        run.rules_skipped = summary.get("rules_skipped", 0)
        self.db.flush()

    def close(self) -> None:
        return


def _decimal_text(value: Decimal | str | None) -> str | None:
    if value is None:
        return None
    return str(value)


def _severity_for_status(status: str) -> str:
    if status in {"failed", "evaluation_failed", "precision_exceeded"}:
        return "danger"
    if status in {"field_missing", "formula_parse_failed", "skipped"}:
        return "warning"
    return "info"


def _missing_fields_message(result: ReconciliationResult) -> str:
    if result.missing_fields:
        return "缺失字段: " + ", ".join(result.missing_fields)
    return result.message or ""
