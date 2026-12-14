"""机器人数据通道：近 N 个工作日审核质量指标计算

口径镜像 compute_summary，仅统计窗口不同；数字由本模块确定性计算，
LLM 仅负责把结果组织为自然语言，不参与计算。

Phase 1b Task 5：新增可选 `user`。传入时按基金白名单收敛
（AuditSession join Report 后套 `filter_reports_query`；问题查询套
`filter_issues_query`），未传时保持原全局口径（既有调用方不回归）。
"""

from datetime import datetime, timedelta

from sqlalchemy.orm import Session

from ..core.data_access import filter_issues_query, filter_reports_query
from ..models.models import AuditIssue, AuditSession, Report, User
from .analytics_dates import _is_workday


def recent_workday_window(now: datetime, n: int = 3) -> tuple[datetime, datetime, list]:
    """从今天起向前收集 n 个工作日（今天非工作日则跳过）。

    返回 (窗口起始日 00:00, now, 工作日期列表[升序])。
    例：周三 → {周一、周二、周三}；周一 → {上周四、上周五、周一}。
    """
    days = []
    d = now.date()
    while len(days) < n:
        if _is_workday(d):
            days.append(d)
        d = d - timedelta(days=1)
    days.reverse()
    start = datetime.combine(days[0], datetime.min.time())
    return start, now, days


def compute_recent_audit_quality(
    db: Session,
    workdays: int = 3,
    now: datetime | None = None,
    user: User | None = None,
) -> dict:
    """近 N 个工作日审核质量：审核量、严重度分布、自动通过率、人机一致率、危险问题处理率

    `user is not None` 时底层仍只查询 AuditSession 与 AuditIssue（不查询 Report
    根对象）：AuditSession 查询先 join Report 再套 `filter_reports_query`，
    问题查询套 `filter_issues_query`，白名单收缩在每次调用实时生效。
    """
    now = now or datetime.now()
    window_start, window_end, days = recent_workday_window(now, workdays)

    # 窗口内完成的审核会话去重报告数（user 场景先 join Report 再按基金白名单过滤）
    session_q = db.query(AuditSession.report_id).filter(
        AuditSession.completed_at.isnot(None),
        AuditSession.completed_at >= window_start,
        AuditSession.completed_at <= window_end,
    )
    if user is not None:
        session_q = session_q.join(Report, AuditSession.report_id == Report.id)
        session_q = filter_reports_query(session_q, user)
    audited_report_ids = [r[0] for r in session_q.distinct().all()]
    reports_audited = len(audited_report_ids)

    # 窗口内创建的问题按严重度计数
    issue_q = db.query(AuditIssue).filter(
        AuditIssue.created_at >= window_start,
        AuditIssue.created_at <= window_end,
    )
    if user is not None:
        issue_q = filter_issues_query(issue_q, user)
    issues_total = issue_q.count()
    danger = issue_q.filter(AuditIssue.severity == "danger").count()
    warning = issue_q.filter(AuditIssue.severity == "warning").count()
    info = issue_q.filter(AuditIssue.severity == "info").count()
    danger_rate = round(danger / issues_total, 4) if issues_total > 0 else 0.0

    # 自动通过率：被审报告中无任何问题的占比
    if reports_audited > 0:
        reports_with_issues = (
            db.query(AuditIssue.report_id)
            .filter(AuditIssue.report_id.in_(audited_report_ids))
            .distinct()
            .count()
        )
        auto_pass_rate = round(
            (reports_audited - reports_with_issues) / reports_audited * 100, 1
        )
    else:
        auto_pass_rate = 0.0

    # 人机一致率：已处理问题中人工确认（已确认）的占比
    handled = issue_q.filter(AuditIssue.handled_at.isnot(None)).count()
    confirmed = issue_q.filter(
        AuditIssue.handled_at.isnot(None),
        AuditIssue.status == "已确认",
    ).count()
    human_machine_confirm_rate = round(confirmed / handled * 100, 1) if handled > 0 else 0.0

    # 危险问题处理率：danger 问题中已处理的占比（intercept_rate 口径）
    danger_handled = issue_q.filter(
        AuditIssue.severity == "danger",
        AuditIssue.handled_at.isnot(None),
    ).count()
    danger_handled_rate = round(danger_handled / danger * 100, 1) if danger > 0 else 0.0

    return {
        "window": {
            "start": days[0].isoformat(),
            "end": days[-1].isoformat(),
            "workdays": [d.isoformat() for d in days],
        },
        "reports_audited": reports_audited,
        "issues": {
            "total": issues_total,
            "danger": danger,
            "warning": warning,
            "info": info,
            "danger_rate": danger_rate,
        },
        "auto_pass_rate": auto_pass_rate,
        "human_machine_confirm_rate": human_machine_confirm_rate,
        "danger_handled_rate": danger_handled_rate,
    }
