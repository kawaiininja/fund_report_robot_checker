"""安全工具 — JWT 认证 + 密码哈希"""

from datetime import datetime, timedelta, timezone

from fastapi import Depends, HTTPException, Request, status
from fastapi.security import OAuth2PasswordBearer
import jwt
from jwt import PyJWTError
from passlib.context import CryptContext
from sqlalchemy.orm import Session

from .config import settings
from .database import get_db
from ..models.models import User

pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")

# OAuth2 Bearer Token 提取器
oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/api/auth/login")

# 集成路由专用：缺 Token 时不自动抛 401，交由 get_integration_user 统一包络
integration_oauth2_scheme = OAuth2PasswordBearer(
    tokenUrl="/api/auth/login", auto_error=False
)


def verify_password(plain_password: str, hashed_password: str) -> bool:
    return pwd_context.verify(plain_password, hashed_password)


def get_password_hash(password: str) -> str:
    return pwd_context.hash(password)


def create_access_token(data: dict, expires_delta: timedelta | None = None) -> str:
    to_encode = data.copy()
    expire = datetime.now(timezone.utc) + (
        expires_delta or timedelta(minutes=settings.ACCESS_TOKEN_EXPIRE_MINUTES)
    )
    to_encode.update({"exp": expire, "type": "access"})
    return jwt.encode(to_encode, settings.JWT_SECRET, algorithm=settings.JWT_ALGORITHM)


def create_refresh_token(data: dict) -> str:
    to_encode = data.copy()
    expire = datetime.now(timezone.utc) + timedelta(days=settings.REFRESH_TOKEN_EXPIRE_DAYS)
    to_encode.update({"exp": expire, "type": "refresh"})
    return jwt.encode(to_encode, settings.JWT_SECRET, algorithm=settings.JWT_ALGORITHM)


def decode_token(token: str) -> dict:
    return jwt.decode(token, settings.JWT_SECRET, algorithms=[settings.JWT_ALGORITHM])


# ---- FastAPI 依赖注入 ----

async def get_current_user(
    token: str = Depends(oauth2_scheme),
    db: Session = Depends(get_db),
) -> User:
    """从 JWT 提取当前用户（核心认证守卫）"""
    credentials_exception = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail={"code": "NOT_AUTHENTICATED", "message": "无法验证凭据"},
        headers={"WWW-Authenticate": "Bearer"},
    )
    try:
        payload = decode_token(token)
        user_id: str | None = payload.get("sub")
        token_type: str | None = payload.get("type")
        if user_id is None or token_type != "access":
            raise credentials_exception
    except PyJWTError:
        raise credentials_exception

    user = db.query(User).filter(User.id == user_id).first()
    if user is None:
        raise credentials_exception
    if not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"code": "USER_INACTIVE", "message": "账号已停用"},
        )
    return user


async def get_current_user_optional(
    token: str | None = Depends(oauth2_scheme),
    db: Session = Depends(get_db),
) -> User | None:
    """可选认证 — 有 token 则解析，无 token 则返回 None"""
    if token is None:
        return None
    try:
        return await get_current_user(token, db)
    except HTTPException:
        return None


# ---- 集成双轨认证（JWT ∥ Scoped API Key）----
# 非集成路由继续使用纯 JWT 的 get_current_user()，绝不识别 haw_ak_ Key：
# 受窄 Scope 约束的 Key 不能绕过 Scope 门禁访问全站管理/变更端点。


async def get_integration_user(
    request: Request,
    token: str | None = Depends(integration_oauth2_scheme),
    db: Session = Depends(get_db),
) -> User:
    """集成路由认证：`haw_ak_` 走 API Key 链路，其余按 JWT 校验。

    通过后在 `request.state.api_key` 挂载 Key 行（纯 JWT 为 None），
    供 `require_scope()` 计算实时权限交集。
    """
    from ..services.api_key_service import API_KEY_PREFIX, authenticate_api_key

    if token is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={"code": "NOT_AUTHENTICATED", "message": "缺少认证凭据"},
            headers={"WWW-Authenticate": "Bearer"},
        )
    if token.startswith(API_KEY_PREFIX):
        api_key = authenticate_api_key(token, db, request)
        request.state.api_key = api_key
        return api_key.user

    user = await get_current_user(token, db)
    request.state.api_key = None
    return user


def require_scope(scope: str):
    """集成路由 Scope 门禁依赖工厂。

    权限以 `effective_scopes(user, request.state.api_key)` 为唯一来源：
    纯 JWT 按角色等级获得全部可用 Scope；`haw_ak_` Key 再与 Key scopes 取交集。
    """

    async def _check_scope(
        request: Request,
        user: User = Depends(get_integration_user),
    ) -> User:
        from ..services.api_key_service import effective_scopes

        api_key = getattr(request.state, "api_key", None)
        if scope not in effective_scopes(user, api_key):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail={"code": "FORBIDDEN_SCOPE", "message": f"缺少所需集成权限: {scope}"},
            )
        return user

    return _check_scope


def assert_force_rerun_allowed(user: User, force_rerun: bool) -> None:
    """force_rerun=true 的破坏性重跑仅限 rule_admin 及以上（level >= 3）。"""
    if not force_rerun:
        return
    from .rbac import ROLE_HIERARCHY

    if ROLE_HIERARCHY.get(user.role, 0) < 3:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"code": "FORCE_RERUN_FORBIDDEN", "message": "强制重跑需要 rule_admin 及以上角色"},
        )


def require_role(*allowed_roles: str):
    """角色检查依赖工厂 — 委托给 rbac.require_role（层级模型）"""
    from .rbac import require_role as _require_role
    return _require_role(*allowed_roles)
