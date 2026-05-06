"""审计日志工具函数"""

import uuid
from sqlalchemy.orm import Session

from ..models.models import AuditLog


def log_action(
    db: Session,
    *,
    user_id: uuid.UUID,
    action: str,
    target_type: str,
    target_id: str,
    old_value: dict | None = None,
    new_value: dict | None = None,
    ip_address: str | None = None,
    user_agent: str | None = None,
) -> AuditLog:
    """写入审计日志（同步，调用方负责 commit）"""
    log = AuditLog(
        user_id=user_id,
        action=action,
        target_type=target_type,
        target_id=target_id,
        old_value=old_value,
        new_value=new_value,
        ip_address=ip_address,
        user_agent=user_agent,
    )
    db.add(log)
    # 不 commit — 由调用方在业务操作后统一 commit
    return log
