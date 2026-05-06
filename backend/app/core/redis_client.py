"""Redis 客户端封装

用于任务进度等需要跨 Worker 共享的短期状态存储。
- 懒加载：首次调用 get_redis() 才创建连接池
- 连接失败时抛出清晰的 RuntimeError，调用方感知并记录
"""

from __future__ import annotations

import logging
from typing import Optional

import redis

from .config import settings

logger = logging.getLogger(__name__)

_redis_client: Optional[redis.Redis] = None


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
            logger.info("Redis 客户端初始化成功: %s", settings.REDIS_URL)
        except Exception as e:  # noqa: BLE001
            _redis_client = None
            logger.error("Redis 连接失败: %s (url=%s)", e, settings.REDIS_URL)
            raise RuntimeError(
                f"无法连接 Redis({settings.REDIS_URL}): {e}. "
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
