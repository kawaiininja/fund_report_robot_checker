"""统计报表路由"""

from datetime import datetime, timedelta
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import case, func
from sqlalchemy.orm import Session

from ..core.database import get_db
from ..core.security import get_current_user
from ..models.models import Report, AuditIssue, AuditSession, Rule, User, Fund, SystemConfig
from ..schemas.analytics import (
    AnalyticsSummaryOut,
    CostSavingsOut,
    GrowthTimelineOut,
    HeatmapOut,
    IssueDistributionOut,
    RobotPerformanceOut,
    RulePerformanceOut,
    TrendOut,
)
from ..services.analytics_classification import compute_issue_distribution
from ..services.analytics_dates import (
    _add_workdays,
    _is_workday,
    _next_workday,
    _workdays_between,
    day_bucket,
    dialect_name,
    format_day_key,
)
from ..services.analytics_metrics import (
    compute_cost_savings,
    compute_robot_performance,
    compute_summary,
    compute_trend,
)

router = APIRouter()


def compute_disclosure_progress(now: datetime) -> int:
    """信披窗口进度（工作日口径）：已过工作日 / 窗口工作日 × 100，不在窗口内返回 0"""
    # 基金季报/半年报/年报的披露窗口（工作日）：
    # Q1季报: 4月1日起15个工作日; 半年报: 7月1日起60个工作日;
    # Q3季报: 10月1日起15个工作日; 年报: 1月1日起90个工作日
    disclosure_windows = [
        (1, 1, 90),   # 年报
        (4, 1, 15),   # Q1季报
        (7, 1, 60),   # 半年报
        (10, 1, 15),  # Q3季报
    ]
    today = now.date()
    for month, day, window_workdays in disclosure_windows:
        window_start = _next_workday(datetime(now.year, month, day).date())
        window_end = _add_workdays(window_start, window_workdays)
        if window_start <= today <= window_end:
            elapsed = _workdays_between(window_start, today)
            return min(100, round(elapsed / window_workdays * 100))
    return 0


@router.get("/analytics/dashboard")
async def dashboard(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """仪表盘聚合数据"""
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

    # 处理量趋势：最近 12 天每天审核完成数（按 AuditSession.completed_at）
    trend_data = []
    for i in range(11, -1, -1):
        day_start = today_start - timedelta(days=i)
        day_end = day_start + timedelta(days=1)
        count = db.query(AuditSession).filter(
            AuditSession.completed_at.isnot(None),
            AuditSession.completed_at >= day_start,
            AuditSession.completed_at < day_end,
        ).count()
        trend_data.append(count)

    # 信披窗口进度（工作日口径，见 compute_disclosure_progress）
    disclosure_progress = compute_disclosure_progress(now)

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


@router.get("/analytics/summary", response_model=AnalyticsSummaryOut)
async def summary(
    quarter: Optional[str] = Query(None, description="季度筛选，如 2026Q1"),
    period: Optional[str] = Query(None, description="时间窗，仅支持 today"),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """统计 KPI 摘要"""
    if period is not None and period != "today":
        raise HTTPException(status_code=400, detail="period 仅支持 today")
    if quarter and period:
        raise HTTPException(status_code=400, detail="period 与 quarter 不能同时使用")
    return compute_summary(db, quarter=quarter, period=period)


@router.get("/analytics/trend", response_model=TrendOut)
async def trend(
    days: int = Query(30, ge=7, le=365),
    quarter: Optional[str] = Query(None, description="季度筛选，如 2026Q1"),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """审核量趋势：每日总量 + 自动通过量"""
    return compute_trend(db, days=days, quarter=quarter)


@router.get("/analytics/issue-distribution", response_model=IssueDistributionOut)
async def issue_distribution(
    exclude_closed: bool = Query(True, description="是否排除已关闭/已忽略的问题"),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """问题类型分布：按严重度汇总 + 按类型 × severity 交叉分布"""
    return compute_issue_distribution(db, exclude_closed=exclude_closed)


@router.get("/analytics/rule-performance", response_model=RulePerformanceOut)
async def rule_performance(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """规则命中率"""
    rows = (
        db.query(
            Rule.id,
            Rule.code,
            Rule.name,
            func.count(AuditIssue.id).label("hits"),
        )
        .join(AuditIssue, AuditIssue.rule_id == Rule.id)
        .group_by(Rule.id, Rule.code, Rule.name)
        .order_by(func.count(AuditIssue.id).desc())
        .limit(20)
        .all()
    )

    result = [
        {
            "rule_id": str(r.id),
            "rule_code": r.code,
            "rule_name": r.name,
            "hits": r.hits,
        }
        for r in rows
    ]

    return {"top_rules": result}


@router.get("/analytics/heatmap", response_model=HeatmapOut)
async def heatmap(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """审核处理节奏热力图：7天×24小时矩阵"""
    from sqlalchemy import extract

    rows = (
        db.query(
            extract('dow', Report.created_at).label('dow'),  # 0=Sunday
            extract('hour', Report.created_at).label('hour'),
            func.count().label('count'),
        )
        .group_by('dow', 'hour')
        .all()
    )

    # 初始化 7×24 矩阵
    matrix = [[0] * 24 for _ in range(7)]
    for r in rows:
        # PostgreSQL dow: 0=Sunday → 转为 0=Monday
        dow = int(r.dow)
        hour = int(r.hour)
        # 转换：Sunday(0)→6, Monday(1)→0, ..., Saturday(6)→5
        mapped_dow = (dow - 1) % 7
        if 0 <= mapped_dow < 7 and 0 <= hour < 24:
            matrix[mapped_dow][hour] = r.count

    return {"matrix": matrix}


@router.get("/analytics/robot-performance", response_model=RobotPerformanceOut)
async def robot_performance(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """审文能力雷达 — 按 issue_source（审核通道）聚合各维度得分"""
    return compute_robot_performance(db)


@router.get("/analytics/cost-savings", response_model=CostSavingsOut)
async def cost_savings(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """成本节约测算 — 基于审核量与人工对比"""
    return compute_cost_savings(db)


@router.get("/analytics/growth-timeline", response_model=GrowthTimelineOut)
async def growth_timeline(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """审文成长时间线 — 基于 Rule 创建记录 + AuditLog 关键操作自动生成"""
    events: list[dict] = []

    # 1. 规则上线事件（按创建时间）
    rule_events = (
        db.query(Rule.code, Rule.name, Rule.category, Rule.created_at)
        .filter(Rule.enabled == True)
        .order_by(Rule.created_at.desc())
        .limit(20)
        .all()
    )
    for r in rule_events:
        if r.created_at:
            events.append({
                "date": r.created_at.strftime("%Y-%m"),
                "event": f"规则 {r.code} {r.name} 上线",
                "type": "update",
            })

    # 2. 里程碑事件（基于审核量阈值）
    total_reports = db.query(Report).count()
    milestones = [
        (10000, "累计审核 10,000+ 份"),
        (5000, "累计审核 5,000+ 份"),
        (1000, "累计审核 1,000+ 份"),
        (100, "累计审核 100+ 份"),
    ]
    # 找到首次达到每个里程碑的大致时间
    for threshold, label in milestones:
        if total_reports >= threshold:
            # 找到第 threshold 份报告的创建月份
            report = (
                db.query(Report.created_at)
                .order_by(Report.created_at)
                .offset(threshold - 1)
                .first()
            )
            if report and report[0]:
                events.append({
                    "date": report[0].strftime("%Y-%m"),
                    "event": label,
                    "type": "milestone",
                })

    # 3. 系统配置变更事件（SystemConfig 中标记的重要变更）
    config_events = db.query(SystemConfig).filter(
        SystemConfig.key.like("changelog_%")
    ).all()
    for c in config_events:
        events.append({
            "date": c.created_at.strftime("%Y-%m") if c.created_at else "",
            "event": c.description or c.value,
            "type": "update",
        })

    # 去重 & 按日期降序排列
    seen = set()
    unique_events = []
    for e in sorted(events, key=lambda x: x["date"], reverse=True):
        key = (e["date"], e["event"])
        if key not in seen:
            seen.add(key)
            unique_events.append(e)

    return {"events": unique_events[:20]}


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
    dialect = dialect_name(db)
    day_expr = day_bucket(AuditIssue.created_at, dialect).label("day")
    trend_q = (
        db.query(
            day_expr,
            func.count().label("total"),
            func.sum(
                case((AuditIssue.severity == "danger", 1), else_=0)
            ).label("danger"),
        )
        .join(Report, AuditIssue.report_id == Report.id)
        .join(Fund, Report.fund_id == Fund.id)
        .filter(AuditIssue.created_at >= trend_cutoff)
    )
    if fund_code:
        trend_q = trend_q.filter(Fund.code == fund_code)
    trend_rows = trend_q.group_by("day").order_by("day").all()

    trend = [
        {
            "date": format_day_key(r.day),
            "total": r.total,
            "danger": int(r.danger or 0),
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
