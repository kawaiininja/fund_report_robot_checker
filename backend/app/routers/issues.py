"""问题路由"""

from datetime import datetime, timezone
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy.orm import Session

from ..core.database import get_db
from ..core.security import get_current_user, require_role
from ..models.models import AuditIssue, User
from ..schemas.issue import IssueOut, IssueListOut, IssueStatusUpdate, IssueStatusResult
from ..services.audit_logger import log_action

router = APIRouter()


def _issue_to_out(item: AuditIssue) -> IssueOut:
    """ORM 对象 → 输出 DTO"""
    return IssueOut(
        id=str(item.id),
        report_id=str(item.report_id),
        severity=item.severity,
        section=item.section,
        section_title=item.section_title or item.section,
        title=item.title,
        description=item.description,
        rule_id=str(item.rule_id) if item.rule_id else None,
        highlight_pos=item.highlight_pos,
        diff_value=item.diff_value,
        ai_suggestion=item.ai_suggestion,
        status=item.status,
        handler=str(item.handler) if item.handler else None,
        handled_at=item.handled_at.isoformat() if item.handled_at else None,
        created_at=item.created_at.isoformat() if item.created_at else None,
    )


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
        query = query.filter(AuditIssue.report_id == report_id)
    if severity:
        query = query.filter(AuditIssue.severity == severity)
    if status:
        query = query.filter(AuditIssue.status == status)

    total = query.count()
    items = query.order_by(AuditIssue.created_at.desc()).offset((page - 1) * page_size).limit(page_size).all()

    return IssueListOut(
        total=total,
        page=page,
        page_size=page_size,
        items=[_issue_to_out(item) for item in items],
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
    return _issue_to_out(item)


@router.patch("/issues/{issue_id}/status", response_model=IssueStatusResult)
async def update_issue_status(
    issue_id: str,
    body: IssueStatusUpdate,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("admin", "reviewer")),
):
    """更新问题状态（确认/驳回/忽略）"""
    valid_statuses = ("已确认", "已驳回", "已忽略", "已修订", "已关闭")
    if body.status not in valid_statuses:
        raise HTTPException(status_code=422, detail={"code": "INVALID_STATUS", "message": f"无效状态: {body.status}，合法值: {valid_statuses}"})

    item = db.query(AuditIssue).filter(AuditIssue.id == issue_id).first()
    if not item:
        raise HTTPException(status_code=404, detail={"code": "ISSUE_NOT_FOUND", "message": "问题不存在"})

    old_status = item.status
    item.status = body.status
    item.handler = current_user.id
    item.handled_at = datetime.now(timezone.utc)

    log_action(db, user_id=current_user.id, action="update_issue_status", target_type="issue",
               target_id=str(item.id), old_value={"status": old_status}, new_value={"status": body.status},
               ip_address=request.client.host if request.client else None)

    db.commit()
    db.refresh(item)
    return IssueStatusResult(success=True, id=str(item.id), status=item.status)
