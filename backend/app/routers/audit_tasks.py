"""
审核任务路由
统一审核任务列表、详情、内容获取、问题列表
兼容现有 report 审核和 word_doc 审核
"""

import html
from typing import Optional
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session
from sqlalchemy import desc

from ..core.database import get_db
from ..core.security import get_current_user
from ..models.models import AuditTask, AuditIssue, Document, Report, Fund, User
from ..schemas.audit_task import (
    AuditTaskListResponse,
    AuditTaskDetailResponse,
    TaskContentReportResponse,
    TaskIssuesResponse,
)

router = APIRouter()


@router.get("", response_model=AuditTaskListResponse)
def list_audit_tasks(
    task_type: Optional[str] = Query(None),
    status: Optional[str] = Query(None),
    doc_type: Optional[str] = Query(None),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """审核任务列表"""
    q = db.query(AuditTask)
    if task_type:
        q = q.filter(AuditTask.task_type == task_type)
    if status:
        q = q.filter(AuditTask.status == status)
    if doc_type:
        q = q.filter(AuditTask.doc_type == doc_type)

    total = q.count()
    tasks = q.order_by(desc(AuditTask.created_at)).offset((page - 1) * page_size).limit(page_size).all()

    # 批量预加载关联数据
    report_source_ids = [t.source_id for t in tasks if t.task_type == "report"]
    doc_source_ids = [t.source_id for t in tasks if t.task_type != "report"]

    reports_map: dict = {}
    funds_map: dict = {}
    if report_source_ids:
        reports = db.query(Report).filter(Report.id.in_(report_source_ids)).all()
        reports_map = {r.id: r for r in reports}
        fund_ids = {r.fund_id for r in reports if r.fund_id}
        if fund_ids:
            funds = db.query(Fund).filter(Fund.id.in_(fund_ids)).all()
            funds_map = {f.id: f for f in funds}

    docs_map: dict = {}
    if doc_source_ids:
        docs = db.query(Document).filter(Document.id.in_(doc_source_ids)).all()
        docs_map = {d.id: d for d in docs}

    items = []
    for t in tasks:
        extra = {}
        if t.task_type == "report":
            report = reports_map.get(t.source_id)
            fund = funds_map.get(report.fund_id) if report else None
            extra = {
                "fund_name": fund.name if fund else "",
                "report_type": report.report_type if report else "",
            }
        else:
            doc = docs_map.get(t.source_id)
            extra = {
                "fund_name": "",
                "report_type": doc.doc_type if doc else t.doc_type,
            }

        items.append({
            "id": str(t.id),
            "task_type": t.task_type,
            "source_id": str(t.source_id),
            "doc_type": t.doc_type,
            "title": t.title,
            "status": t.status,
            "audit_summary": t.audit_summary,
            "created_at": t.created_at.isoformat() if t.created_at else None,
            **extra,
        })

    return {
        "items": items,
        "total": total,
        "page": page,
        "page_size": page_size,
        "total_pages": (total + page_size - 1) // page_size,
    }


@router.get("/{task_id}", response_model=AuditTaskDetailResponse)
def get_audit_task(
    task_id: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """审核任务详情"""
    try:
        uid = UUID(task_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="无效的任务ID")

    task = db.query(AuditTask).filter(AuditTask.id == uid).first()
    if not task:
        raise HTTPException(status_code=404, detail="审核任务不存在")

    return {
        "id": str(task.id),
        "task_type": task.task_type,
        "source_id": str(task.source_id),
        "doc_type": task.doc_type,
        "title": task.title,
        "status": task.status,
        "file_url": task.file_url,
        "parsed_structure": task.parsed_structure,
        "audit_summary": task.audit_summary,
        "created_at": task.created_at.isoformat() if task.created_at else None,
    }


@router.get("/{task_id}/content")
def get_task_content(
    task_id: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """获取任务关联的内容"""
    try:
        uid = UUID(task_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="无效的任务ID")

    task = db.query(AuditTask).filter(AuditTask.id == uid).first()
    if not task:
        raise HTTPException(status_code=404, detail="审核任务不存在")

    if task.task_type == "report":
        report = db.query(Report).filter(Report.id == task.source_id).first()
        if not report:
            raise HTTPException(status_code=404, detail="关联报告不存在")
        return {"type": "report", "content": report.parsed_structure or {}}

    # Word 文档：尝试解析
    doc = db.query(Document).filter(Document.id == task.source_id).first()
    if doc:
        return {"type": "word_doc", "title": doc.title, "content": {}}

    return {"type": "unknown", "title": task.title, "content": {}}


@router.get("/{task_id}/issues", response_model=TaskIssuesResponse)
def get_task_issues(
    task_id: str,
    source: Optional[str] = Query(None),
    element_type: Optional[str] = Query(None),
    status: Optional[str] = Query(None),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """获取审核任务关联的问题列表"""
    try:
        uid = UUID(task_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="无效的任务ID")

    task = db.query(AuditTask).filter(AuditTask.id == uid).first()
    if not task:
        raise HTTPException(status_code=404, detail="审核任务不存在")

    q = db.query(AuditIssue).filter(AuditIssue.task_id == uid)
    if source:
        q = q.filter(AuditIssue.issue_source == source)
    if element_type:
        q = q.filter(AuditIssue.element_type == element_type)
    if status:
        q = q.filter(AuditIssue.status == status)

    issues = q.order_by(desc(AuditIssue.created_at)).all()
    return {
        "items": [
            {
                "id": str(i.id),
                "severity": i.severity,
                "section": i.section,
                "title": i.title,
                "description": i.description,
                "status": i.status,
                "issue_source": i.issue_source,
                "element_type": i.element_type,
                "highlight_pos": i.highlight_pos,
                "created_at": i.created_at.isoformat() if i.created_at else None,
            }
            for i in issues
        ],
        "total": len(issues),
    }
