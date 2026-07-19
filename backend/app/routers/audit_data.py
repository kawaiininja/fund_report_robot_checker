"""审计报告数据上传 / 查询 / 清空路由。"""

import logging
import uuid as _uuid
from typing import Literal

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session

from ..core.database import get_db
from ..core.security import get_current_user, require_role
from ..models.models import Report, UFAExtractionRun, UFAFieldValue, User
from ..services.ufa.audit_service import (
    AUDIT_CATEGORY,
    clear_audit_fields,
    extract_and_persist,
    latest_extract_run,
    stage_workbook_path,
    store_audit_upload,
)

from .reconciliation import _export_response

router = APIRouter()
logger = logging.getLogger(__name__)

_ALLOWED_EXT = {"docx"}


@router.post("/reports/{report_id}/audit-files")
async def upload_audit_files(
    report_id: str,
    files: list[UploadFile] = File(...),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("admin", "auditor", "fund_accountant")),
):
    """上传审计报告 Word（可多文件），提取并持久化审计字段，随后自动执行审计勾稽。"""
    report = db.query(Report).filter(Report.id == report_id).first()
    if report is None:
        raise HTTPException(status_code=404, detail="报告不存在")

    if latest_extract_run(db, report.id) is None:
        raise HTTPException(status_code=409, detail="该报告尚未完成年报提取，请先执行提取")

    stored: list[str] = []
    for f in files:
        name = f.filename or ""
        ext = name.lower().rsplit(".", 1)[-1] if "." in name else ""
        if ext not in _ALLOWED_EXT:
            raise HTTPException(status_code=400, detail=f"仅支持 .docx 文件: {name}")
        stored.append(store_audit_upload(name, await f.read()))

    result = extract_and_persist(db, report, stored)
    if not result.get("success"):
        raise HTTPException(status_code=422, detail=result.get("message", "提取失败"))
    result["stored_files"] = len(stored)
    return result


@router.get("/reports/{report_id}/audit-fields")
def list_audit_fields(
    report_id: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("admin", "auditor", "fund_accountant")),
):
    report = db.query(Report).filter(Report.id == report_id).first()
    if report is None:
        raise HTTPException(status_code=404, detail="报告不存在")
    rows = (
        db.query(UFAFieldValue)
        .join(UFAExtractionRun, UFAFieldValue.run_id == UFAExtractionRun.id)
        .filter(UFAExtractionRun.report_id == report.id, UFAFieldValue.category == AUDIT_CATEGORY)
        .order_by(UFAFieldValue.created_at)
        .all()
    )
    return {
        "fields": [
            {"key": r.ufa_address, "raw_value": r.raw_value,
             "numeric_value": float(r.numeric_value) if r.numeric_value is not None else None}
            for r in rows
        ],
        "count": len(rows),
    }


@router.delete("/reports/{report_id}/audit-fields")
def delete_audit_fields(
    report_id: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("admin", "auditor", "fund_accountant")),
):
    report = db.query(Report).filter(Report.id == report_id).first()
    if report is None:
        raise HTTPException(status_code=404, detail="报告不存在")
    deleted = clear_audit_fields(db, report)
    return {"success": True, "deleted": deleted}


@router.get("/reports/{report_id}/audit-fields/export")
def export_audit_fields(
    report_id: str,
    format: Literal["csv", "xlsx"] = Query("xlsx"),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    report = db.query(Report).filter(Report.id == report_id).first()
    if report is None:
        raise HTTPException(status_code=404, detail="报告不存在")
    rows = (
        db.query(UFAFieldValue)
        .join(UFAExtractionRun, UFAFieldValue.run_id == UFAExtractionRun.id)
        .filter(UFAExtractionRun.report_id == report.id, UFAFieldValue.category == AUDIT_CATEGORY)
        .order_by(UFAFieldValue.ufa_address)
        .all()
    )
    headers = ["UFA地址", "原始值", "数值"]
    data = [
        [r.ufa_address, r.raw_value, float(r.numeric_value) if r.numeric_value is not None else None]
        for r in rows
    ]
    filename = f"审计数据_{report.report_type}_{report.period_end}"
    return _export_response(filename, headers, data, format)


@router.get("/reports/{report_id}/audit-extract/export")
def export_audit_stage(
    report_id: str,
    stage: Literal["raw", "selective", "compress"] = Query(...),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    report = db.query(Report).filter(Report.id == report_id).first()
    if report is None:
        raise HTTPException(status_code=404, detail="报告不存在")
    path = stage_workbook_path(report.id, stage)
    if not path.is_file():
        raise HTTPException(status_code=404, detail=f"该报告暂无{stage}阶段导出，请先上传审计报告")
    return FileResponse(
        path,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        filename=f"审计报告_{stage}_{report.report_type}_{report.period_end}.xlsx",
    )
