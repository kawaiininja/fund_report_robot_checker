"""Redis 客户端封装

用于任务进度等需要跨 Worker 共享的短期状态存储。
- 懒加载：首次调用 get_redis() 才创建连接池
- 连接失败时抛出清晰的 RuntimeError，调用方感知并记录
"""

from __future__ import annotations

import logging
from typing import Optional
from urllib.parse import urlparse, urlunparse

import redis

from .config import settings

logger = logging.getLogger(__name__)

_redis_client: Optional[redis.Redis] = None


def redact_redis_url(url: str) -> str:
    """Return a log-safe Redis URL with credentials removed."""
    parsed = urlparse(url)
    if parsed.username or parsed.password:
        host = parsed.hostname or ""
        port_part = f":{parsed.port}" if parsed.port else ""
        redacted_netloc = f":***@{host}{port_part}"
        return urlunparse(
            (parsed.scheme, redacted_netloc, parsed.path, parsed.params, parsed.query, parsed.fragment)
        )
    host = parsed.hostname or url
    port_part = f":{parsed.port}" if parsed.port else ""
    path = parsed.path or ""
    return f"{host}{port_part}{path}"


def get_redis() -> redis.Redis:
    """获取全局 Redis 客户端单例。

    使用 decode_responses=True，读写均为 str，便于直接 JSON 编解码。
    """
    global _redis_client
    if _redis_client is None:
        try:
            _redis_client = redis.Redis.from_url(
                settings.REDIS_URL,
                decode_responses=True,
                socket_connect_timeout=3,
                socket_timeout=3,
            )
            # 触发一次 PING，连接失败尽早暴露
            _redis_client.ping()
            logger.info("Redis 客户端初始化成功: %s", redact_redis_url(settings.REDIS_URL))
        except Exception as e:  # noqa: BLE001
            _redis_client = None
            safe_url = redact_redis_url(settings.REDIS_URL)
            logger.error("Redis 连接失败: %s (url=%s)", e, safe_url)
            raise RuntimeError(
                f"无法连接 Redis({safe_url}): {e}. "
                "请确认 REDIS_URL 配置以及 Redis 服务已启动。"
            ) from e
    return _redis_client


def reset_redis_client() -> None:
    """重置客户端（主要用于测试或配置热更新）"""
    global _redis_client
    if _redis_client is not None:
        try:
            _redis_client.close()
        except Exception:  # noqa: BLE001
            pass
    _redis_client = None
