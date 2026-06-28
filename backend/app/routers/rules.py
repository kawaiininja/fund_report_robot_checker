"""规则管理路由"""

import uuid
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy.orm import Session

from ..core.database import get_db
from ..core.security import get_current_user, require_role
from ..models.models import Rule, User
from ..schemas.rule import RuleOut, RuleListOut, RuleCreate
from ..services.audit_logger import log_action

router = APIRouter()


def _rule_to_out(r: Rule) -> RuleOut:
    """ORM 对象 → 输出 DTO"""
    return RuleOut(
        id=str(r.id),
        parent_id=str(r.parent_id) if r.parent_id else None,
        category=r.category,
        code=r.code,
        name=r.name,
        description=r.description,
        expression=r.expression,
        severity=r.severity,
        enabled=r.enabled,
        created_at=r.created_at.isoformat() if r.created_at else None,
    )


@router.get("/rules", response_model=RuleListOut)
async def list_rules(
    category: str | None = None,
    enabled: bool | None = None,
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=100),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """获取规则列表"""
    query = db.query(Rule)
    if category:
        query = query.filter(Rule.category == category)
    if enabled is not None:
        query = query.filter(Rule.enabled == enabled)

    total = query.count()
    items = query.order_by(Rule.code).offset((page - 1) * page_size).limit(page_size).all()

    return RuleListOut(
        total=total,
        page=page,
        page_size=page_size,
        items=[_rule_to_out(r) for r in items],
    )


@router.get("/rules/{rule_id}", response_model=RuleOut)
async def get_rule(
    rule_id: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """获取规则详情"""
    r = db.query(Rule).filter(Rule.id == rule_id).first()
    if not r:
        raise HTTPException(status_code=404, detail={"code": "RULE_NOT_FOUND", "message": "规则不存在"})
    return _rule_to_out(r)


@router.post("/rules", response_model=RuleOut)
async def create_rule(
    body: RuleCreate,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("admin", "rule_admin")),
):
    """新建规则（仅管理员/规则管理员）"""
    existing = db.query(Rule).filter(Rule.code == body.code).first()
    if existing:
        raise HTTPException(status_code=409, detail={"code": "DUPLICATE_CODE", "message": f"规则编码 {body.code} 已存在"})

    r = Rule(
        parent_id=uuid.UUID(body.parent_id) if body.parent_id else None,
        category=body.category,
        code=body.code,
        name=body.name,
        description=body.description,
        expression=body.expression,
        severity=body.severity,
    )
    db.add(r)

    log_action(db, user_id=current_user.id, action="create_rule", target_type="rule",
               target_id=str(r.id), new_value={"code": body.code, "name": body.name},
               ip_address=request.client.host if request.client else None)

    db.commit()
    db.refresh(r)
    return _rule_to_out(r)


@router.patch("/rules/{rule_id}/toggle")
async def toggle_rule(
    rule_id: str,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("admin", "rule_admin")),
):
    """启用/禁用规则"""
    r = db.query(Rule).filter(Rule.id == rule_id).first()
    if not r:
        raise HTTPException(status_code=404, detail={"code": "RULE_NOT_FOUND", "message": "规则不存在"})

    old_enabled = r.enabled
    r.enabled = not r.enabled

    log_action(db, user_id=current_user.id, action="toggle_rule", target_type="rule",
               target_id=str(r.id), old_value={"enabled": old_enabled}, new_value={"enabled": r.enabled},
               ip_address=request.client.host if request.client else None)

    db.commit()
    return {"id": str(r.id), "enabled": r.enabled}


@router.get("/rules/ufa/status")
async def ufa_rules_status(
    current_user: User = Depends(require_role("admin", "rule_admin", "auditor")),
):
    """查看 UFA Excel 规则加载状态。"""
    from ..services.ufa.rules_manager import get_ufa_rules_manager

    return get_ufa_rules_manager().status()


@router.post("/rules/ufa-reload")
async def ufa_rules_reload(
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("admin", "rule_admin")),
):
    """热重载 UFA Excel 勾稽/提取/基金规则并重新预编译 AST。"""
    from ..services.ufa.rules_manager import get_ufa_rules_manager

    manager = get_ufa_rules_manager()
    result = manager.reload()

    log_action(
        db,
        user_id=current_user.id,
        action="ufa_rules_reload",
        target_type="system",
        target_id="ufa_rules",
        new_value={
            "rules_dir": result.get("rules_dir"),
            "parse_errors": len(result.get("parse_errors", [])),
            "reconciliation_current": result.get("reconciliation_current"),
        },
        ip_address=request.client.host if request.client else None,
    )
    db.commit()

    if not result.get("success"):
        raise HTTPException(status_code=422, detail={
            "code": "UFA_RULES_RELOAD_PARTIAL",
            "message": "UFA 规则已重载，但存在加载警告或公式预编译错误",
            "result": result,
        })
    return result
