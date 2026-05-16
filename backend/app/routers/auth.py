"""认证路由"""

from datetime import datetime, timezone
from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.orm import Session

from ..core.database import get_db
from ..core.security import (
    verify_password,
    get_password_hash,
    create_access_token,
    create_refresh_token,
    decode_token,
    get_current_user,
    require_role,
)
from ..core.rate_limiter import limiter, get_client_ip
from ..models.models import User
from ..schemas.auth import LoginRequest, RefreshRequest, RegisterRequest, ChangePasswordRequest, TokenResponse, UserOut
from ..services.audit_logger import log_action

router = APIRouter()


@router.post("/auth/login", response_model=TokenResponse)
async def login(body: LoginRequest, request: Request, db: Session = Depends(get_db)):
    """登录接口 — 签发 JWT（含限流保护）"""
    # IP 限流：同一 IP 每分钟最多 10 次登录
    client_ip = get_client_ip(request)
    limiter.hit(client_ip, "login_ip", max_requests=10, window_seconds=60)

    # 用户名失败限流：同一用户名 5 分钟内最多 5 次失败
    try:
        limiter.hit(body.username, "login_fail", max_requests=5, window_seconds=300)
    except HTTPException:
        raise HTTPException(status_code=429, detail={"code": "TOO_MANY_ATTEMPTS", "message": "登录尝试过于频繁，请稍后再试"})

    user = db.query(User).filter(User.username == body.username).first()
    if not user or not verify_password(body.password, user.password_hash):
        # 登录失败不清除计数，保持限流效果
        raise HTTPException(status_code=401, detail={"code": "INVALID_CREDENTIALS", "message": "用户名或密码错误"})
    if not user.is_active:
        raise HTTPException(status_code=403, detail={"code": "USER_INACTIVE", "message": "账号已停用"})

    # 登录成功，清除该用户名的失败限流计数
    limiter.clear(body.username, "login_fail")

    token_data = {"sub": str(user.id), "role": user.role}
    access_token = create_access_token(token_data)
    refresh_token = create_refresh_token(token_data)

    # 审计日志
    log_action(db, user_id=user.id, action="login", target_type="user", target_id=str(user.id),
               ip_address=request.client.host if request.client else None)

    return TokenResponse(
        access_token=access_token,
        refresh_token=refresh_token,
        expires_in=900,
        user=UserOut(
            id=str(user.id),
            username=user.username,
            display_name=user.display_name,
            role=user.role,
            is_active=user.is_active,
        ),
    )


@router.post("/auth/refresh", response_model=TokenResponse)
async def refresh(body: RefreshRequest, db: Session = Depends(get_db)):
    """刷新令牌"""
    try:
        payload = decode_token(body.refresh_token)
        if payload.get("type") != "refresh":
            raise HTTPException(status_code=401, detail={"code": "INVALID_TOKEN", "message": "非刷新令牌"})
    except Exception:
        raise HTTPException(status_code=401, detail={"code": "TOKEN_EXPIRED", "message": "刷新令牌已过期"})

    user_id = payload.get("sub")
    user = db.query(User).filter(User.id == user_id).first()

    # 校验用户存在且未被停用，避免停用账户/已删除账户继续续签
    if not user:
        raise HTTPException(status_code=401, detail={"code": "USER_NOT_FOUND", "message": "用户不存在"})
    if not user.is_active:
        raise HTTPException(status_code=403, detail={"code": "USER_INACTIVE", "message": "账号已停用"})

    # 从 DB 重新取 role，避免旧 payload 中的角色变更未生效
    token_data = {"sub": str(user.id), "role": user.role}
    access_token = create_access_token(token_data)
    refresh_token = create_refresh_token(token_data)

    user_out = UserOut(
        id=str(user.id),
        username=user.username,
        display_name=user.display_name,
        role=user.role,
        is_active=user.is_active,
    )

    return TokenResponse(
        access_token=access_token,
        refresh_token=refresh_token,
        expires_in=900,
        user=user_out,
    )


@router.post("/auth/register")
async def register(
    body: RegisterRequest,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("admin")),
):
    """注册用户（仅管理员可操作）"""
    existing = db.query(User).filter(User.username == body.username).first()
    if existing:
        raise HTTPException(status_code=409, detail={"code": "DUPLICATE_USERNAME", "message": "用户名已存在"})

    user = User(
        username=body.username,
        display_name=body.display_name or body.username,
        role=body.role,
        password_hash=get_password_hash(body.password),
    )
    db.add(user)
    db.commit()
    db.refresh(user)

    log_action(db, user_id=current_user.id, action="create_user", target_type="user",
               target_id=str(user.id), new_value={"username": user.username, "role": user.role},
               ip_address=request.client.host if request.client else None)

    return {"id": str(user.id), "username": user.username, "role": user.role}


@router.get("/auth/me", response_model=UserOut)
async def get_me(current_user: User = Depends(get_current_user)):
    """获取当前用户信息"""
    return UserOut(
        id=str(current_user.id),
        username=current_user.username,
        display_name=current_user.display_name,
        role=current_user.role,
        is_active=current_user.is_active,
    )


@router.post("/auth/change-password")
async def change_password(
    body: ChangePasswordRequest,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """修改当前用户密码"""
    if not verify_password(body.old_password, current_user.password_hash):
        raise HTTPException(status_code=400, detail={"code": "WRONG_PASSWORD", "message": "原密码错误"})

    current_user.password_hash = get_password_hash(body.new_password)
    db.commit()

    log_action(db, user_id=current_user.id, action="change_password", target_type="user",
               target_id=str(current_user.id),
               ip_address=request.client.host if request.client else None)

    return {"success": True, "message": "密码修改成功"}
