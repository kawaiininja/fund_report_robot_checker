"""
扫描任务路由
手动触发扫描、查询扫描日志、纠正文档分类、重试失败记录
"""

import asyncio
import logging
from typing import Optional
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy.orm import Session
from sqlalchemy import desc

from ..core.database import get_db
from ..core.security import get_current_user
from ..core.security import get_current_user, require_role
from ..core.audit_middleware import log_audit_action
from ..models.models import ScanLog, AuditTask, User

router = APIRouter()
logger = logging.getLogger(__name__)


class ClassifyUpdate(BaseModel):
    doc_type: str


class TriggerScanResponse(BaseModel):
    scanned: int
    results: list


class ScanLogItem(BaseModel):
    id: str
    file_name: str
    file_path: str
    file_size: int
    status: str
    sub_stage: Optional[str] = None
    doc_type: Optional[str] = None
    confidence: Optional[str] = None
    task_id: Optional[str] = None
    error_message: Optional[str] = None
    created_at: Optional[str] = None


class ScanLogListResponse(BaseModel):
    items: list[ScanLogItem]
    total: int
    page: int
    page_size: int
    total_pages: int


class ClassifyUpdateResponse(BaseModel):
    id: str
    doc_type: str
    message: str


@router.post("/trigger", response_model=TriggerScanResponse)
def trigger_scan(
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("admin", "reviewer")),
):
    """手动触发一次文件夹扫描"""
    try:
        from ..services.scanner import FolderScanner, get_scanner
        from ..utils.filename_parser import DocumentClassifier
        scanner = get_scanner()
        if not scanner:
            raise HTTPException(status_code=400, detail="文件夹扫描器未配置，请先配置 SCAN_WATCH_DIR")
        # 使用已有的 scan() 方法
        new_files = scanner.scan()
        results = []

        for f_info in new_files:
            log = ScanLog(
                file_path=f_info.get("file_path", ""),
                file_name=f_info.get("filename", ""),
                file_size=f_info.get("file_size", 0),
                file_hash=f_info.get("fingerprint", ""),
                status="scanned",
                doc_type=f_info.get("classification", {}).get("report_type_label", ""),
            )
            db.add(log)
            db.commit()
            db.refresh(log)
            results.append({
                "file_name": log.file_name,
                "status": "scanned",
                "log_id": str(log.id),
            })

        log_audit_action(
            user_id=current_user.id,
            action="trigger_scan",
            target_type="scan_task",
            target_id="",
            new_value={"files_found": len(new_files)},
        )

        return {"scanned": len(new_files), "results": results}
    except Exception as exc:
        logger.exception("触发扫描失败")
        raise HTTPException(status_code=500, detail=f"扫描失败: {exc}")


@router.get("/logs", response_model=ScanLogListResponse)
def list_scan_logs(
    status: Optional[str] = Query(None),
    doc_type: Optional[str] = Query(None),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """扫描日志列表"""
    q = db.query(ScanLog)
    if status:
        q = q.filter(ScanLog.status == status)
    if doc_type:
        q = q.filter(ScanLog.doc_type == doc_type)

    total = q.count()
    logs = q.order_by(desc(ScanLog.created_at)).offset((page - 1) * page_size).limit(page_size).all()

    return {
        "items": [
            {
                "id": str(l.id),
                "file_name": l.file_name,
                "file_path": l.file_path,
                "file_size": l.file_size,
                "status": l.status,
                "sub_stage": l.sub_stage,
                "doc_type": l.doc_type,
                "confidence": l.confidence,
                "task_id": l.task_id,
                "error_message": l.error_message,
                "created_at": l.created_at.isoformat() if l.created_at else None,
            }
            for l in logs
        ],
        "total": total,
        "page": page,
        "page_size": page_size,
        "total_pages": (total + page_size - 1) // page_size,
    }


@router.patch("/{log_id}/classify", response_model=ClassifyUpdateResponse)
def update_scan_classification(
    log_id: str,
    body: ClassifyUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("admin", "reviewer")),
):
    """人工纠正文档分类"""
    try:
        uid = UUID(log_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="无效的日志ID")

    log = db.query(ScanLog).filter(ScanLog.id == uid).first()
    if not log:
        raise HTTPException(status_code=404, detail="扫描日志不存在")

    old_type = log.doc_type
    log.doc_type = body.doc_type
    db.commit()

    # 同步更新关联任务
    if log.task_id:
        try:
            task = db.query(AuditTask).filter(AuditTask.id == UUID(log.task_id)).first()
            if task:
                task.doc_type = body.doc_type
                task.classified_by = "manual"
                db.commit()
        except (ValueError, Exception):
            pass

    log_audit_action(
        user_id=current_user.id,
        action="update_classification",
        target_type="scan_log",
        target_id=log_id,
        old_value={"doc_type": old_type},
        new_value={"doc_type": body.doc_type},
    )

    return {"id": log_id, "doc_type": body.doc_type, "message": "分类已更新"}


class RetryResponse(BaseModel):
    id: str
    status: str
    task_id: Optional[str] = None
    message: str


@router.post("/{log_id}/retry", response_model=RetryResponse)
async def retry_scan_log(
    log_id: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("admin", "reviewer")),
):
    """重试失败的扫描记录

    从 ScanLog.file_info_json 恢复原始文件信息，重新触发处理流程。
    仅允许重试 status 为 error 或 skipped 的记录。
    """
    try:
        uid = UUID(log_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="无效的日志ID")

    log = db.query(ScanLog).filter(ScanLog.id == uid).first()
    if not log:
        raise HTTPException(status_code=404, detail="扫描日志不存在")

    if log.status not in ("error", "skipped"):
        raise HTTPException(
            status_code=400,
            detail=f"仅可重试失败或跳过的记录，当前状态: {log.status}",
        )

    # 从 file_info_json 恢复原始文件信息
    file_info = log.file_info_json
    if not file_info:
        # 回退：从 ScanLog 字段重建最简 file_info
        file_info = {
            "file_path": log.file_path,
            "filename": log.file_name,
            "file_size": log.file_size,
            "fingerprint": log.file_hash,
            "file_type": "pdf" if log.file_name.lower().endswith(".pdf") else "docx",
            "classification": {},
        }

    # 校验源文件是否仍存在
    from pathlib import Path
    source_path = file_info.get("file_path") or file_info.get("source_path", "")
    if source_path and not Path(source_path).exists():
        raise HTTPException(
            status_code=400,
            detail=f"源文件已不存在: {source_path}",
        )

    # 更新状态为重试中
    log.status = "pending"
    log.sub_stage = "retrying"
    log.error_message = None
    db.commit()

    # 重新触发处理流程
    from ..services.scanner import _process_one_file_sync, spawn_scanned_pipeline

    try:
        params = await asyncio.to_thread(_process_one_file_sync, file_info)
        if params:
            # 处理成功，触发 Pipeline
            spawn_scanned_pipeline(
                task_id=params["task_id"],
                report_id=params["report_id"],
            )
            log.status = "sorted"
            log.sub_stage = "retried"
            log.error_message = None
            db.commit()
            log_audit_action(
                user_id=current_user.id,
                action="retry_scan_log",
                target_type="scan_log",
                target_id=log_id,
                new_value={"status": "retrying", "task_id": params["task_id"]},
            )
            return {
                "id": log_id,
                "status": "retrying",
                "task_id": params["task_id"],
                "message": "重试已触发，正在处理",
            }
        else:
            # 处理失败（_process_one_file_sync 内部已写新 scan_log，同时恢复原记录终态）
            log.status = "error"
            log.sub_stage = "retry_failed"
            log.error_message = "重试处理失败，请检查扫描日志"
            db.commit()
            return {
                "id": log_id,
                "status": "failed",
                "task_id": None,
                "message": "重试处理失败，请检查日志",
            }
    except Exception as exc:
        logger.exception(f"重试扫描记录失败: {log_id}")
        log.status = "error"
        log.error_message = str(exc)
        db.commit()
        raise HTTPException(status_code=500, detail=f"重试失败: {exc}")
