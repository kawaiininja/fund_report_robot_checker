"""Channel U — UFA 数据提取与最小勾稽校验闭环。

第一阶段只复用现有 ``backend/fund_extraction`` 规则提取器，保存 UFA 底稿，
并执行少量确定性校验。完整 Excel AST 公式引擎后续可在本服务内替换/扩展。
"""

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
)
from .rule_models import IssueCandidate

logger = logging.getLogger(__name__)

_TOLERANCE = Decimal("0.01")


@dataclass
class _ValidationRow:
    rule_code: str
    rule_name: str
    status: str
    severity: str = "warning"
    formula: str = ""
    left_value: str | None = None
    right_value: str | None = None
    diff_value: str | None = None
    message: str | None = None
    source_table_index: int | None = None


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
) -> ChannelUResult | None:
    """执行 Channel U 最小闭环，返回需要并入审核管道的问题候选。"""
    path = Path(file_path)
    if path.suffix.lower() != ".docx":
        logger.info("[Channel U] 非 DOCX 文件，跳过 UFA 提取: %s", path)
        return None

    disabled = set(disabled_rule_codes or [])
    extraction = FundDataRuleExtractor().extract_file(path)
    extract_run = _persist_extraction_run(db, report, extraction)
    field_count = _persist_field_values(db, report, extract_run, extraction)
    validation_rows = [
        row for row in _validate_extraction(extraction)
        if row.rule_code not in disabled
    ]
    recon_run = _persist_reconciliation(db, report, extract_run, validation_rows)
    issues = _validation_rows_to_issues(validation_rows)

    extract_run.summary = {
        **(extract_run.summary or {}),
        "fields_persisted": field_count,
        "issues": len(issues),
    }
    db.flush()

    logger.info(
        "[Channel U] 完成 report_id=%s fields=%s issues=%s",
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


def _persist_extraction_run(
    db: Session,
    report: Report,
    extraction: DocumentExtractionResult,
) -> UFAExtractionRun:
    basic = extraction.basic_info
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
        },
    )
    db.add(run)
    db.flush()
    return run


def _persist_field_values(
    db: Session,
    report: Report,
    run: UFAExtractionRun,
    extraction: DocumentExtractionResult,
) -> int:
    rows = list(_field_rows(extraction))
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


def _persist_reconciliation(
    db: Session,
    report: Report,
    extract_run: UFAExtractionRun,
    rows: list[_ValidationRow],
) -> UFAReconciliationRun:
    passed = sum(1 for row in rows if row.status == "pass")
    failed = sum(1 for row in rows if row.status in {"failed", "evaluation_failed"})
    skipped = sum(1 for row in rows if row.status == "skipped")
    status = "failed" if failed else "partial" if skipped else "success"

    run = UFAReconciliationRun(
        extract_run_id=extract_run.id,
        report_id=report.id,
        scope="current",
        status=status,
        rules_total=len(rows),
        rules_passed=passed,
        rules_failed=failed,
        rules_skipped=skipped,
    )
    db.add(run)
    db.flush()

    for row in rows:
        db.add(UFAReconciliationResult(
            run_id=run.id,
            rule_code=row.rule_code,
            rule_name=row.rule_name,
            formula=row.formula,
            status=row.status,
            severity=row.severity,
            left_value=row.left_value,
            right_value=row.right_value,
            diff_value=row.diff_value,
            message=row.message,
            source_table_index=row.source_table_index,
        ))
    db.flush()
    return run


def _validate_extraction(extraction: DocumentExtractionResult) -> list[_ValidationRow]:
    rows: list[_ValidationRow] = []

    if extraction.errors:
        rows.append(_ValidationRow(
            rule_code="UFA-EXTRACT-001",
            rule_name="UFA 提取过程异常",
            status="evaluation_failed",
            severity="warning",
            message="；".join(extraction.errors),
        ))

    if not any((
        extraction.financial_indicators,
        extraction.nav_performance,
        extraction.portfolio,
        extraction.share_changes,
        extraction.fund_expenses,
        extraction.holder_info,
    )):
        rows.append(_ValidationRow(
            rule_code="UFA-EXTRACT-002",
            rule_name="UFA 未提取到有效底稿数据",
            status="skipped",
            severity="warning",
            message="未能从报告中提取到可用于数据稽核的结构化字段",
        ))

    rows.extend(_validate_share_changes(extraction))
    rows.extend(_validate_holder_ratios(extraction))
    rows.extend(_validate_nav_performance(extraction))
    return rows


def _validate_share_changes(extraction: DocumentExtractionResult) -> list[_ValidationRow]:
    rows: list[_ValidationRow] = []
    for idx, row in enumerate(extraction.share_changes, start=1):
        begin = _to_decimal(row.begin_share)
        subscription = _to_decimal(row.subscription_share) or Decimal("0")
        redemption = _to_decimal(row.redemption_share) or Decimal("0")
        change = _to_decimal(row.change_amount)
        end = _to_decimal(row.end_share)
        if begin is None or end is None:
            continue

        if change is not None:
            left = begin + subscription - redemption + change
            formula = "begin + subscription - redemption + change = end"
        elif row.subscription_share or row.redemption_share:
            left = begin + subscription - redemption
            formula = "begin + subscription - redemption = end"
        else:
            continue

        diff = left - end
        status = "pass" if abs(diff) <= _TOLERANCE else "failed"
        rows.append(_ValidationRow(
            rule_code="UFA-SHARE-001",
            rule_name="基金份额变动平衡校验",
            status=status,
            severity="danger" if status == "failed" else "info",
            formula=formula,
            left_value=str(left),
            right_value=str(end),
            diff_value=str(diff),
            message=(
                f"{row.share_class or f'第{idx}组'}份额变动不平："
                f"计算值 {left}，披露期末值 {end}，差异 {diff}"
            ) if status == "failed" else "份额变动平衡",
        ))
    return rows


def _validate_holder_ratios(extraction: DocumentExtractionResult) -> list[_ValidationRow]:
    rows: list[_ValidationRow] = []
    for idx, row in enumerate(extraction.holder_info, start=1):
        institution = _to_decimal(row.institution_ratio)
        individual = _to_decimal(row.individual_ratio)
        if institution is None or individual is None:
            continue
        total = institution + individual
        diff = total - Decimal("100")
        status = "pass" if abs(diff) <= _TOLERANCE else "failed"
        rows.append(_ValidationRow(
            rule_code="UFA-HOLDER-001",
            rule_name="持有人结构占比合计校验",
            status=status,
            severity="warning" if status == "failed" else "info",
            formula="institution_ratio + individual_ratio = 100%",
            left_value=str(total),
            right_value="100",
            diff_value=str(diff),
            message=(
                f"{row.share_class or f'第{idx}组'}持有人占比合计为 {total}%，"
                f"与 100% 差异 {diff}%"
            ) if status == "failed" else "持有人占比合计为 100%",
        ))
    return rows


def _validate_nav_performance(extraction: DocumentExtractionResult) -> list[_ValidationRow]:
    rows: list[_ValidationRow] = []
    for idx, row in enumerate(extraction.nav_performance, start=1):
        growth = _to_decimal(row.nav_growth_rate)
        benchmark = _to_decimal(row.benchmark_return)
        disclosed_diff = _to_decimal(row.difference_1)
        if growth is None or benchmark is None or disclosed_diff is None:
            continue
        calculated = growth - benchmark
        diff = calculated - disclosed_diff
        status = "pass" if abs(diff) <= _TOLERANCE else "failed"
        rows.append(_ValidationRow(
            rule_code="UFA-NAV-001",
            rule_name="净值增长率与业绩基准差异校验",
            status=status,
            severity="warning" if status == "failed" else "info",
            formula="nav_growth_rate - benchmark_return = difference_1",
            left_value=str(calculated),
            right_value=str(disclosed_diff),
            diff_value=str(diff),
            message=(
                f"{row.period or f'第{idx}期'}净值增长率差异计算值 {calculated}%，"
                f"披露值 {disclosed_diff}%，差异 {diff}%"
            ) if status == "failed" else "净值增长率差异匹配",
        ))
    return rows


def _validation_rows_to_issues(rows: list[_ValidationRow]) -> list[IssueCandidate]:
    issues: list[IssueCandidate] = []
    for row in rows:
        if row.status not in {"failed", "evaluation_failed", "skipped"}:
            continue
        node_id = f"table_{row.source_table_index}" if row.source_table_index is not None else ""
        issues.append(IssueCandidate(
            rule_code=row.rule_code,
            severity=row.severity,
            section_id="Channel U",
            title=f"数据稽核：{row.rule_name}",
            description=row.message or row.formula or row.rule_name,
            node_id=node_id,
        ))
    return issues


def _field_rows(extraction: DocumentExtractionResult) -> Iterable[dict[str, Any]]:
    if extraction.basic_info:
        for field, value in extraction.basic_info.to_dict().items():
            yield _field_row("basic_info", f"basic_info.{field}", field, value)

    for idx, row in enumerate(extraction.financial_indicators, start=1):
        data = row.to_dict()
        for field in ("indicator_name", "amounts", "percentages"):
            yield _field_row("financial_indicators", f"financial_indicators[{idx}].{field}", field, data.get(field, ""))

    for idx, row in enumerate(extraction.nav_performance, start=1):
        for field, value in row.to_dict().items():
            if field in {"fund_code", "fund_name", "report_date", "share_class"}:
                continue
            yield _field_row("nav_performance", f"nav_performance[{idx}].{field}", field, value)

    for idx, row in enumerate(extraction.portfolio, start=1):
        for field, value in row.to_dict().items():
            if field in {"fund_code", "fund_name", "report_date", "share_class", "table_index"}:
                continue
            yield _field_row(
                "portfolio",
                f"portfolio[{idx}].{field}",
                field,
                value,
                source_table_index=row.table_index or None,
            )

    for idx, row in enumerate(extraction.share_changes, start=1):
        for field, value in row.to_dict().items():
            if field in {"fund_code", "fund_name", "report_date", "share_class"}:
                continue
            yield _field_row("share_changes", f"share_changes[{idx}].{field}", field, value)

    for idx, row in enumerate(extraction.fund_expenses, start=1):
        for field, value in row.to_dict().items():
            if field in {"fund_code", "fund_name", "report_date", "share_class", "report_type"}:
                continue
            yield _field_row("fund_expenses", f"fund_expenses[{idx}].{field}", field, value)

    for idx, row in enumerate(extraction.holder_info, start=1):
        for field, value in row.to_dict().items():
            if field in {"fund_code", "fund_name", "report_date", "share_class"}:
                continue
            yield _field_row("holder_info", f"holder_info[{idx}].{field}", field, value)


def _field_row(
    category: str,
    ufa_address: str,
    label: str,
    raw_value: Any,
    *,
    source_table_index: int | None = None,
) -> dict[str, Any]:
    return {
        "category": category,
        "ufa_address": ufa_address,
        "label": label,
        "raw_value": "" if raw_value is None else str(raw_value),
        "source_table_index": source_table_index,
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
