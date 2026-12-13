"""问题路由"""

import asyncio
import csv
import io
import logging
from datetime import datetime, timezone
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel as _PydBaseModel
from sqlalchemy.orm import Session, joinedload

from ..core.config import settings
from ..core.database import get_db
from ..core.data_access import filter_issues_query, require_report_access
from ..core.security import get_current_user, require_role
from ..models.models import AuditIssue, Report, Fund, User
from ..schemas.issue import IssueOut, IssueListOut, IssueStatusUpdate, IssueStatusResult
from ..services import memory_service
from ..services.audit_logger import log_action

logger = logging.getLogger(__name__)

router = APIRouter()


_issue_to_out = IssueOut.from_orm_issue

# ---- Issue 状态机定义 ----

# 合法状态值
VALID_STATUSES = frozenset({"待处理", "已消除", "已确认", "已驳回", "已忽略", "已修订", "已关闭"})

# 合法的状态转换矩阵: from_status → set(to_status)
# 未在此表中列出的 from_status 表示不允许任何转换（终态）
STATUS_TRANSITIONS: dict[str, frozenset[str]] = {
    "待处理": frozenset({"已确认", "已驳回", "已忽略"}),
    "已消除": frozenset({"已确认"}),       # 系统自动标记的可被人工恢复
    "已确认": frozenset({"已修订", "已忽略", "已关闭"}),
    "已驳回": frozenset({"已确认"}),       # 驳回后需重新确认
    "已忽略": frozenset({"已确认"}),       # 忽略后可重新确认
    "已修订": frozenset({"已关闭", "已确认"}),
}


def validate_status_transition(from_status: str, to_status: str) -> str | None:
    """校验状态转换是否合法。返回错误信息，合法时返回 None"""
    if to_status not in VALID_STATUSES:
        return f"无效状态: {to_status}，合法值: {sorted(VALID_STATUSES)}"
    allowed = STATUS_TRANSITIONS.get(from_status)
    if allowed is None:
        return f"当前状态「{from_status}」不允许变更"
    if to_status not in allowed:
        return f"不允许从「{from_status}」转换到「{to_status}」，允许的目标状态: {sorted(allowed)}"
    return None


@router.get("/issues", response_model=IssueListOut)
async def list_issues(
    report_id: str | None = None,
    severity: str | None = None,
    status: str | None = None,
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=100),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """获取问题列表（支持筛选和分页）"""
    query = db.query(AuditIssue)
    if report_id:
        require_report_access(db, current_user, report_id)
        query = query.filter(AuditIssue.report_id == report_id)
    if severity:
        query = query.filter(AuditIssue.severity == severity)
    if status:
        query = query.filter(AuditIssue.status == status)
    query = filter_issues_query(query, current_user)

    total = query.count()
    items = query.order_by(AuditIssue.created_at.desc()).offset((page - 1) * page_size).limit(page_size).all()

    return IssueListOut(
        total=total,
        page=page,
        page_size=page_size,
        items=[_issue_to_out(item) for item in items],
    )


# ---- Issues 导出（须在 /issues/{issue_id} 之前注册，避免 "export" 被当作 issue_id） ----

def _issues_csv_stream(query, report_map: dict | None = None):
    """生成问题列表 CSV 流（UTF-8 with BOM，Excel 可直接打开）"""
    buf = io.StringIO()
    buf.write("\ufeff")
    writer = csv.writer(buf)
    writer.writerow([
        "问题 ID", "报告 ID", "基金代码", "基金名称", "报告类型",
        "严重等级", "章节", "章节标题", "问题标题", "问题描述",
        "差异值", "AI 建议", "处理状态", "处理人", "处理时间", "创建时间",
    ])
    yield buf.getvalue().encode("utf-8")
    buf.seek(0)
    buf.truncate(0)

    for item in query.yield_per(1000):
        report_info = report_map.get(str(item.report_id), {}) if report_map else {}
        writer.writerow([
            str(item.id),
            str(item.report_id),
            report_info.get("fund_code", ""),
            report_info.get("fund_name", ""),
            report_info.get("report_type", ""),
            item.severity,
            item.section or "",
            item.section_title or "",
            item.title,
            (item.description or "")[:500],
            item.diff_value or "",
            (item.ai_suggestion or "")[:500],
            item.status,
            str(item.handler) if item.handler else "",
            item.handled_at.isoformat() if item.handled_at else "",
            item.created_at.isoformat() if item.created_at else "",
        ])
        yield buf.getvalue().encode("utf-8")
        buf.seek(0)
        buf.truncate(0)


@router.get("/issues/export")
async def export_issues(
    report_id: str | None = None,
    severity: str | None = None,
    status: str | None = None,
    format: str = Query("csv", pattern="^(csv|xlsx)$"),
    limit: int = Query(10000, ge=1, le=50000, description="单次导出最大条数（默认 10000，上限 50000）"),
    offset: int = Query(0, ge=0, description="偏移量，用于分页导出"),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """导出问题列表（CSV，支持分页参数）"""
    query = db.query(AuditIssue)
    if report_id:
        require_report_access(db, current_user, report_id)
        query = query.filter(AuditIssue.report_id == report_id)
    if severity:
        query = query.filter(AuditIssue.severity == severity)
    if status:
        query = query.filter(AuditIssue.status == status)
    query = filter_issues_query(query, current_user)

    query = query.order_by(AuditIssue.created_at.desc()).offset(offset).limit(limit)

    # 预加载关联的报告/基金信息
    report_ids = [str(r[0]) for r in query.with_entities(AuditIssue.report_id).distinct()]
    report_map = {}
    if report_ids:
        from uuid import UUID as _UUID
        reports = db.query(Report).options(joinedload(Report.fund)).filter(
            Report.id.in_([_UUID(rid) for rid in report_ids])
        ).all()
        for r in reports:
            report_map[str(r.id)] = {
                "fund_code": r.fund.code if r.fund else "",
                "fund_name": r.fund.name if r.fund else "",
                "report_type": r.report_type,
            }

    fname = f"issues_{datetime.now().strftime('%Y%m%d_%H%M%S')}.csv"
    return StreamingResponse(
        _issues_csv_stream(query, report_map),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f"attachment; filename={fname}"},
    )


class _BatchIssueExportIn(_PydBaseModel):
    ids: list[str] | None = None
    format: str | None = "csv"
    limit: int = 10000
    offset: int = 0


@router.post("/issues/batch-export")
async def batch_export_issues(
    body: _BatchIssueExportIn,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """批量导出选中的问题"""
    from uuid import UUID as _UUID

    # 参数校验
    limit = max(1, min(body.limit, 50000))
    offset = max(0, body.offset)

    query = db.query(AuditIssue)
    if body.ids:
        query = query.filter(AuditIssue.id.in_([_UUID(i) for i in body.ids]))
    query = filter_issues_query(query, current_user)

    query = query.order_by(AuditIssue.created_at.desc()).offset(offset).limit(limit)

    # 预加载报告信息
    report_ids = [str(r[0]) for r in query.with_entities(AuditIssue.report_id).distinct()]
    report_map = {}
    if report_ids:
        reports = db.query(Report).options(joinedload(Report.fund)).filter(
            Report.id.in_([_UUID(rid) for rid in report_ids])
        ).all()
        for r in reports:
            report_map[str(r.id)] = {
                "fund_code": r.fund.code if r.fund else "",
                "fund_name": r.fund.name if r.fund else "",
                "report_type": r.report_type,
            }

    fname = f"issues_{datetime.now().strftime('%Y%m%d_%H%M%S')}.csv"
    return StreamingResponse(
        _issues_csv_stream(query, report_map),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f"attachment; filename={fname}"},
    )


@router.get("/issues/{issue_id}", response_model=IssueOut)
async def get_issue(
    issue_id: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """获取问题详情"""
    item = db.query(AuditIssue).filter(AuditIssue.id == issue_id).first()
    if not item:
        raise HTTPException(status_code=404, detail={"code": "ISSUE_NOT_FOUND", "message": "问题不存在"})
    require_report_access(db, current_user, item.report_id)
    return _issue_to_out(item)


@router.patch("/issues/{issue_id}/status", response_model=IssueStatusResult)
async def update_issue_status(
    issue_id: str,
    body: IssueStatusUpdate,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("admin", "reviewer")),
):
    """更新问题状态（确认/驳回/忽略/修订/关闭）"""
    item = db.query(AuditIssue).filter(AuditIssue.id == issue_id).first()
    if not item:
        raise HTTPException(status_code=404, detail={"code": "ISSUE_NOT_FOUND", "message": "问题不存在"})
    require_report_access(db, current_user, item.report_id)

    # 状态机校验：from → to 转换合法性
    error = validate_status_transition(item.status, body.status)
    if error:
        raise HTTPException(status_code=422, detail={"code": "INVALID_TRANSITION", "message": error})

    old_status = item.status
    item.status = body.status
    item.handler = current_user.id
    item.handled_at = datetime.now(timezone.utc)

    log_action(db, user_id=current_user.id, action="update_issue_status", target_type="issue",
               target_id=str(item.id), old_value={"status": old_status}, new_value={"status": body.status},
               ip_address=request.client.host if request.client else None)

    db.commit()
    db.refresh(item)

    # 记忆提炼钩子：已修订/已关闭代表处理动作完成，异步提炼（失败不影响响应）。
    # 零 LLM 模式：不创建后台提炼任务、不触发任何 LLM。
    if body.status in ("已修订", "已关闭") and not settings.SERVER_ZERO_LLM_MODE:
        try:
            asyncio.create_task(memory_service.propose_from_issue(str(item.id)))
        except Exception as e:
            logger.warning("触发记忆提炼失败 issue=%s: %s", item.id, e)

    return IssueStatusResult(success=True, id=str(item.id), status=item.status)
