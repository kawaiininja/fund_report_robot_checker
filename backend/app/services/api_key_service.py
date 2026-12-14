"""Scoped 集成 API Key —— 生成、哈希、鉴权与 Scope 交集。

单一权限权威：`effective_scopes(user, api_key)` 同时服务 Phase 1a 的
`require_scope()` 与 Phase 1b 的 `mcp_tools.py`，禁止在其他地方重复实现
「角色 ∩ Key scopes」逻辑。
"""

from __future__ import annotations

import hashlib
import hmac
import logging
import secrets
from datetime import datetime, timedelta, timezone

from fastapi import HTTPException, Request, status
from sqlalchemy import or_
from sqlalchemy.orm import Session

from ..core.rate_limiter import get_client_ip, limiter
from ..core.rbac import ROLE_HIERARCHY
from ..models.models import IntegrationApiKey, User

logger = logging.getLogger(__name__)

API_KEY_PREFIX = "haw_ak_"
ALL_SCOPES = frozenset({
    "metrics:read", "reports:audit", "reports:read", "evidence:read",
    "issues:write_external", "memory:read",
})
SELF_SERVICE_SCOPES = frozenset({
    "metrics:read", "reports:audit", "reports:read", "evidence:read",
})
SCOPE_MIN_LEVEL = {
    "metrics:read": 1, "reports:audit": 1, "reports:read": 1,
    "evidence:read": 1, "issues:write_external": 2, "memory:read": 3,
}

# Key 限流桶：rate_limit:integration:{api_key.id}，默认 60 req/min
INTEGRATION_RATE_LIMIT_MAX = 60
INTEGRATION_RATE_LIMIT_WINDOW_SECONDS = 60
# last_used_at 写库节流（秒）：避免每个只读请求都产生一次写事务
LAST_USED_THROTTLE_SECONDS = 300


def generate_api_key() -> tuple[str, str, str]:
    raw_key = API_KEY_PREFIX + secrets.token_urlsafe(32)
    return raw_key, raw_key[:12], hash_api_key(raw_key)


def hash_api_key(raw_key: str) -> str:
    return hashlib.sha256(raw_key.encode("utf-8")).hexdigest()


def _aware_utc(value: datetime | None) -> datetime | None:
    """SQLite 会剥离 tzinfo；统一补齐为 UTC，避免 naive/aware 比较抛 TypeError。"""
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _invalid_api_key(message: str = "API Key 无效或已失效") -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail={"code": "INVALID_API_KEY", "message": message},
    )


def _log_key_rejection(reason: str, key_prefix: str) -> None:
    """FR-M2：吊销/过期对外文案统一后，失效原因只进内部结构化日志。

    只记录公开前缀（raw_key[:12]，创建响应中本就可见）与枚举原因，
    绝不记录 raw key 或 key_hash。
    """
    logger.warning(
        "集成 API Key 鉴权失败 reason=%s key_prefix=%s", reason, key_prefix
    )


def authenticate_api_key(
    raw_key: str,
    db: Session,
    request: Request | None = None,
) -> IntegrationApiKey:
    """按 §3.2 鉴权链路校验 `haw_ak_` Key；通过后限流并节流更新 last_used_at。

    顺序固定：哈希查表 + compare_digest → 吊销/过期（401 INVALID_API_KEY，
    对外文案统一防 oracle）→ 关联用户停用（403 USER_INACTIVE）→ 限流 →
    300s 节流写回。
    """
    digest = hash_api_key(raw_key)
    row = (
        db.query(IntegrationApiKey)
        .filter(IntegrationApiKey.key_hash == digest)
        .first()
    )
    if row is None or not hmac.compare_digest(row.key_hash, digest):
        _log_key_rejection("unknown", raw_key[:12])
        raise _invalid_api_key()

    if row.revoked_at is not None:
        _log_key_rejection("revoked", row.key_prefix)
        raise _invalid_api_key()

    now = datetime.now(timezone.utc)
    expires_at = _aware_utc(row.expires_at)
    if expires_at is not None and expires_at <= now:
        _log_key_rejection("expired", row.key_prefix)
        raise _invalid_api_key()

    user = row.user
    if user is None:
        _log_key_rejection("user_missing", row.key_prefix)
        raise _invalid_api_key()
    if not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"code": "USER_INACTIVE", "message": "账号已停用"},
        )

    limiter.hit(
        str(row.id),
        "integration",
        max_requests=INTEGRATION_RATE_LIMIT_MAX,
        window_seconds=INTEGRATION_RATE_LIMIT_WINDOW_SECONDS,
    )

    _touch_last_used(db, row, request)
    return row


def _touch_last_used(
    db: Session, api_key: IntegrationApiKey, request: Request | None
) -> None:
    """单条条件 UPDATE；仅当实际命中行时才 commit。"""
    client_ip = get_client_ip(request) if request is not None else None
    now = datetime.now(timezone.utc)
    cutoff = now - timedelta(seconds=LAST_USED_THROTTLE_SECONDS)
    updated = (
        db.query(IntegrationApiKey)
        .filter(
            IntegrationApiKey.id == api_key.id,
            or_(
                IntegrationApiKey.last_used_at.is_(None),
                IntegrationApiKey.last_used_at < cutoff,
            ),
        )
        .update(
            {"last_used_at": now, "last_used_ip": client_ip},
            synchronize_session=False,
        )
    )
    if updated:
        db.commit()


def effective_scopes(
    user: User, api_key: IntegrationApiKey | None = None
) -> set[str]:
    """有效 Scope = 角色等级允许的 Scope（纯 JWT）∩ Key scopes（有 Key 时）。

    每次请求实时计算，不使用权限缓存：角色降级、Key scopes 收缩、
    吊销/停用均在下一个请求立即生效。
    """
    level = ROLE_HIERARCHY.get(getattr(user, "role", None), 0)
    role_scopes = {
        scope for scope, min_level in SCOPE_MIN_LEVEL.items() if min_level <= level
    }
    if api_key is None:
        return role_scopes
    return role_scopes & set(api_key.scopes or [])
