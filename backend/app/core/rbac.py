"""
基于角色的访问控制（RBAC）
统一使用层级模型，移除原先双轨制中的 require_min_role 死代码。
"""

from fastapi import Depends, HTTPException, status

from .security import get_current_user
from ..models.models import User

# 角色权限等级（单一数据源，前端路由守卫、后端 require_role 均引用此层级）
ROLE_HIERARCHY = {
    "admin": 4,
    "rule_admin": 3,
    "reviewer": 2,
    "auditor": 1,
    "fund_accountant": 1,
}


def require_role(*allowed_roles: str):
    """角色检查依赖工厂（层级模型）

    接受允许的角色列表。若传入多个角色，自动选取最低等级作为门槛——
    等级不低于该门槛的所有角色均通过校验，无需逐一枚举。

    示例：
        require_role("admin", "reviewer")   → reviewer 及以上均可（admin/reviewer/rule_admin）
        require_role("admin")               → 仅 admin
        require_role("admin", "auditor")    → auditor 及以上均可（所有角色）
    """
    # 从允许列表中取最低等级作为层级门槛
    min_level = min(ROLE_HIERARCHY.get(r, 999) for r in allowed_roles)

    async def _check_role(current_user: User = Depends(get_current_user)) -> User:
        user_level = ROLE_HIERARCHY.get(current_user.role, 0)
        if user_level < min_level:
            import logging
            logging.getLogger(__name__).info(
                "角色校验拒绝 user_id=%s role=%s required_min_level=%s",
                current_user.id, current_user.role, min_level,
            )
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail={"code": "FORBIDDEN", "message": "权限不足"},
            )
        return current_user
    return _check_role
