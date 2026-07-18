"""账务数据上传 / 查询 / 清空路由。"""

import logging

from fastapi import APIRouter, Depends, HTTPException, UploadFile, File
from sqlalchemy.orm import Session

from ..core.database import get_db
from ..core.security import get_current_user, require_role
from ..models.models import Report, UFAExtractionRun, UFAFieldValue, User
from ..services.ufa.account_service import (
    ACCOUNT_CATEGORY,
    clear_account_fields,
    extract_and_persist,
    latest_extract_run,
    store_account_upload,
)

router = APIRouter()
logger = logging.getLogger(__name__)

_ALLOWED_EXT = {"xls", "xlsx"}


@router.post("/reports/{report_id}/account-files")
async def upload_account_files(
    report_id: str,
    files: list[UploadFile] = File(...),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("admin", "auditor", "fund_accountant")),
):
    """上传账务系统 Excel（可多文件），提取并持久化账务字段，随后自动执行账务勾稽。"""
    report = db.query(Report).filter(Report.id == report_id).first()
    if report is None:
        raise HTTPException(status_code=404, detail="报告不存在")
    if not files:
        raise HTTPException(status_code=400, detail="未选择文件")

    stored: list[str] = []
    for f in files:
        name = f.filename or ""
        ext = name.lower().rsplit(".", 1)[-1] if "." in name else ""
        if ext not in _ALLOWED_EXT:
            raise HTTPException(status_code=400, detail=f"仅支持 .xls/.xlsx 文件: {name}")
        stored.append(store_account_upload(name, await f.read()))

    if latest_extract_run(db, report.id) is None:
        raise HTTPException(status_code=409, detail="该报告尚未完成年报提取，请先执行提取")

    result = extract_and_persist(db, report, stored)
    if not result.get("success"):
        raise HTTPException(status_code=422, detail=result.get("message", "提取失败"))
    result["stored_files"] = len(stored)
    return result


@router.get("/reports/{report_id}/account-fields")
def list_account_fields(
    report_id: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    report = db.query(Report).filter(Report.id == report_id).first()
    if report is None:
        raise HTTPException(status_code=404, detail="报告不存在")
    rows = (
        db.query(UFAFieldValue)
        .join(UFAExtractionRun, UFAFieldValue.run_id == UFAExtractionRun.id)
        .filter(UFAExtractionRun.report_id == report.id, UFAFieldValue.category == ACCOUNT_CATEGORY)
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


@router.delete("/reports/{report_id}/account-fields")
def delete_account_fields(
    report_id: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("admin", "auditor", "fund_accountant")),
):
    report = db.query(Report).filter(Report.id == report_id).first()
    if report is None:
        raise HTTPException(status_code=404, detail="报告不存在")
    deleted = clear_account_fields(db, report)
    return {"success": True, "deleted": deleted}
