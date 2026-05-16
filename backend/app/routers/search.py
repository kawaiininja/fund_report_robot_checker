"""
全局搜索路由
跨实体搜索：基金、报告、问题、文档
"""

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session
from sqlalchemy import or_

from ..core.database import get_db
from ..core.security import get_current_user
from ..models.models import Fund, Report, AuditIssue, Document
from ..schemas.search import SearchResponse
from ..models.models import User

router = APIRouter()


def _escape_like(s: str) -> str:
    """转义 LIKE 通配符"""
    return s.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


@router.get("", response_model=SearchResponse)
def global_search(
    q: str = Query(..., min_length=1, description="搜索关键词"),
    limit: int = Query(10, ge=1, le=50),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """全局搜索：基金、报告、问题、文档"""
    keyword = f"%{_escape_like(q)}%"
    esc = "\\\\"

    results: dict = {
        "funds": [],
        "reports": [],
        "issues": [],
        "documents": [],
    }

    # 搜索基金
    funds = (
        db.query(Fund)
        .filter(or_(Fund.code.ilike(keyword, escape=esc), Fund.name.ilike(keyword, escape=esc)))
        .limit(limit)
        .all()
    )
    for f in funds:
        results["funds"].append({
            "id": str(f.id),
            "title": f"{f.code} {f.name}",
            "subtitle": f"{f.type or '未知类型'} · {f.manager or '未知管理人'}",
            "type": "fund",
            "code": f.code,
        })

    # 搜索报告
    reports = (
        db.query(Report)
        .join(Fund, Report.fund_id == Fund.id)
        .filter(
            or_(
                Fund.name.ilike(keyword, escape=esc),
                Fund.code.ilike(keyword, escape=esc),
                Report.report_type.ilike(keyword, escape=esc),
            )
        )
        .limit(limit)
        .all()
    )
    fund_ids_for_reports = {r.fund_id for r in reports if r.fund_id}
    funds_map_reports = (
        {f.id: f for f in db.query(Fund).filter(Fund.id.in_(fund_ids_for_reports)).all()}
        if fund_ids_for_reports else {}
    )
    for r in reports:
        fund = funds_map_reports.get(r.fund_id) if r.fund_id else None
        results["reports"].append({
            "id": str(r.id),
            "title": f"{fund.name if fund else '未知基金'} · {r.report_type}",
            "subtitle": f"{r.period_end or '未知报告期'} · {r.status}",
            "type": "report",
            "fund_id": str(r.fund_id) if r.fund_id else None,
        })

    # 搜索问题
    issues = (
        db.query(AuditIssue)
        .filter(
            or_(
                AuditIssue.title.ilike(keyword, escape=esc),
                AuditIssue.description.ilike(keyword, escape=esc),
                AuditIssue.section.ilike(keyword, escape=esc),
            )
        )
        .limit(limit)
        .all()
    )
    for i in issues:
        results["issues"].append({
            "id": str(i.id),
            "title": i.title,
            "subtitle": f"{i.section or '未知章节'} · {i.status}",
            "type": "issue",
            "report_id": str(i.report_id) if i.report_id else None,
            "severity": i.severity,
        })

    # 搜索文档
    docs = (
        db.query(Document)
        .filter(
            or_(
                Document.title.ilike(keyword, escape=esc),
                Document.doc_type.ilike(keyword, escape=esc),
            )
        )
        .limit(limit)
        .all()
    )
    for d in docs:
        results["documents"].append({
            "id": str(d.id),
            "title": d.title,
            "subtitle": f"{d.doc_type} · {d.status}",
            "type": "document",
            "doc_type": d.doc_type,
        })

    total = sum(len(v) for v in results.values())
    return {"query": q, "total": total, "results": results}
