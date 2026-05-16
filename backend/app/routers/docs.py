"""
文档管理路由
文档列表、上传、详情、删除、版本链、导出
"""

import logging
import os
from uuid import UUID, uuid4
from datetime import datetime, timedelta, timezone
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Query, UploadFile, File, Form
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session

from ..core.database import get_db
from ..core.file_safety import (
    ensure_upload_root,
    safe_resolve_upload_path,
    save_upload_file,
    validate_extension,
)
from ..core.audit_middleware import log_audit_action
from ..core.security import get_current_user, require_role
from ..models.models import Document, Fund, User

router = APIRouter()
logger = logging.getLogger(__name__)

_DOCS_SUBDIR = "docs"

def _escape_like(s: str) -> str:
    """转义 LIKE 通配符"""
    return s.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")

def _make_doc_download_url(doc_id: str) -> str:
    """生成文档逻辑下载 URL"""
    return f"/api/docs/{doc_id}/download"


def _format_size(bytes_val: int) -> str:
    if bytes_val < 1024:
        return f"{bytes_val} B"
    if bytes_val < 1024 * 1024:
        return f"{bytes_val / 1024:.1f} KB"
    return f"{bytes_val / (1024 * 1024):.1f} MB"


@router.get("")
def list_docs(
    page: int = Query(1, ge=1),
    page_size: int = Query(10, ge=1, le=100),
    keyword: str = Query("", description="搜索标题"),
    doc_type: str = Query("", description="文档类型筛选"),
    status: str = Query("", description="状态筛选"),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """文档列表"""
    query = db.query(Document).outerjoin(Fund, Document.fund_id == Fund.id)

    if keyword:
        kw = f"%{_escape_like(keyword)}%"
        esc = "\\\\"
        query = query.filter(Document.title.ilike(kw, escape=esc) | Fund.name.ilike(kw, escape=esc) | Fund.code.ilike(kw, escape=esc))
    if doc_type:
        query = query.filter(Document.doc_type == doc_type)
    if status:
        query = query.filter(Document.status == status)

    total = query.count()
    docs = query.order_by(Document.created_at.desc()).offset((page - 1) * page_size).limit(page_size).all()

    fund_ids = {d.fund_id for d in docs if d.fund_id}
    funds_map: dict = {}
    if fund_ids:
        funds_map = {f.id: f for f in db.query(Fund).filter(Fund.id.in_(fund_ids)).all()}

    result = []
    for d in docs:
        fund = funds_map.get(d.fund_id) if d.fund_id else None
        result.append({
            "id": str(d.id),
            "docType": d.doc_type,
            "title": d.title,
            "fundCode": fund.code if fund else "—",
            "fundName": fund.name if fund else "—",
            "period": d.period or "—",
            "version": d.version or "—",
            "uploadTime": d.created_at.strftime("%Y-%m-%d %H:%M") if d.created_at else "",
            "size": _format_size(d.file_size),
            "status": d.status,
            "file_url": _make_doc_download_url(str(d.id)) if d.file_url else None,
        })

    return {
        "items": result,
        "total": total,
        "page": page,
        "page_size": page_size,
        "total_pages": (total + page_size - 1) // page_size,
    }


@router.post("/upload")
def upload_doc(
    file: UploadFile = File(...),
    doc_type: str = Form(""),
    fund_id: str = Form(""),
    version: str = Form(""),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("admin", "rule_admin", "auditor", "reviewer")),
):
    """上传文档"""
    ext = validate_extension(file.filename or "")
    file_id = str(uuid4())
    stored_name = f"{file_id}.{ext}"

    upload_root = ensure_upload_root()
    target_dir = upload_root / _DOCS_SUBDIR
    target_dir.mkdir(parents=True, exist_ok=True)
    dest = target_dir / stored_name

    bytes_written = save_upload_file(file, dest)

    fund_uuid = None
    if fund_id:
        try:
            fund_uuid = UUID(fund_id)
        except ValueError:
            pass

    title = os.path.splitext(file.filename or "")[0]

    doc = Document(
        fund_id=fund_uuid,
        doc_type=doc_type or "其他",
        title=title,
        file_url=f"/uploads/{_DOCS_SUBDIR}/{stored_name}",
        file_size=bytes_written,
        version=version or "—",
        period="",
        status="已归档" if version == "终稿" else "待归档",
    )
    db.add(doc)
    db.commit()
    db.refresh(doc)

    log_audit_action(
        user_id=current_user.id,
        action="upload_document",
        target_type="document",
        target_id=str(doc.id),
        new_value={
            "title": doc.title,
            "doc_type": doc.doc_type,
            "file_size": bytes_written,
        },
    )

    return {
        "id": str(doc.id),
        "filename": file.filename,
        "size": bytes_written,
        "doc_type": doc.doc_type,
        "file_url": _make_doc_download_url(str(doc.id)),
        "message": "文档上传成功",
    }


@router.get("/{doc_id}")
def get_doc(
    doc_id: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """文档详情"""
    try:
        uid = UUID(doc_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="无效的文档ID")

    doc = db.query(Document).filter(Document.id == uid).first()
    if not doc:
        raise HTTPException(status_code=404, detail="文档不存在")

    fund = db.query(Fund).filter(Fund.id == doc.fund_id).first() if doc.fund_id else None

    # 查询版本链
    versions = []
    if doc.fund_id and doc.doc_type:
        version_rows = (
            db.query(Document)
            .filter(Document.fund_id == doc.fund_id, Document.doc_type == doc.doc_type)
            .order_by(Document.created_at.desc())
            .all()
        )
        versions = [
            {
                "id": str(v.id),
                "version": v.version or "—",
                "status": v.status,
                "created_at": v.created_at.isoformat() if v.created_at else None,
            }
            for v in version_rows
        ]

    return {
        "id": str(doc.id),
        "title": doc.title,
        "doc_type": doc.doc_type,
        "fund_code": fund.code if fund else "—",
        "fund_name": fund.name if fund else "—",
        "version": doc.version,
        "period": doc.period,
        "status": doc.status,
        "file_url": _make_doc_download_url(str(doc.id)) if doc.file_url else None,
        "file_size": _format_size(doc.file_size),
        "created_at": doc.created_at.isoformat() if doc.created_at else None,
        "versions": versions,
    }


@router.delete("/{doc_id}")
def delete_doc(
    doc_id: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("admin", "rule_admin")),
):
    """删除文档"""
    try:
        uid = UUID(doc_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="无效的文档ID")

    doc = db.query(Document).filter(Document.id == uid).first()
    if not doc:
        raise HTTPException(status_code=404, detail="文档不存在")

    snapshot = {"title": doc.title, "doc_type": doc.doc_type, "version": doc.version}

    if doc.file_url:
        try:
            file_path = safe_resolve_upload_path(doc.file_url)
            if file_path.exists():
                file_path.unlink()
        except (HTTPException, OSError):
            logger.warning("删除物理文件失败 doc_id=%s", doc_id)

    db.delete(doc)
    db.commit()

    log_audit_action(
        user_id=current_user.id,
        action="delete_document",
        target_type="document",
        target_id=str(uid),
        old_value=snapshot,
    )

    return {"message": "文档已删除"}


@router.get("/{doc_id}/versions")
def doc_versions(
    doc_id: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """文档版本链"""
    try:
        uid = UUID(doc_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="无效的文档ID")

    doc = db.query(Document).filter(Document.id == uid).first()
    if not doc:
        raise HTTPException(status_code=404, detail="文档不存在")

    if not doc.fund_id or not doc.doc_type:
        return {"items": []}

    versions = (
        db.query(Document)
        .filter(Document.fund_id == doc.fund_id, Document.doc_type == doc.doc_type)
        .order_by(Document.created_at.desc())
        .all()
    )

    return {
        "items": [
            {
                "id": str(v.id),
                "version": v.version or "—",
                "status": v.status,
                "created_at": v.created_at.isoformat() if v.created_at else None,
                "is_current": v.id == doc.id,
            }
            for v in versions
        ]
    }

@router.get("/{doc_id}/download")
def download_doc(
    doc_id: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """下载文档原文件"""
    try:
        uid = UUID(doc_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="无效的文档ID")

    doc = db.query(Document).filter(Document.id == uid).first()
    if not doc or not doc.file_url:
        raise HTTPException(status_code=404, detail="文档不存在或未找到文件")
    
    file_path = safe_resolve_upload_path(doc.file_url)
    if not file_path.exists():
        raise HTTPException(status_code=404, detail="物理文件不存在")
    
    return StreamingResponse(
        open(file_path, "rb"),
        media_type="application/octet-stream",
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(doc.title + file_path.suffix)}"}
    )
