"""Channel U — UFA 数据提取与 AST 勾稽校验闭环。"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Iterable

from sqlalchemy.orm import Session

from fund_extraction.models import DocumentExtractionResult
from fund_extraction.rule_extractor import FundDataRuleExtractor

from ..models.models import (
    Report,
    UFAExtractionRun,
    UFAFieldValue,
    UFAReconciliationResult,
    UFAReconciliationRun,
    SystemConfig,
)
from .rule_models import IssueCandidate
from app.services.ufa.extract_pipeline_service import run_extract_pipeline
from app.services.ufa.extraction_fields import (
    build_extracted_fields,
    field_rows_for_persistence,
)
from app.services.ufa.issue_presentation import (
    format_ufa_issue_description,
    format_ufa_issue_diff,
    format_ufa_issue_title,
    map_ufa_issue_severity,
)
from app.services.ufa.reconciliation.engine import ReconciliationEngine
from app.services.ufa.reconciliation.models import ReconciliationRule
from app.services.ufa.reconciliation.postgres_data_loader import PostgresDataLoader
from app.services.ufa.reconciliation.postgres_sink import PostgresReconciliationSink
from app.services.ufa.rules_manager import get_ufa_rules_manager

logger = logging.getLogger(__name__)


@dataclass
class ChannelUResult:
    extract_run_id: uuid.UUID
    recon_run_id: uuid.UUID
    issues: list[IssueCandidate]
    summary: dict[str, int | str]


def run_channel_u(
    *,
    db: Session,
    report: Report,
    file_path: str | Path,
    disabled_rule_codes: Iterable[str] | None = None,
    reconciliation_rules: Iterable[ReconciliationRule] | None = None,
) -> ChannelUResult | None:
    """执行 Channel U 闭环，返回需要并入审核管道的问题候选。"""
    path = Path(file_path)
    if path.suffix.lower() != ".docx":
        logger.info("[Channel U] 非 DOCX 文件，跳过 UFA 提取: %s", path)
        return None

    extracted_fields, extraction, pipeline_summary = _extract_ufa_fields(db, report, path)
    extract_run = _persist_extraction_run(db, report, extraction, pipeline_summary)
    field_count = _persist_field_values(db, report, extract_run, extracted_fields, extraction)

    rules_manager = get_ufa_rules_manager()
    rules = (
        list(reconciliation_rules)
        if reconciliation_rules is not None
        else rules_manager.get_reconciliation_rules("current")
    )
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
        except InvalidOperation:
            logging.warning(f"Invalid tolerance value {tolerance_config.value}, fallback to 0.01")

    engine = ReconciliationEngine(data_loader=data_loader, sink=sink, tolerance=tolerance_val)
    summary = engine.reconcile_run(
        extract_run_id=str(extract_run.id),
        rules=rules,
        scope="current",
        fund_type=fund_type,
        is_new_fund=is_new_fund,
        disabled_rule_codes=disabled_rule_codes,
        fund_registry=rules_manager.get_fund_registry(),
        ast_cache=rules_manager.get_ast_cache(),
    )
    if cross_rules:
        engine.reconcile_run(
            extract_run_id=str(extract_run.id),
            rules=cross_rules,
            scope="cross",
            fund_type=fund_type,
            is_new_fund=is_new_fund,
            disabled_rule_codes=disabled_rule_codes,
            fund_registry=rules_manager.get_fund_registry(),
            ast_cache=rules_manager.get_ast_cache(),
        )
    engine.close()

    recon_run = db.query(UFAReconciliationRun).filter(
        UFAReconciliationRun.id == summary.recon_run_id
    ).first()
    if recon_run is None:
        raise RuntimeError(f"reconciliation run missing: {summary.recon_run_id}")

    _append_extraction_issue_rows(db, recon_run, extraction, field_count)
    recon_run_ids = [
        row.id for row in db.query(UFAReconciliationRun).filter(
            UFAReconciliationRun.extract_run_id == extract_run.id
        ).all()
    ]
    issues = _reconciliation_results_to_issues(
        db.query(UFAReconciliationResult)
        .filter(UFAReconciliationResult.run_id.in_(recon_run_ids))
        .all()
    )

    extract_run.summary = {
        **(extract_run.summary or {}),
        "fields_persisted": field_count,
        "issues": len(issues),
        "reconciliation_engine": "ast",
        "extraction_engine": pipeline_summary.get("engine", "legacy"),
    }
    db.flush()

    logger.info(
        "[Channel U] AST 完成 report_id=%s fields=%s issues=%s",
        report.id,
        field_count,
        len(issues),
    )
    return ChannelUResult(
        extract_run_id=extract_run.id,
        recon_run_id=recon_run.id,
        issues=issues,
        summary={
            "fields_persisted": field_count,
            "rules_total": recon_run.rules_total,
            "rules_failed": recon_run.rules_failed,
            "rules_skipped": recon_run.rules_skipped,
            "status": recon_run.status,
        },
    )


def _extract_ufa_fields(
    db: Session,
    report: Report,
    path: Path,
) -> tuple[list, DocumentExtractionResult, dict[str, Any]]:
    rules_manager = get_ufa_rules_manager()
    snapshot = rules_manager.snapshot
    fund_code = (report.fund.code if report.fund else "").strip()
    report_type = _to_ufa_report_type(report.report_type or "")
    period = _period_for_report(report)

    if snapshot and snapshot.rules_dir and fund_code:
        pipeline_result = run_extract_pipeline(
            file_path=path,
            fund_code=fund_code,
            report_type=report_type,
            period=period,
            rules_dir=snapshot.rules_dir,
        )
        if pipeline_result.fields:
            extraction = _build_pipeline_extraction_result(path, pipeline_result)
            summary = {
                **pipeline_result.summary,
                "engine": "extract_pipeline",
                "errors": pipeline_result.errors,
            }
            return pipeline_result.fields, extraction, summary

    extraction = FundDataRuleExtractor().extract_file(path)
    return build_extracted_fields(extraction), extraction, {"engine": "legacy_rule_extractor"}


def _build_pipeline_extraction_result(
    path: Path,
    pipeline_result,
) -> DocumentExtractionResult:
    return DocumentExtractionResult(
        file_path=str(path),
        source="extract_pipeline",
        errors=list(pipeline_result.errors),
    )


def _persist_extraction_run(
    db: Session,
    report: Report,
    extraction: DocumentExtractionResult,
    pipeline_summary: dict[str, Any] | None = None,
) -> UFAExtractionRun:
    basic = extraction.basic_info
    pipeline_summary = pipeline_summary or {}
    run = UFAExtractionRun(
        report_id=report.id,
        fund_code=(basic.fund_code if basic else "") or (report.fund.code if report.fund else ""),
        report_type=_to_ufa_report_type((basic.report_type if basic else "") or report.report_type),
        period=_period_for_report(report),
        source_file=extraction.file_path,
        status="partial" if extraction.errors else "success",
        summary={
            "source": extraction.source,
            "errors": extraction.errors,
            "financial_indicators": len(extraction.financial_indicators),
            "nav_performance": len(extraction.nav_performance),
            "portfolio": len(extraction.portfolio),
            "share_changes": len(extraction.share_changes),
            "fund_expenses": len(extraction.fund_expenses),
            "holder_info": len(extraction.holder_info),
            **{
                key: pipeline_summary[key]
                for key in (
                    "engine",
                    "tables_found",
                    "tables_named",
                    "fields_extracted",
                    "store_count",
                )
                if key in pipeline_summary
            },
        },
    )
    db.add(run)
    db.flush()
    return run


def _persist_field_values(
    db: Session,
    report: Report,
    run: UFAExtractionRun,
    extracted_fields,
    extraction: DocumentExtractionResult,
) -> int:
    rows = field_rows_for_persistence(extracted_fields)
    if not rows:
        rows = list(_legacy_field_rows(extraction))
    for row in rows:
        db.add(UFAFieldValue(
            run_id=run.id,
            report_id=report.id,
            category=row["category"],
            ufa_address=row["ufa_address"],
            label=row["label"],
            raw_value=row["raw_value"],
            numeric_value=_to_decimal(row["raw_value"]),
            source_table_index=row.get("source_table_index"),
            source_row=row.get("source_row"),
            source_col=row.get("source_col"),
            extra=row.get("extra"),
        ))
    db.flush()
    return len(rows)


def _append_extraction_issue_rows(
    db: Session,
    recon_run: UFAReconciliationRun,
    extraction: DocumentExtractionResult,
    field_count: int = 0,
) -> None:
    if extraction.errors:
        db.add(UFAReconciliationResult(
            run_id=recon_run.id,
            rule_code="UFA-EXTRACT-001",
            rule_name="UFA 提取过程异常",
            formula="",
            status="evaluation_failed",
            severity="warning",
            message="；".join(extraction.errors),
        ))
        recon_run.rules_total = (recon_run.rules_total or 0) + 1
        recon_run.rules_skipped = (recon_run.rules_skipped or 0) + 1
        recon_run.status = "partial"

    has_legacy_data = any((
        extraction.financial_indicators,
        extraction.nav_performance,
        extraction.portfolio,
        extraction.share_changes,
        extraction.fund_expenses,
        extraction.holder_info,
    ))
    if field_count <= 0 and not has_legacy_data:
        db.add(UFAReconciliationResult(
            run_id=recon_run.id,
            rule_code="UFA-EXTRACT-002",
            rule_name="UFA 未提取到有效底稿数据",
            formula="",
            status="skipped",
            severity="warning",
            message="未能从报告中提取到可用于数据稽核的结构化字段",
        ))
        recon_run.rules_total = (recon_run.rules_total or 0) + 1
        recon_run.rules_skipped = (recon_run.rules_skipped or 0) + 1
        recon_run.status = "partial"
    db.flush()


def _reconciliation_results_to_issues(rows: list[UFAReconciliationResult]) -> list[IssueCandidate]:
    issues: list[IssueCandidate] = []
    for row in rows:
        if row.status not in {"failed", "evaluation_failed", "skipped", "field_missing", "formula_parse_failed"}:
            continue
        node_id = f"table_{row.source_table_index}" if row.source_table_index is not None else ""
        issues.append(IssueCandidate(
            rule_code=row.rule_code,
            severity=map_ufa_issue_severity(row),
            section_id="Channel U",
            title=format_ufa_issue_title(row),
            description=format_ufa_issue_description(row),
            diff_value=format_ufa_issue_diff(row),
            node_id=node_id,
        ))
    return issues


def _is_new_fund(fund, report: Report) -> bool:
    if fund is None or fund.established_date is None or report.period_end is None:
        return False
    period_end = report.period_end
    return (period_end - fund.established_date).days < 365


def _legacy_field_rows(extraction: DocumentExtractionResult) -> Iterable[dict[str, Any]]:
    if extraction.basic_info:
        for field, value in extraction.basic_info.to_dict().items():
            yield {
                "category": "basic_info",
                "ufa_address": f"basic_info.{field}",
                "label": field,
                "raw_value": "" if value is None else str(value),
            }


def _to_decimal(value: Any) -> Decimal | None:
    if value is None:
        return None
    text = str(value).strip()
    if not text or text in {"-", "—", "N/A", "None", "null"}:
        return None
    text = (
        text.replace(",", "")
        .replace("，", "")
        .replace("%", "")
        .replace("元", "")
        .replace("份", "")
        .strip()
    )
    try:
        return Decimal(text)
    except (InvalidOperation, ValueError):
        return None


def _period_for_report(report: Report) -> str:
    period_end = report.period_end
    year = str(period_end.year)
    report_type = (report.report_type or "").lower()
    if report_type in {"q1", "1q", "一季报"} or "1季" in report_type:
        return f"{year}Q1"
    if report_type in {"q2", "2q", "二季报"} or "2季" in report_type:
        return f"{year}Q2"
    if report_type in {"q3", "3q", "三季报"} or "3季" in report_type:
        return f"{year}Q3"
    if report_type in {"q4", "4q", "四季报"} or "4季" in report_type or "季报" in report_type:
        quarter = ((period_end.month - 1) // 3) + 1
        return f"{year}Q{quarter}"
    return year


def _to_ufa_report_type(report_type: str) -> str:
    value = (report_type or "").strip().lower()
    mapping = {
        "annual": "年报",
        "yearly": "年报",
        "semi": "中报",
        "semiannual": "中报",
        "q1": "季报",
        "q2": "季报",
        "q3": "季报",
        "q4": "季报",
    }
    if value in mapping:
        return mapping[value]
    return report_type or ""
