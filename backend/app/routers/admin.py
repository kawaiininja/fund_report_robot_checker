"""系统管理路由"""

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from ..core.database import get_db
from ..core.security import require_role
from ..models.models import User, AuditLog
from ..schemas.auth import UserOut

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


@router.get("/admin/audit-logs")
async def list_audit_logs(
    user_id: str | None = None,
    action: str | None = None,
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("admin", "reviewer")),
):
    """审计日志列表（管理员/审核员）"""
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
