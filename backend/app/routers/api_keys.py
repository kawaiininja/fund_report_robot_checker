"""Scoped 集成 API Key 管理路由。

- `/api/admin/api-keys`：仅 admin（JWT），全量签发 / 列表 / 吊销；
- `/api/auth/api-keys`：受 `ALLOW_SELF_SERVICE_API_KEYS` 控制的受限自助。
两条入口都只接受 JWT（`require_role` / `get_current_user`），
`haw_ak_` Key 一律 401，且明文 `raw_key` 只在签发响应中出现一次。
"""

import uuid
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy.orm import Session, joinedload

from ..core.config import settings
from ..core.database import get_db
from ..core.rbac import ROLE_HIERARCHY
from ..core.security import get_current_user, require_role
from ..models.models import IntegrationApiKey, User
from ..schemas.api_key import ApiKeyAdminCreateRequest, ApiKeySelfServiceCreateRequest
from ..services.api_key_service import (
    ALL_SCOPES,
    SCOPE_MIN_LEVEL,
    SELF_SERVICE_SCOPES,
    generate_api_key,
)
from ..services.audit_logger import log_action

router = APIRouter()


def _client_ip(request: Request) -> str | None:
    return request.client.host if request and request.client else None


def _user_agent(request: Request) -> str | None:
    return request.headers.get("user-agent") if request else None


def _serialize(key: IntegrationApiKey) -> dict:
    """管理端视图 —— 绝不包含 raw_key / key_hash。"""
    return {
        "id": str(key.id),
        "user_id": str(key.user_id),
        "username": key.user.username if key.user else None,
        "name": key.name,
        "key_prefix": key.key_prefix,
        "scopes": list(key.scopes or []),
        "expires_at": key.expires_at.isoformat() if key.expires_at else None,
        "revoked_at": key.revoked_at.isoformat() if key.revoked_at else None,
        "last_used_at": key.last_used_at.isoformat() if key.last_used_at else None,
        "created_at": key.created_at.isoformat() if key.created_at else None,
    }


def _normalize_scopes(scopes: list[str], allowed: frozenset[str]) -> list[str]:
    requested = list(dict.fromkeys(scopes))  # 去重且保持请求顺序
    if not requested:
        raise HTTPException(
            status_code=400,
            detail={"code": "INVALID_SCOPES", "message": "scopes 不能为空"},
        )
    invalid = [scope for scope in requested if scope not in allowed]
    if invalid:
        raise HTTPException(
            status_code=400,
            detail={"code": "INVALID_SCOPES", "message": f"未知或不支持的 Scope: {', '.join(invalid)}"},
        )
    return requested


def _issue_key(
    db: Session,
    *,
    request: Request,
    actor: User,
    channel: str,
    user_id: uuid.UUID,
    name: str,
    scopes: list[str],
    expires_at: datetime | None,
) -> tuple[IntegrationApiKey, str]:
    raw_key, prefix, digest = generate_api_key()
    key = IntegrationApiKey(
        user_id=user_id,
        name=name,
        key_prefix=prefix,
        key_hash=digest,
        scopes=scopes,
        expires_at=expires_at,
        created_by=actor.id,
    )
    db.add(key)
    db.flush()  # 先拿到 key.id，审计 target_id 与实际行一致
    log_action(
        db,
        user_id=actor.id,
        action="create_api_key",
        target_type="api_key",
        target_id=str(key.id),
        new_value={
            "key_prefix": prefix,
            "scopes": scopes,
            "channel": channel,
            "target_user_id": str(user_id),
        },
        ip_address=_client_ip(request),
        user_agent=_user_agent(request),
    )
    db.commit()
    db.refresh(key)
    return key, raw_key


@router.post("/admin/api-keys")
async def create_api_key_admin(
    body: ApiKeyAdminCreateRequest,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("admin")),
):
    """管理员为目标用户签发 Key（响应是唯一一次返回 raw_key 的地方）。"""
    scopes = _normalize_scopes(body.scopes, ALL_SCOPES)

    target = db.query(User).filter(User.id == body.user_id).first()
    if target is None:
        raise HTTPException(
            status_code=404,
            detail={"code": "USER_NOT_FOUND", "message": "目标用户不存在"},
        )
    if not target.is_active:
        raise HTTPException(
            status_code=400,
            detail={"code": "USER_INACTIVE", "message": "目标用户已停用"},
        )

    target_level = ROLE_HIERARCHY.get(target.role, 0)
    beyond_role = [scope for scope in scopes if SCOPE_MIN_LEVEL[scope] > target_level]
    if beyond_role:
        raise HTTPException(
            status_code=403,
            detail={
                "code": "SCOPE_EXCEEDS_ROLE",
                "message": f"目标用户角色无权获得 Scope: {', '.join(beyond_role)}",
            },
        )

    expires_at = None
    if body.expires_in_days is not None:
        expires_at = datetime.now(timezone.utc) + timedelta(days=body.expires_in_days)

    key, raw_key = _issue_key(
        db,
        request=request,
        actor=current_user,
        channel="admin",
        user_id=target.id,
        name=body.name,
        scopes=scopes,
        expires_at=expires_at,
    )
    payload = _serialize(key)
    payload["raw_key"] = raw_key
    return payload


@router.get("/admin/api-keys")
async def list_api_keys_admin(
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("admin")),
):
    total = db.query(IntegrationApiKey).count()
    keys = (
        db.query(IntegrationApiKey)
        .options(joinedload(IntegrationApiKey.user))
        .order_by(IntegrationApiKey.created_at.desc(), IntegrationApiKey.id.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
        .all()
    )
    items = [_serialize(key) for key in keys]
    return {"total": total, "page": page, "page_size": page_size, "items": items}


@router.post("/admin/api-keys/{key_id}/revoke")
async def revoke_api_key_admin(
    key_id: uuid.UUID,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("admin")),
):
    """吊销后下一个请求立即 401（无权限缓存）。"""
    key = db.query(IntegrationApiKey).filter(IntegrationApiKey.id == key_id).first()
    if key is None:
        raise HTTPException(
            status_code=404,
            detail={"code": "API_KEY_NOT_FOUND", "message": "API Key 不存在"},
        )
    if key.revoked_at is not None:
        raise HTTPException(
            status_code=400,
            detail={"code": "ALREADY_REVOKED", "message": "API Key 已吊销"},
        )

    key.revoked_at = datetime.now(timezone.utc)
    log_action(
        db,
        user_id=current_user.id,
        action="revoke_api_key",
        target_type="api_key",
        target_id=str(key.id),
        new_value={"key_prefix": key.key_prefix, "revoked_at": key.revoked_at.isoformat()},
        ip_address=_client_ip(request),
        user_agent=_user_agent(request),
    )
    db.commit()
    db.refresh(key)
    return _serialize(key)


@router.post("/auth/api-keys")
async def create_api_key_self_service(
    body: ApiKeySelfServiceCreateRequest,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """受限自助签发：仅本人、仅 4 个 level-1 Scope、必填 1..90 天。"""
    if not settings.ALLOW_SELF_SERVICE_API_KEYS:
        raise HTTPException(
            status_code=403,
            detail={
                "code": "SELF_SERVICE_DISABLED",
                "message": "自助签发 API Key 未开启，请联系管理员",
            },
        )

    scopes = _normalize_scopes(body.scopes, SELF_SERVICE_SCOPES)
    expires_at = datetime.now(timezone.utc) + timedelta(days=body.expires_in_days)

    key, raw_key = _issue_key(
        db,
        request=request,
        actor=current_user,
        channel="self_service",
        user_id=current_user.id,
        name=body.name,
        scopes=scopes,
        expires_at=expires_at,
    )
    payload = _serialize(key)
    payload["raw_key"] = raw_key
    return payload
