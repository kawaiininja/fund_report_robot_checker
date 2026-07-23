"""Analytics 指标计算（summary / trend / cost_savings / robot_performance）"""

from datetime import datetime, timedelta

from sqlalchemy import func
from sqlalchemy.orm import Session

from ..models.models import AuditIssue, AuditSession, Report, Rule
from .analytics_dates import day_bucket, dialect_name, format_day_key

MANUAL_HOURS_PER_REPORT = 1.54
HOURLY_RATE = 550

# 雷达维度：各维度 category 互不重叠（命中率越低分越高，下限 50）
ROBOT_DIMENSIONS = [
    {"label": "多源比对", "categories": ["cross_source"]},
    {"label": "文档内", "categories": ["in_document", "internal"]},
    {"label": "跨期", "categories": ["cross_period", "period_comparison"]},
    {"label": "跨文档", "categories": ["cross_document"]},
    {"label": "文字合规", "categories": ["text_compliance", "compliance"]},
    {"label": "表述匹配", "categories": ["expression_match", "text_match"]},
]


def parse_quarter(quarter: str | None) -> tuple[datetime | None, datetime | None]:
    """将季度字符串（如 2026Q1）转换为 (start, end) 日期范围"""
    if not quarter:
        return None, None
    try:
        year = int(quarter[:4])
        q = int(quarter[-1])
        if q < 1 or q > 4:
            return None, None
        start_month = (q - 1) * 3 + 1
        end_month = start_month + 3
        start = datetime(year, start_month, 1)
        if end_month > 12:
            end = datetime(year + 1, 1, 1)
        else:
            end = datetime(year, end_month, 1)
        return start, end
    except (ValueError, IndexError):
        return None, None


def period_bounds(
    quarter: str | None,
    now: datetime | None = None,
    *,
    period: str | None = None,
) -> tuple[datetime, datetime, int, datetime | None]:
    """返回 (period_start, period_end, period_days, quarter_start_or_none)

    period="today"：今日 00:00 → now，period_days 固定为 1。
    quarter 与 period 的互斥由路由层校验；本函数若同时收到二者，优先 quarter。
    """
    now = now or datetime.now()
    today_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    q_start, q_end = parse_quarter(quarter)
    if q_start and q_end:
        period_start, period_end = q_start, q_end
        period_days = (period_end - period_start).days or 1
        return period_start, period_end, period_days, q_start
    if period == "today":
        return today_start, now, 1, None
    period_start = today_start - timedelta(days=30)
    period_end = now
    period_days = (period_end - period_start).days or 30
    return period_start, period_end, period_days, None


def compute_summary(
    db: Session,
    quarter: str | None = None,
    period: str | None = None,
) -> dict:
    """统计 KPI 摘要（含自动通过率、平均审核用时、人工确认率、环比 delta）"""
    now = datetime.now()
    period_start, period_end, period_days, _ = period_bounds(
        quarter, now, period=period
    )

    total_issues = db.query(AuditIssue).count()
    total_reports = db.query(Report).count()
    total_rules = db.query(Rule).filter(Rule.enabled == True).count()
    danger_issues = db.query(AuditIssue).filter(AuditIssue.severity == "danger").count()
    danger_count = danger_issues
    danger_rate = round(danger_issues / total_issues, 4) if total_issues > 0 else 0.0

    period_reports = db.query(Report).filter(
        Report.created_at >= period_start,
        Report.created_at < period_end,
    ).count()
    period_issues = db.query(AuditIssue).filter(
        AuditIssue.created_at >= period_start,
        AuditIssue.created_at < period_end,
    ).count()
    period_danger_count = db.query(AuditIssue).filter(
        AuditIssue.severity == "danger",
        AuditIssue.created_at >= period_start,
        AuditIssue.created_at < period_end,
    ).count()
    period_danger_handled = db.query(AuditIssue).filter(
        AuditIssue.severity == "danger",
        AuditIssue.handled_at.isnot(None),
        AuditIssue.created_at >= period_start,
        AuditIssue.created_at < period_end,
    ).count()

    reports_with_issues = (
        db.query(Report.id)
        .join(AuditIssue, AuditIssue.report_id == Report.id)
        .filter(Report.created_at >= period_start, Report.created_at < period_end)
        .distinct()
        .count()
    )
    auto_pass_rate = round(
        (period_reports - reports_with_issues) / period_reports * 100, 1
    ) if period_reports > 0 else 0.0

    completed_sessions = db.query(AuditSession).filter(
        AuditSession.completed_at.isnot(None),
        AuditSession.started_at >= period_start,
        AuditSession.started_at < period_end,
    ).all()
    if completed_sessions:
        total_seconds = sum(
            (s.completed_at - s.started_at).total_seconds()
            for s in completed_sessions
            if s.completed_at and s.started_at
        )
        avg_seconds = total_seconds / len(completed_sessions)
        avg_duration = f"{int(avg_seconds // 60)}:{int(avg_seconds % 60):02d}"
        avg_duration_seconds = avg_seconds
    else:
        avg_duration = "0:00"
        avg_duration_seconds = 0

    handled_issues = db.query(AuditIssue).filter(
        AuditIssue.handled_at.isnot(None),
        AuditIssue.created_at >= period_start,
        AuditIssue.created_at < period_end,
    ).count()
    confirmed_issues = db.query(AuditIssue).filter(
        AuditIssue.handled_at.isnot(None),
        AuditIssue.status == "已确认",
        AuditIssue.created_at >= period_start,
        AuditIssue.created_at < period_end,
    ).count()
    human_machine_confirm_rate = round(
        confirmed_issues / handled_issues * 100, 1
    ) if handled_issues > 0 else 0.0

    saved_hours = round(period_reports * 1.54)

    prev_period_start = period_start - timedelta(days=period_days)
    prev_reports = db.query(Report).filter(
        Report.created_at >= prev_period_start,
        Report.created_at < period_start,
    ).count()
    this_period_reports = period_reports
    reports_delta = round(
        (this_period_reports - prev_reports) / prev_reports * 100, 1
    ) if prev_reports > 0 else 0.0

    prev_with_issues = (
        db.query(Report.id)
        .join(AuditIssue, AuditIssue.report_id == Report.id)
        .filter(Report.created_at >= prev_period_start, Report.created_at < period_start)
        .distinct()
        .count()
    )
    prev_total = db.query(Report).filter(
        Report.created_at >= prev_period_start,
        Report.created_at < period_start,
    ).count()
    prev_auto_pass = round(
        (prev_total - prev_with_issues) / prev_total * 100, 1
    ) if prev_total > 0 else 0.0
    auto_pass_delta_pp = round(auto_pass_rate - prev_auto_pass, 1)

    prev_sessions = db.query(AuditSession).filter(
        AuditSession.completed_at.isnot(None),
        AuditSession.started_at >= prev_period_start,
        AuditSession.started_at < period_start,
    ).all()
    if prev_sessions:
        prev_total_sec = sum(
            (s.completed_at - s.started_at).total_seconds()
            for s in prev_sessions
            if s.completed_at and s.started_at
        )
        prev_avg_sec = prev_total_sec / len(prev_sessions)
    else:
        prev_avg_sec = 0
    duration_delta_sec = round(prev_avg_sec - avg_duration_seconds) if avg_duration_seconds > 0 else 0

    prev_handled = db.query(AuditIssue).filter(
        AuditIssue.handled_at.isnot(None),
        AuditIssue.created_at >= prev_period_start,
        AuditIssue.created_at < period_start,
    ).count()
    prev_confirmed = db.query(AuditIssue).filter(
        AuditIssue.handled_at.isnot(None),
        AuditIssue.status == "已确认",
        AuditIssue.created_at >= prev_period_start,
        AuditIssue.created_at < period_start,
    ).count()
    prev_agree = round(prev_confirmed / prev_handled * 100, 1) if prev_handled > 0 else 0.0
    agree_delta_pp = round(human_machine_confirm_rate - prev_agree, 1)

    intercept_rate = round(
        period_danger_handled / period_danger_count * 100, 1
    ) if period_danger_count > 0 else 0.0

    duration_score = max(0, 20 - (avg_duration_seconds / 600 * 20)) if avg_duration_seconds > 0 else 20
    perf_score = (
        (auto_pass_rate / 100 * 30)
        + (human_machine_confirm_rate / 100 * 25)
        + (intercept_rate / 100 * 25)
        + duration_score
    )
    if perf_score >= 90:
        perf_rating = "S"
    elif perf_score >= 80:
        perf_rating = "A+"
    elif perf_score >= 70:
        perf_rating = "A"
    elif perf_score >= 60:
        perf_rating = "B"
    else:
        perf_rating = "C"

    analyst_equiv = round(saved_hours / (period_days * 8), 1) if saved_hours > 0 else 0

    return {
        "total_reports": total_reports,
        "total_issues": total_issues,
        "total_rules": total_rules,
        "period_reports": period_reports,
        "period_issues": period_issues,
        "period_danger_count": period_danger_count,
        "period_danger_handled": period_danger_handled,
        "danger_rate": danger_rate,
        "danger_count": danger_count,
        "auto_pass_rate": auto_pass_rate,
        "avg_duration": avg_duration,
        "human_machine_confirm_rate": human_machine_confirm_rate,
        "human_machine_agree": human_machine_confirm_rate,
        "saved_hours": saved_hours,
        "intercept_rate": intercept_rate,
        "perf_rating": perf_rating,
        "analyst_equiv": analyst_equiv,
        "deltas": {
            "reports_delta_pct": reports_delta,
            "auto_pass_delta_pp": auto_pass_delta_pp,
            "duration_delta_sec": duration_delta_sec,
            "agree_delta_pp": agree_delta_pp,
        },
    }


def compute_trend(db: Session, days: int = 30, quarter: str | None = None) -> dict:
    """审核量趋势：每日总量 + 自动通过量"""
    q_start, q_end = parse_quarter(quarter)
    if q_start and q_end:
        cutoff, end = q_start, q_end
    else:
        cutoff = datetime.now() - timedelta(days=days)
        end = datetime.now()

    dialect = dialect_name(db)
    day_expr = day_bucket(Report.created_at, dialect).label("day")

    rows = (
        db.query(
            day_expr,
            func.count().label("count"),
        )
        .filter(Report.created_at >= cutoff, Report.created_at < end)
        .group_by("day")
        .order_by("day")
        .all()
    )

    issue_report_rows = (
        db.query(
            day_expr,
            func.count(func.distinct(Report.id)).label("count"),
        )
        .join(AuditIssue, AuditIssue.report_id == Report.id)
        .filter(Report.created_at >= cutoff, Report.created_at < end)
        .group_by("day")
        .order_by("day")
        .all()
    )
    issue_report_map = {format_day_key(r.day): r.count for r in issue_report_rows}

    data = []
    for r in rows:
        day_key = format_day_key(r.day)
        total = r.count
        auto_pass = max(0, total - issue_report_map.get(day_key, 0))
        data.append({"date": day_key, "count": total, "auto_pass": auto_pass})

    return {
        "days": None if q_start else days,
        "period": "quarter" if q_start else "days",
        "data": data,
    }


def compute_cost_savings(db: Session) -> dict:
    """成本节约测算 — 基于审核量与人工对比"""
    total_reports = db.query(Report).count()
    saved_hours = round(total_reports * MANUAL_HOURS_PER_REPORT)
    saved_amount_wan = round(saved_hours * HOURLY_RATE / 10000, 1)

    now = datetime.now()
    period_start = now - timedelta(days=30)
    completed_sessions = db.query(AuditSession).filter(
        AuditSession.completed_at.isnot(None),
        AuditSession.started_at >= period_start,
    ).all()
    if completed_sessions:
        avg_machine_seconds = sum(
            (s.completed_at - s.started_at).total_seconds()
            for s in completed_sessions
            if s.completed_at and s.started_at
        ) / len(completed_sessions)
        avg_machine_minutes = avg_machine_seconds / 60
        speedup_pct = round((1 - avg_machine_minutes / (MANUAL_HOURS_PER_REPORT * 60)) * 100)
    else:
        speedup_pct = 0

    total_issues = db.query(AuditIssue).count() or 1
    danger_issues = db.query(AuditIssue).filter(AuditIssue.severity == "danger").count()
    non_danger_ratio_pct = round((1 - danger_issues / total_issues) * 100) if total_issues > 0 else 0

    return {
        "saved_hours": saved_hours,
        "saved_amount_wan": saved_amount_wan,
        "speedup_pct": speedup_pct,
        "non_danger_ratio_pct": non_danger_ratio_pct,
        "return_reduction_pct": non_danger_ratio_pct,
        "hourly_rate": HOURLY_RATE,
        "manual_hours_per_report": MANUAL_HOURS_PER_REPORT,
    }


def compute_robot_performance(db: Session) -> dict:
    """审文能力雷达 — 命中率越低分越高，下限 50"""
    total_issues = db.query(AuditIssue).count() or 1
    result = []
    for dim in ROBOT_DIMENSIONS:
        hits = (
            db.query(func.count(AuditIssue.id))
            .join(Rule, AuditIssue.rule_id == Rule.id)
            .filter(Rule.category.in_(dim["categories"]))
            .scalar()
        ) or 0
        hit_rate = hits / total_issues
        score = max(50, round(100 - hit_rate * 500))
        result.append({"label": dim["label"], "value": score})
    return {"dimensions": result}
