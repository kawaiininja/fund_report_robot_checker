"""对象级数据权限：按基金代码限制 auditor / fund_accountant 可见范围。"""

from __future__ import annotations

import uuid
from typing import TYPE_CHECKING

from fastapi import HTTPException, status
from sqlalchemy.orm import Session, joinedload

from ..models.models import AuditIssue, Fund, Report, User

if TYPE_CHECKING:
    from sqlalchemy.orm import Query

UNRESTRICTED_ROLES = frozenset({"admin", "rule_admin", "reviewer"})


def is_unrestricted(user: User) -> bool:
    return (user.role or "") in UNRESTRICTED_ROLES


def allowed_fund_codes_for(user: User) -> list[str] | None:
    """None = unrestricted；list（可空）= 显式白名单。"""
    if is_unrestricted(user):
        return None
    codes = getattr(user, "allowed_fund_codes", None)
    if codes is None:
        return []
    return [str(c) for c in codes]


def filter_reports_query(query: "Query", user: User):
    codes = allowed_fund_codes_for(user)
    if codes is None:
        return query
    if not codes:
        return query.filter(False)
    return query.join(Fund, Report.fund_id == Fund.id).filter(Fund.code.in_(codes))


def filter_issues_query(query: "Query", user: User):
    """按基金白名单过滤 AuditIssue（join Report→Fund，语义同 filter_reports_query）。"""
    codes = allowed_fund_codes_for(user)
    if codes is None:
        return query
    query = query.join(Report, AuditIssue.report_id == Report.id)
    if not codes:
        return query.filter(False)
    return query.join(Fund, Report.fund_id == Fund.id).filter(Fund.code.in_(codes))


def require_report_access(
    db: Session, user: User, report_id: str | uuid.UUID
) -> Report:
    try:
        rid = report_id if isinstance(report_id, uuid.UUID) else uuid.UUID(str(report_id))
    except ValueError:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "REPORT_NOT_FOUND", "message": "报告不存在"},
        )
    report = (
        db.query(Report)
        .options(joinedload(Report.fund))
        .filter(Report.id == rid)
        .first()
    )
    if report is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "REPORT_NOT_FOUND", "message": "报告不存在"},
        )
    codes = allowed_fund_codes_for(user)
    if codes is None:
        return report
    fund_code = report.fund.code if report.fund else None
    if not fund_code or fund_code not in codes:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"code": "FORBIDDEN_FUND", "message": "无权访问该基金报告"},
        )
    return report


def require_fund_code_access(user: User, fund_code: str) -> None:
    codes = allowed_fund_codes_for(user)
    if codes is None:
        return
    if fund_code not in codes:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"code": "FORBIDDEN_FUND", "message": "无权访问该基金"},
        )
