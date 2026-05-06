"""统计报表路由"""

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func
from sqlalchemy.orm import Session

from ..core.database import get_db
from ..core.security import get_current_user
from ..models.models import Report, AuditIssue, AuditSession, Rule, User

router = APIRouter()


@router.get("/analytics/dashboard")
async def dashboard(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """仪表盘聚合数据"""
    total_reports = db.query(Report).count()
    pending_reports = db.query(Report).filter(Report.status == "待审核").count()
    auditing_reports = db.query(Report).filter(Report.status == "审核中").count()
    completed_reports = db.query(Report).filter(Report.status == "审核完成").count()
    total_issues = db.query(AuditIssue).count()
    danger_issues = db.query(AuditIssue).filter(AuditIssue.severity == "danger").count()

    return {
        "reports": {"total": total_reports, "pending": pending_reports, "auditing": auditing_reports, "completed": completed_reports},
        "issues": {"total": total_issues, "danger": danger_issues},
        "sessions": db.query(AuditSession).count(),
    }


@router.get("/analytics/summary")
async def summary(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """统计 KPI 摘要"""
    total_issues = db.query(AuditIssue).count()
    total_reports = db.query(Report).count()
    total_rules = db.query(Rule).filter(Rule.enabled == True).count()
    danger_issues = db.query(AuditIssue).filter(AuditIssue.severity == "danger").count()
    danger_rate = round(danger_issues / total_issues, 4) if total_issues > 0 else 0.0

    return {
        "total_reports": total_reports,
        "total_issues": total_issues,
        "total_rules": total_rules,
        "danger_rate": danger_rate,
    }


@router.get("/analytics/trend")
async def trend(
    days: int = Query(30, ge=7, le=365),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """审核量趋势"""
    from datetime import timedelta

    cutoff = func.now() - timedelta(days=days)
    rows = (
        db.query(
            func.date_trunc("day", Report.created_at).label("day"),
            func.count().label("count"),
        )
        .filter(Report.created_at >= cutoff)
        .group_by("day")
        .order_by("day")
        .all()
    )
    return {"days": days, "data": [{"date": str(r.day), "count": r.count} for r in rows]}


@router.get("/analytics/issue-distribution")
async def issue_distribution(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """问题类型分布"""
    rows = (
        db.query(AuditIssue.severity, func.count().label("count"))
        .group_by(AuditIssue.severity)
        .all()
    )
    return {"distribution": {r.severity: r.count for r in rows}}


@router.get("/analytics/rule-performance")
async def rule_performance(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """规则命中率"""
    rows = (
        db.query(AuditIssue.rule_id, func.count().label("hits"))
        .filter(AuditIssue.rule_id.isnot(None))
        .group_by(AuditIssue.rule_id)
        .order_by(func.count().desc())
        .limit(20)
        .all()
    )

    # 补充规则名称
    result = []
    for r in rows:
        rule = db.query(Rule).filter(Rule.id == r.rule_id).first()
        result.append({
            "rule_id": str(r.rule_id),
            "rule_code": rule.code if rule else "",
            "rule_name": rule.name if rule else "",
            "hits": r.hits,
        })

    return {"top_rules": result}


@router.get("/analytics/robot-performance")
async def robot_performance(
    current_user: User = Depends(get_current_user),
):
    """审文能力雷达 — 需 LLM 日志，阶段二完善"""
    return {"message": "robot performance - Phase 2"}


@router.get("/analytics/cost-savings")
async def cost_savings(
    current_user: User = Depends(get_current_user),
):
    """成本节约测算 — 阶段二完善"""
    return {"message": "cost savings - Phase 2"}


@router.get("/analytics/growth-timeline")
async def growth_timeline(
    current_user: User = Depends(get_current_user),
):
    """审文成长时间线 — 阶段二完善"""
    return {"message": "growth timeline - Phase 2"}
