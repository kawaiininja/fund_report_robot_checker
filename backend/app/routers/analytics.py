"""统计报表路由"""

from datetime import datetime, timedelta
from typing import Optional

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func
from sqlalchemy.orm import Session

from ..core.database import get_db
from ..core.security import get_current_user
from ..models.models import Report, AuditIssue, AuditSession, Rule, User, Fund

router = APIRouter()


@router.get("/analytics/dashboard")
async def dashboard(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """仪表盘聚合数据"""
    from datetime import datetime, timedelta

    total_reports = db.query(Report).count()
    pending_reports = db.query(Report).filter(Report.status == "待审核").count()
    auditing_reports = db.query(Report).filter(Report.status == "审核中").count()
    pending_review_reports = db.query(Report).filter(Report.status == "待复核").count()
    completed_reports = db.query(Report).filter(
        Report.status.in_(["已完成", "审核完成"])
    ).count()
    total_issues = db.query(AuditIssue).count()
    danger_issues = db.query(AuditIssue).filter(AuditIssue.severity == "danger").count()
    warning_issues = db.query(AuditIssue).filter(AuditIssue.severity == "warning").count()
    info_issues = db.query(AuditIssue).filter(AuditIssue.severity == "info").count()

    # 待处理问题的 severity 分布
    pending_issues_total = db.query(AuditIssue).filter(AuditIssue.status == "待处理").count()
    pending_danger = db.query(AuditIssue).filter(AuditIssue.status == "待处理", AuditIssue.severity == "danger").count()
    pending_warning = db.query(AuditIssue).filter(AuditIssue.status == "待处理", AuditIssue.severity == "warning").count()
    pending_info = db.query(AuditIssue).filter(AuditIssue.status == "待处理", AuditIssue.severity == "info").count()

    # Delta 计算：与昨日对比
    now = datetime.now()
    today_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    yesterday_start = today_start - timedelta(days=1)

    # 待审核报告 delta：今日新增的待审核报告数
    reports_added_today = db.query(Report).filter(
        Report.created_at >= today_start,
        Report.status == "待审核",
    ).count()
    reports_added_yesterday = db.query(Report).filter(
        Report.created_at >= yesterday_start,
        Report.created_at < today_start,
        Report.status == "待审核",
    ).count()
    pending_reports_delta = reports_added_today - reports_added_yesterday

    # 今日已处理问题数
    issues_handled_today = db.query(AuditIssue).filter(
        AuditIssue.handled_at >= today_start,
    ).count()

    # 规则命中率环比：本周 vs 上周
    week_start = today_start - timedelta(days=now.weekday())
    last_week_start = week_start - timedelta(days=7)

    this_week_issues = db.query(AuditIssue).filter(AuditIssue.created_at >= week_start).count()
    this_week_danger = db.query(AuditIssue).filter(AuditIssue.created_at >= week_start, AuditIssue.severity == "danger").count()
    last_week_issues = db.query(AuditIssue).filter(AuditIssue.created_at >= last_week_start, AuditIssue.created_at < week_start).count()
    last_week_danger = db.query(AuditIssue).filter(AuditIssue.created_at >= last_week_start, AuditIssue.created_at < week_start, AuditIssue.severity == "danger").count()

    this_week_rate = round((1 - this_week_danger / this_week_issues) * 100, 1) if this_week_issues > 0 else 0
    last_week_rate = round((1 - last_week_danger / last_week_issues) * 100, 1) if last_week_issues > 0 else 0
    rule_hit_rate_delta = round(this_week_rate - last_week_rate, 1)

    # 处理量趋势：最近 12 天每天审核完成数
    trend_data = []
    for i in range(11, -1, -1):
        day_start = today_start - timedelta(days=i)
        day_end = day_start + timedelta(days=1)
        count = db.query(Report).filter(
            Report.status.in_(["已完成", "审核完成", "待复核"]),
            Report.created_at >= day_start,
            Report.created_at < day_end,
        ).count()
        trend_data.append(count)

    # 信披窗口进度计算
    # 基金季报/半年报/年报的披露窗口（工作日）：
    # Q1季报: 4月1日起15个工作日; Q2半年报: 7月1日起60个工作日（8月底）;
    # Q3季报: 10月1日起15个工作日; 年报: 次年1月1日起90个工作日（3月底）
    disclosure_windows = [
        (1, 1, 90),   # 年报：1月1日起90天窗口
        (4, 1, 22),   # Q1季报：4月1日起22天窗口
        (7, 1, 60),   # 半年报：7月1日起60天窗口
        (10, 1, 22),  # Q3季报：10月1日起22天窗口
    ]
    disclosure_progress = 0
    for month, day, window_days in disclosure_windows:
        window_start = now.replace(month=month, day=day, hour=0, minute=0, second=0, microsecond=0)
        window_end = window_start + timedelta(days=window_days)
        if window_start <= now <= window_end:
            elapsed = (now - window_start).days
            disclosure_progress = min(100, round(elapsed / window_days * 100))
            break
    # 如果不在任何窗口内，找到下一个窗口并显示 0
    if disclosure_progress == 0:
        for month, day, window_days in disclosure_windows:
            window_start = now.replace(month=month, day=day, hour=0, minute=0, second=0, microsecond=0)
            if window_start > now:
                remaining_days = (window_start - now).days
                disclosure_progress = 0
                break
        else:
            # 当前年所有窗口已过，下一个是明年1月
            disclosure_progress = 0

    from ..services.pipeline_metrics import compute_batch_pipeline

    pipeline = compute_batch_pipeline(db)

    return {
        "reports": {
            "total": total_reports,
            "pending": pending_reports,
            "auditing": auditing_reports,
            "pending_review": pending_review_reports,
            "completed": completed_reports,
        },
        "pipeline": pipeline,
        "issues": {"total": total_issues, "danger": danger_issues, "warning": warning_issues, "info": info_issues},
        "pending_issues": {"total": pending_issues_total, "danger": pending_danger, "warning": pending_warning, "info": pending_info},
        "deltas": {
            "pending_reports": pending_reports_delta,
            "issues_handled_today": issues_handled_today,
            "rule_hit_rate": rule_hit_rate_delta,
        },
        "throughput_trend": trend_data,
        "disclosure_progress": disclosure_progress,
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


@router.get("/analytics/validation-summary")
async def validation_summary(
    fund_code: Optional[str] = Query(None, description="基金代码筛选"),
    date_from: Optional[str] = Query(None, description="起始日期 YYYY-MM-DD"),
    date_to: Optional[str] = Query(None, description="截止日期 YYYY-MM-DD"),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """校验结果汇总 — 按基金/日期范围聚合审核问题统计

    返回: 总数、按严重度/来源/规则分类的分布、日趋势
    """
    # 基础查询：AuditIssue JOIN Report JOIN Fund
    base_q = db.query(AuditIssue).join(Report, AuditIssue.report_id == Report.id).join(Fund, Report.fund_id == Fund.id)

    # 筛选条件
    if fund_code:
        base_q = base_q.filter(Fund.code == fund_code)
    if date_from:
        try:
            df = datetime.strptime(date_from, "%Y-%m-%d")
            base_q = base_q.filter(Report.created_at >= df)
        except ValueError:
            pass
    if date_to:
        try:
            dt = datetime.strptime(date_to, "%Y-%m-%d") + timedelta(days=1)
            base_q = base_q.filter(Report.created_at < dt)
        except ValueError:
            pass

    # 总数统计
    total = base_q.count()

    # 按严重度分布
    severity_rows = base_q.with_entities(AuditIssue.severity, func.count().label("count")).group_by(AuditIssue.severity).all()
    by_severity = {r.severity: r.count for r in severity_rows}

    # 按来源分布 (issue_source)
    source_rows = base_q.with_entities(AuditIssue.issue_source, func.count().label("count")).group_by(AuditIssue.issue_source).all()
    by_source = {}
    for r in source_rows:
        key = r.issue_source or "unspecified"
        by_source[key] = r.count

    # 按规则分类分布
    category_rows = (
        base_q
        .with_entities(Rule.category, func.count().label("count"))
        .outerjoin(Rule, AuditIssue.rule_id == Rule.id)
        .group_by(Rule.category)
        .all()
    )
    by_rule_category = {}
    for r in category_rows:
        key = r.category or "unspecified"
        by_rule_category[key] = r.count

    # 日趋势（最近 30 天）
    today = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
    trend_cutoff = today - timedelta(days=30)
    trend_rows = (
        db.query(
            func.date_trunc("day", AuditIssue.created_at).label("day"),
            func.count().label("total"),
            func.count().filter(AuditIssue.severity == "danger").label("danger"),
        )
        .join(Report, AuditIssue.report_id == Report.id)
        .join(Fund, Report.fund_id == Fund.id)
        .filter(AuditIssue.created_at >= trend_cutoff)
    )
    if fund_code:
        trend_rows = trend_rows.filter(Fund.code == fund_code)
    trend_rows = trend_rows.group_by("day").order_by("day").all()

    trend = [
        {
            "date": str(r.day),
            "total": r.total,
            "danger": r.danger,
        }
        for r in trend_rows
    ]

    # 按状态统计
    status_rows = base_q.with_entities(AuditIssue.status, func.count().label("count")).group_by(AuditIssue.status).all()
    by_status = {r.status: r.count for r in status_rows}

    return {
        "total": total,
        "by_severity": by_severity,
        "by_source": by_source,
        "by_rule_category": by_rule_category,
        "by_status": by_status,
        "trend": trend,
    }
