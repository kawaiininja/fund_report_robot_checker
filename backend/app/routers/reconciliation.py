"""钩稽比对 API — 多源比对、跨期比对、校验摘要。"""

from __future__ import annotations

import csv
import io
import uuid
from decimal import Decimal
from typing import Any, Literal
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from sqlalchemy.orm import Session

from ..core.database import get_db
from ..core.security import get_current_user
from ..models.models import AuditIssue, Report, Rule, UFAExtractionRun, UFAFieldValue, UFAReconciliationRun, UFAReconciliationResult
from ..services.data_resolver import load_standardized_data
from ..services.db_validator import DBValidator
from ..services.recon_left_items import resolve_left_items
from ..services.rule_utils import approx_eq, parse_num

router = APIRouter()


class MatrixRow(BaseModel):
    rule_code: str
    field: str
    left: dict[str, Any]
    right: dict[str, Any]
    delta: float | None
    status: str  # pass | fail | skip


class ReconciliationMatrixOut(BaseModel):
    report_id: str
    rows: list[MatrixRow]


class CrossPeriodRow(BaseModel):
    field: str
    current_value: str | float | None
    previous_value: str | float | None
    rule_code: str
    status: str
    level: str


class CrossPeriodOut(BaseModel):
    report_id: str
    previous_report_id: str | None
    rows: list[CrossPeriodRow]


class ValidationSummaryOut(BaseModel):
    report_id: str
    total_issues: int
    by_severity: dict[str, int]
    by_priority: dict[str, int]
    p0_rules: list[str]


class UFAFieldValueOut(BaseModel):
    category: str
    ufa_address: str
    label: str
    raw_value: str
    numeric_value: float | None = None
    source_table_index: int | None = None
    source_row: int | None = None
    source_col: int | None = None


class UFAFieldsOut(BaseModel):
    report_id: str
    run_id: str | None = None
    fields: list[UFAFieldValueOut]


class UFALeftItemOut(BaseModel):
    ufa_key: str
    table_index: int | None = None
    row: int | None = None
    col: int | None = None
    cell_text: str = ""


class UFAReconciliationResultOut(BaseModel):
    id: str
    rule_code: str
    rule_name: str
    formula: str
    status: str
    severity: str
    left_value: str | None = None
    right_value: str | None = None
    diff_value: str | None = None
    message: str | None = None
    missing_fields: list[str] = []
    placeholder_fields: list[str] = []
    value_origin: str = "real"
    left_items: list[UFALeftItemOut] = []


class UFAReconciliationsOut(BaseModel):
    report_id: str
    run_id: str | None = None
    scope: Literal["current", "cross", "audit"]
    results: list[UFAReconciliationResultOut]


def _extra_list(extra: dict | None, key: str) -> list[str]:
    """Safely extract a list[str] from the extra JSONB column."""
    if not extra or not isinstance(extra, dict):
        return []
    val = extra.get(key)
    if not isinstance(val, list):
        return []
    return [str(v) for v in val]


def _compute_value_origin(
    left_value: str | None,
    right_value: str | None,
    missing_fields: list[str],
    placeholder_fields: list[str],
) -> str:
    """Classify whether zero values are real business data or extraction placeholders.

    Returns one of:
    - "real": all values are genuine (no missing/placeholder tracking)
    - "extraction_failed": at least one field was missing/blank → zeros are placeholders
    - "has_placeholder": some fields were absent from an extracted table → zeros may be placeholders
    - "unknown": legacy data without tracking metadata
    """
    has_missing = bool(missing_fields)
    has_placeholder = bool(placeholder_fields)

    # No tracking info at all — legacy data (pre-enhancement) or genuinely clean result.
    if not has_missing and not has_placeholder:
        # Check if either value is zero — if so, we can't tell without tracking info.
        for v in (left_value, right_value):
            if v is not None:
                try:
                    if Decimal(v) == 0:
                        # Could be real zero or untracked placeholder; mark as unknown
                        # only when there's genuinely no extra data (legacy rows).
                        # New rows with real zeros will have empty tracking lists,
                        # so we return "real" — the tracking is authoritative.
                        return "real"
                except Exception:
                    pass
        return "real"

    if has_missing:
        return "extraction_failed"
    return "has_placeholder"




def _priority_for_code(code: str) -> str:
    if code.startswith("G-00") and code in ("G-001", "G-003", "G-004", "G-023", "G-044"):
        return "P0"
    if code.startswith("CY-") or code in ("G-015", "G-041", "G-042", "G-043", "G-055", "QR-006"):
        return "P1"
    return "P2"


@router.get("/reports/{report_id}/validation-summary", response_model=ValidationSummaryOut)
def validation_summary(
    report_id: uuid.UUID,
    db: Session = Depends(get_db),
    _user=Depends(get_current_user),
):
    report = db.query(Report).filter(Report.id == report_id).first()
    if not report:
        raise HTTPException(404, "报告不存在")
    issues = db.query(AuditIssue).filter(AuditIssue.report_id == report_id).all()
    by_sev: dict[str, int] = {}
    by_pri: dict[str, int] = {}
    p0: list[str] = []
    for iss in issues:
        code = iss.rule.code if iss.rule else "UNKNOWN"
        by_sev[iss.severity] = by_sev.get(iss.severity, 0) + 1
        pri = _priority_for_code(code)
        by_pri[pri] = by_pri.get(pri, 0) + 1
        if pri == "P0":
            p0.append(code)
    return ValidationSummaryOut(
        report_id=str(report_id),
        total_issues=len(issues),
        by_severity=by_sev,
        by_priority=by_pri,
        p0_rules=sorted(set(p0)),
    )


@router.get("/reports/{report_id}/reconciliation-matrix", response_model=ReconciliationMatrixOut)
def reconciliation_matrix(
    report_id: uuid.UUID,
    db: Session = Depends(get_db),
    _user=Depends(get_current_user),
):
    report = db.query(Report).filter(Report.id == report_id).first()
    if not report:
        raise HTTPException(404, "报告不存在")
    extracted = (report.parsed_structure or {}).get("extracted_data") or {}
    sections = (report.parsed_structure or {}).get("sections") or []
    std = load_standardized_data(db, report_id, extracted_data=extracted, sections=sections)

    rows: list[MatrixRow] = []
    fi = std.financial_indicators.get("class_a") or std.financial_indicators.get("total")
    nav_end = fi.nav_end if fi else None
    bs_equity = std.balance_sheet.total_equity
    if nav_end is not None and bs_equity is not None:
        delta = nav_end - bs_equity
        rows.append(MatrixRow(
            rule_code="G-051",
            field="期末基金资产净值",
            left={"source": "§3", "field": "nav_end", "value": nav_end},
            right={"source": "balance_sheet", "field": "total_equity", "value": bs_equity},
            delta=delta,
            status="pass" if approx_eq(nav_end, bs_equity, abs_tol=1.0) else "fail",
        ))

    sc = std.share_changes.get("class_a") or std.share_changes.get("total")
    nav_ps = fi.nav_per_share_end if fi else None
    shares = sc.closing_shares if sc else None
    if nav_ps and shares and nav_end:
        calc = nav_ps * shares
        delta = calc - nav_end
        rows.append(MatrixRow(
            rule_code="G-044",
            field="份额×净值=净资产",
            left={"source": "calc", "field": "nav*shares", "value": calc},
            right={"source": "§3", "field": "nav_end", "value": nav_end},
            delta=delta,
            status="pass" if approx_eq(calc, nav_end, abs_tol=0.1) else "fail",
        ))

    eq_end = std.equity_changes.closing_net_assets
    if eq_end is not None and bs_equity is not None:
        rows.append(MatrixRow(
            rule_code="G-023",
            field="净资产变动表期末",
            left={"source": "equity_changes", "field": "closing_net_assets", "value": eq_end},
            right={"source": "balance_sheet", "field": "total_equity", "value": bs_equity},
            delta=eq_end - bs_equity,
            status="pass" if approx_eq(eq_end, bs_equity, abs_tol=1.0) else "fail",
        ))

    port = std.portfolio.total_fair_value
    assets = std.balance_sheet.total_assets
    if port and assets:
        rows.append(MatrixRow(
            rule_code="EQ-001",
            field="投资组合合计",
            left={"source": "portfolio", "field": "total", "value": port},
            right={"source": "balance_sheet", "field": "total_assets", "value": assets},
            delta=port - assets,
            status="pass" if approx_eq(port, assets, rel_tol=0.01, abs_tol=10000) else "fail",
        ))

    return ReconciliationMatrixOut(report_id=str(report_id), rows=rows)


@router.get("/reports/{report_id}/cross-period", response_model=CrossPeriodOut)
def cross_period(
    report_id: uuid.UUID,
    db: Session = Depends(get_db),
    _user=Depends(get_current_user),
):
    report = db.query(Report).filter(Report.id == report_id).first()
    if not report:
        raise HTTPException(404, "报告不存在")
    extracted = (report.parsed_structure or {}).get("extracted_data") or {}
    validator = DBValidator(db)
    prev = validator._find_previous_report(report)
    rows: list[CrossPeriodRow] = []

    if not prev:
        return CrossPeriodOut(report_id=str(report_id), previous_report_id=None, rows=rows)

    prev_extracted = (prev.parsed_structure or {}).get("extracted_data") or {}
    # .get(key, {}) still returns None when the key exists with a null value
    # (common after re-extract); coerce so callers can safely .get().
    curr_sc = extracted.get("share_changes") or {}
    prev_sc = prev_extracted.get("share_changes") or {}
    if not isinstance(curr_sc, dict):
        curr_sc = {}
    if not isinstance(prev_sc, dict):
        prev_sc = {}

    for ck, label in [("class_a", "A类"), ("class_c", "C类"), ("total", "合计")]:
        c = curr_sc.get(ck, {}) if isinstance(curr_sc.get(ck), dict) else {}
        p = prev_sc.get(ck, {}) if isinstance(prev_sc.get(ck), dict) else {}
        o = parse_num(c.get("opening_shares"))
        cl = parse_num(p.get("closing_shares"))
        if o is not None and cl is not None:
            rows.append(CrossPeriodRow(
                field=f"{label}期初份额",
                current_value=o,
                previous_value=cl,
                rule_code="CY-001",
                status="pass" if o == cl else "fail",
                level="danger" if o != cl else "info",
            ))

    curr_fi = extracted.get("financial_indicators") or {}
    prev_fi = prev_extracted.get("financial_indicators") or {}
    if not isinstance(curr_fi, dict):
        curr_fi = {}
    if not isinstance(prev_fi, dict):
        prev_fi = {}
    for ck in ["class_a", "total"]:
        c = curr_fi.get(ck, {}) if isinstance(curr_fi.get(ck), dict) else {}
        p = prev_fi.get(ck, {}) if isinstance(prev_fi.get(ck), dict) else {}
        cn = parse_num(c.get("nav_end"))
        pn = parse_num(p.get("nav_end"))
        if cn is not None and pn is not None:
            rows.append(CrossPeriodRow(
                field=f"{ck}期末资产净值",
                current_value=cn,
                previous_value=pn,
                rule_code="CY-002",
                status="pass" if approx_eq(cn, pn, rel_tol=0.0001, abs_tol=1.0) else "fail",
                level="warning",
            ))

    return CrossPeriodOut(
        report_id=str(report_id),
        previous_report_id=str(prev.id),
        rows=rows,
    )


@router.get("/reports/{report_id}/ufa-fields", response_model=UFAFieldsOut)
def get_ufa_fields(
    report_id: uuid.UUID,
    db: Session = Depends(get_db),
    _user=Depends(get_current_user),
):
    report = db.query(Report).filter(Report.id == report_id).first()
    if not report:
        raise HTTPException(404, "报告不存在")

    extract_run = (
        db.query(UFAExtractionRun)
        .filter(UFAExtractionRun.report_id == report_id)
        .order_by(UFAExtractionRun.created_at.desc())
        .first()
    )
    if not extract_run:
        return UFAFieldsOut(report_id=str(report_id), run_id=None, fields=[])

    fields = (
        db.query(UFAFieldValue)
        .filter(UFAFieldValue.run_id == extract_run.id)
        .order_by(UFAFieldValue.category, UFAFieldValue.ufa_address)
        .all()
    )

    return UFAFieldsOut(
        report_id=str(report_id),
        run_id=str(extract_run.id),
        fields=[
            UFAFieldValueOut(
                category=f.category,
                ufa_address=f.ufa_address,
                label=f.label,
                raw_value=f.raw_value,
                numeric_value=float(f.numeric_value) if f.numeric_value is not None else None,
                source_table_index=f.source_table_index,
                source_row=f.source_row,
                source_col=f.source_col,
            )
            for f in fields
        ]
    )


@router.get("/reports/{report_id}/ufa-reconciliations", response_model=UFAReconciliationsOut)
def get_ufa_reconciliations(
    report_id: uuid.UUID,
    scope: Literal["current", "cross", "audit"] = Query("current"),
    db: Session = Depends(get_db),
    _user=Depends(get_current_user),
):
    report = db.query(Report).filter(Report.id == report_id).first()
    if not report:
        raise HTTPException(404, "报告不存在")

    recon_run = (
        db.query(UFAReconciliationRun)
        .filter(UFAReconciliationRun.report_id == report_id, UFAReconciliationRun.scope == scope)
        .order_by(UFAReconciliationRun.created_at.desc())
        .first()
    )
    if not recon_run:
        return UFAReconciliationsOut(report_id=str(report_id), run_id=None, scope=scope, results=[])

    results = (
        db.query(UFAReconciliationResult)
        .filter(UFAReconciliationResult.run_id == recon_run.id)
        .order_by(UFAReconciliationResult.rule_code)
        .all()
    )

    field_rows = (
        db.query(UFAFieldValue)
        .filter(UFAFieldValue.run_id == recon_run.extract_run_id)
        .all()
    )

    return UFAReconciliationsOut(
        report_id=str(report_id),
        run_id=str(recon_run.id),
        scope=scope,
        results=[
            UFAReconciliationResultOut(
                id=str(r.id),
                rule_code=r.rule_code,
                rule_name=r.rule_name,
                formula=r.formula,
                status=r.status,
                severity=r.severity,
                left_value=r.left_value,
                right_value=r.right_value,
                diff_value=r.diff_value,
                message=r.message,
                missing_fields=_extra_list(r.extra, "missing_fields"),
                placeholder_fields=_extra_list(r.extra, "placeholder_fields"),
                value_origin=_compute_value_origin(
                    r.left_value, r.right_value,
                    _extra_list(r.extra, "missing_fields"),
                    _extra_list(r.extra, "placeholder_fields"),
                ),
                left_items=resolve_left_items(r.formula, field_rows),
            )
            for r in results
        ]
    )


# ==================== G5: 结果导出 ====================

def _export_response(filename: str, headers: list[str], rows: list[list], fmt: str) -> StreamingResponse:
    """把表格行导出为 CSV（utf-8-sig，Excel 友好）或 xlsx 下载响应。"""
    if fmt == "xlsx":
        import openpyxl

        wb = openpyxl.Workbook()
        ws = wb.active
        ws.append(headers)
        for row in rows:
            ws.append(row)
        buf = io.BytesIO()
        wb.save(buf)
        buf.seek(0)
        media_type = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        full_name = f"{filename}.xlsx"
        content: Any = buf
    else:
        buf = io.StringIO()
        buf.write("﻿")
        writer = csv.writer(buf)
        writer.writerow(headers)
        writer.writerows(rows)
        media_type = "text/csv; charset=utf-8"
        full_name = f"{filename}.csv"
        content = io.BytesIO(buf.getvalue().encode("utf-8"))

    return StreamingResponse(
        content,
        media_type=media_type,
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(full_name)}"},
    )


@router.get("/reports/{report_id}/ufa-fields/export")
def export_ufa_fields(
    report_id: uuid.UUID,
    format: Literal["csv", "xlsx"] = Query("xlsx"),
    db: Session = Depends(get_db),
    _user=Depends(get_current_user),
):
    """导出指定报告的 UFA 提取结果（最新一次提取运行）。"""
    report = db.query(Report).filter(Report.id == report_id).first()
    if not report:
        raise HTTPException(404, "报告不存在")

    extract_run = (
        db.query(UFAExtractionRun)
        .filter(UFAExtractionRun.report_id == report_id)
        .order_by(UFAExtractionRun.created_at.desc())
        .first()
    )
    if not extract_run:
        raise HTTPException(404, "该报告暂无提取结果")

    fields = (
        db.query(UFAFieldValue)
        .filter(UFAFieldValue.run_id == extract_run.id)
        .order_by(UFAFieldValue.category, UFAFieldValue.ufa_address)
        .all()
    )
    headers = ["类别", "UFA地址", "项目名称", "原始值", "数值", "来源表序号", "来源行", "来源列"]
    rows = [
        [f.category, f.ufa_address, f.label, f.raw_value,
         float(f.numeric_value) if f.numeric_value is not None else None,
         f.source_table_index, f.source_row, f.source_col]
        for f in fields
    ]
    filename = f"提取结果_{report.report_type}_{report.period_end}"
    return _export_response(filename, headers, rows, format)


@router.get("/reports/{report_id}/ufa-reconciliations/export")
def export_ufa_reconciliations(
    report_id: uuid.UUID,
    scope: Literal["current", "cross", "audit"] = Query("current"),
    format: Literal["csv", "xlsx"] = Query("xlsx"),
    db: Session = Depends(get_db),
    _user=Depends(get_current_user),
):
    """导出指定报告的钩稽核对结果（最新一次核对运行）。"""
    report = db.query(Report).filter(Report.id == report_id).first()
    if not report:
        raise HTTPException(404, "报告不存在")

    recon_run = (
        db.query(UFAReconciliationRun)
        .filter(UFAReconciliationRun.report_id == report_id, UFAReconciliationRun.scope == scope)
        .order_by(UFAReconciliationRun.created_at.desc())
        .first()
    )
    if not recon_run:
        raise HTTPException(404, "该报告暂无核对结果")

    results = (
        db.query(UFAReconciliationResult)
        .filter(UFAReconciliationResult.run_id == recon_run.id)
        .order_by(UFAReconciliationResult.rule_code)
        .all()
    )
    headers = ["规则编号", "规则名称", "勾稽公式", "状态", "级别", "左值", "右值", "差值", "说明"]
    rows = [
        [r.rule_code, r.rule_name, r.formula, r.status, r.severity,
         r.left_value, r.right_value, r.diff_value, r.message]
        for r in results
    ]
    filename = f"核对结果_{scope}_{report.report_type}_{report.period_end}"
    return _export_response(filename, headers, rows, format)
