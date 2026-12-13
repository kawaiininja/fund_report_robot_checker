"""系统管理路由"""

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy.orm import Session
from sqlalchemy.exc import IntegrityError

from ..core.database import get_db
from ..core.llm_client import assert_llm_mode_allowed
from ..core.security import require_role
from ..models.models import User, AuditLog
from ..schemas.auth import UserOut, UserUpdateRequest
from ..services.audit_logger import log_action

router = APIRouter()


@router.get("/admin/users")
async def list_users(
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("admin")),
):
    """用户列表（仅管理员）"""
    total = db.query(User).count()
    items = db.query(User).order_by(User.created_at.desc()).offset((page - 1) * page_size).limit(page_size).all()

    return {
        "total": total,
        "page": page,
        "page_size": page_size,
        "items": [
            {
                "id": str(u.id),
                "username": u.username,
                "display_name": u.display_name,
                "role": u.role,
                "is_active": u.is_active,
                "created_at": u.created_at.isoformat() if u.created_at else None,
            }
            for u in items
        ],
    }


@router.put("/admin/users/{user_id}")
async def update_user(
    user_id: str,
    body: UserUpdateRequest,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("admin")),
):
    """编辑用户信息（仅管理员）—— 支持修改用户名/姓名/角色/状态"""
    user = db.query(User).filter(User.id == user_id).first()
    if not user:
        raise HTTPException(status_code=404, detail={"code": "USER_NOT_FOUND", "message": "用户不存在"})

    # 至少提供一个字段
    if all(v is None for v in (body.username, body.display_name, body.role, body.is_active)):
        raise HTTPException(status_code=400, detail={"code": "NO_FIELDS", "message": "未提供任何更新字段"})

    old_value = {
        "username": user.username,
        "display_name": user.display_name,
        "role": user.role,
        "is_active": user.is_active,
    }

    if body.username is not None and body.username != user.username:
        # 唯一性校验（排除自身）
        existing = db.query(User).filter(User.username == body.username, User.id != user.id).first()
        if existing:
            raise HTTPException(status_code=409, detail={"code": "DUPLICATE_USERNAME", "message": "用户名已存在"})
        user.username = body.username

    if body.display_name is not None:
        user.display_name = body.display_name
    if body.role is not None:
        valid_roles = {"auditor", "fund_accountant", "reviewer", "rule_admin", "admin"}
        if body.role not in valid_roles:
            raise HTTPException(status_code=400, detail={"code": "INVALID_ROLE", "message": f"无效角色，可选值：{', '.join(sorted(valid_roles))}"})
        user.role = body.role
    if body.is_active is not None:
        user.is_active = body.is_active

    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail={"code": "DUPLICATE_USERNAME", "message": "用户名已存在"})
    db.refresh(user)

    new_value = {
        "username": user.username,
        "display_name": user.display_name,
        "role": user.role,
        "is_active": user.is_active,
    }

    log_action(
        db,
        user_id=current_user.id,
        action="update_user",
        target_type="user",
        target_id=str(user.id),
        old_value=old_value,
        new_value=new_value,
        ip_address=request.client.host if request.client else None,
    )

    return {
        "id": str(user.id),
        "username": user.username,
        "display_name": user.display_name,
        "role": user.role,
        "is_active": user.is_active,
    }
async def list_audit_logs(
    user_id: str | None = None,
    action: str | None = None,
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("admin", "reviewer")),
):
    """操作日志列表（管理员/审核员）"""
    query = db.query(AuditLog)
    if user_id:
        query = query.filter(AuditLog.user_id == user_id)
    if action:
        query = query.filter(AuditLog.action == action)

    total = query.count()
    items = query.order_by(AuditLog.created_at.desc()).offset((page - 1) * page_size).limit(page_size).all()

    return {
        "total": total,
        "page": page,
        "page_size": page_size,
        "items": [
            {
                "id": str(log.id),
                "user_id": str(log.user_id),
                "action": log.action,
                "target_type": log.target_type,
                "target_id": log.target_id,
                "old_value": log.old_value,
                "new_value": log.new_value,
                "ip_address": log.ip_address,
                "created_at": log.created_at.isoformat() if log.created_at else None,
            }
            for log in items
        ],
    }


from pydantic import BaseModel

class SystemConfigItem(BaseModel):
    key: str
    value: str
    description: str | None = None

@router.get("/admin/system-config")
async def get_system_config(
    key: str | None = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("admin")),
):
    """获取系统配置（仅管理员）"""
    from ..models.models import SystemConfig
    query = db.query(SystemConfig)
    if key:
        query = query.filter(SystemConfig.key == key)
    
    items = query.all()
    # 如果请求特定 key 且不存在，如果是特定 key，返回默认值
    if key == "ufa_reconciliation_tolerance" and not items:
        return {"items": [{"key": key, "value": "0.01", "description": "UFA 勾稽容差"}]}
        
    return {
        "items": [
            {
                "key": item.key,
                "value": item.value,
                "description": item.description,
            }
            for item in items
        ]
    }

@router.post("/admin/system-config")
async def update_system_config(
    configs: list[SystemConfigItem],
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("admin")),
):
    """更新系统配置（仅管理员）"""
    from ..models.models import SystemConfig
    for conf in configs:
        item = db.query(SystemConfig).filter(SystemConfig.key == conf.key).first()
        if item:
            item.value = conf.value
            if conf.description is not None:
                item.description = conf.description
        else:
            new_item = SystemConfig(key=conf.key, value=conf.value, description=conf.description or "")
            db.add(new_item)
    db.commit()
    return {"status": "success"}


@router.post("/admin/llm/reset")
async def reset_llm_circuit(
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("admin")),
):
    """重置 LLM 熔断器并重建 HTTP 连接池（仅管理员）

    适用场景：LLM API 短暂波动导致熔断器打开后无法恢复，
    手动重置以立即恢复服务。重置后两个熔断器（审核/对话）均回到
    closed 状态，下次 LLM 调用将使用全新 HTTP 连接池。
    """
    # 零 LLM 模式硬熔断：先于重置连接池（避免半副作用后再因工厂守卫抛 503）
    assert_llm_mode_allowed()

    from ..core.llm_client import reset_llm_clients, get_chat_client, get_audit_client
    from ..core.circuit_breaker import get_audit_breaker, get_chat_breaker

    old_audit = get_audit_breaker().state
    old_chat = get_chat_breaker().state
    await reset_llm_clients()
    # 惰性初始化新客户端，确保下次调用时自动创建
    get_chat_client()
    get_audit_client()
    new_audit = get_audit_breaker().state
    new_chat = get_chat_breaker().state

    log_action(
        db,
        user_id=current_user.id,
        action="reset_llm_circuit",
        target_type="system",
        target_id="llm_breakers",
        old_value={"audit": old_audit, "chat": old_chat},
        new_value={"audit": new_audit, "chat": new_chat},
        ip_address=request.client.host if request.client else None,
    )

    return {
        "status": "ok",
        "old_states": {"audit": old_audit, "chat": old_chat},
        "new_states": {"audit": new_audit, "chat": new_chat},
        "message": "LLM 熔断器已重置（审核+对话独立），HTTP 连接池已重建",
    }
