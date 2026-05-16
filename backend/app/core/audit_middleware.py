"""
审计日志中间件
自动记录关键操作的审计日志，失败不阻断主流程
"""

import asyncio
import logging
from uuid import UUID

from sqlalchemy.orm import Session

from .database import SessionLocal
from ..models.models import AuditLog


logger = logging.getLogger(__name__)

# 系统默认审计用户（当无法解析 user_id 时使用）
_SYSTEM_AUDIT_USER_ID = UUID("00000000-0000-0000-0000-000000000000")


def _resolve_user_id(user_id: str | UUID | None) -> UUID | None:
    """统一将 user_id 解析为 UUID，无效时返回 None"""
    if isinstance(user_id, UUID):
        return user_id
    if isinstance(user_id, str):
        try:
            return UUID(user_id)
        except ValueError:
            return None
    return None


def log_audit_action(
    user_id: str | UUID | None,
    action: str,
    target_type: str,
    target_id: str,
    old_value: dict | None = None,
    new_value: dict | None = None,
    ip_address: str | None = None,
    user_agent: str | None = None,
):
    """记录审计日志（同步写入，失败不阻断主流程）"""
    db: Session | None = None
    try:
        db = SessionLocal()
        resolved_uid = _resolve_user_id(user_id)
        if resolved_uid is None:
            logger.warning("跳过审计日志：无效 user_id=%s action=%s", user_id, action)
            return
        log = AuditLog(
            user_id=resolved_uid,
            action=action,
            target_type=target_type,
            target_id=target_id,
            old_value=old_value,
            new_value=new_value,
            ip_address=ip_address,
            user_agent=user_agent,
        )
        db.add(log)
        db.commit()
    except Exception:
        logger.exception(
            "写入审计日志失败 user_id=%s action=%s target=%s/%s",
            user_id, action, target_type, target_id,
        )
        if db:
            db.rollback()
    finally:
        if db:
            db.close()


async def alog_audit_action(*args, **kwargs):
    """异步版本的审计日志记录（通过后台线程执行，不阻塞事件循环）"""
    await asyncio.to_thread(log_audit_action, *args, **kwargs)
