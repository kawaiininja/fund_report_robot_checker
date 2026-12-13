"""
基于 Redis 的分布式限流器（滑动窗口）
支持多 Worker / 多实例部署。Redis 不可用时降级放行并记录警告日志。
使用 Lua 脚本保证「检查计数 + 条件写入」原子性，消除 TOCTOU 竞态。
"""

import logging
import time
import uuid

from fastapi import HTTPException, Request, status

logger = logging.getLogger(__name__)

# Lua 脚本：原子滑动窗口限流
# KEYS[1] = bucket_key
# ARGV[1] = now (float string)
# ARGV[2] = cutoff (float string)
# ARGV[3] = member (唯一标识本次请求)
# ARGV[4] = max_requests (integer string)
# ARGV[5] = window_seconds + 1 (expire TTL, integer string)
#
# 返回: 当前窗口内请求数（含本次，若未超限则已写入）。
# 桶已满时不写入并返回 max_req + 1，保证调用方以 `count > max_requests`
# 判定拒绝：第 max_requests 次写入并放行，第 max_requests + 1 次起拒绝。
_RATE_LIMIT_LUA = """
local bucket = KEYS[1]
local now = tonumber(ARGV[1])
local cutoff = tonumber(ARGV[2])
local member = ARGV[3]
local max_req = tonumber(ARGV[4])
local ttl = tonumber(ARGV[5])

redis.call('ZREMRANGEBYSCORE', bucket, 0, cutoff)
local count = redis.call('ZCARD', bucket)

if count < max_req then
    redis.call('ZADD', bucket, now, member)
    redis.call('EXPIRE', bucket, ttl)
    count = count + 1
else
    count = max_req + 1
end

return count
"""


class RedisRateLimiter:
    def hit(self, key: str, scope: str, max_requests: int, window_seconds: float) -> None:
        try:
            from .redis_client import get_redis
            r = get_redis()
        except Exception:
            # Redis 不可用：降级放行，记录警告（不再静默）
            logger.warning("Redis 不可用，限流降级放行: scope=%s key=%s", scope, key)
            return

        try:
            now = time.time()
            cutoff = now - window_seconds
            bucket_key = f"rate_limit:{scope}:{key}"
            member = f"{now}:{uuid.uuid4().hex[:8]}"

            # 原子操作：仅在未超限时才写入计数
            count = r.eval(
                _RATE_LIMIT_LUA, 1,
                bucket_key,
                str(now), str(cutoff), member,
                str(max_requests), str(int(window_seconds) + 1),
            )

            # 超限时 Lua 不写入并返回 max_requests + 1
            if count > max_requests:
                # 获取最早请求时间以计算 Retry-After
                earliest = r.zrange(bucket_key, 0, 0, withscores=True)
                if earliest:
                    retry_after = max(1, int(window_seconds - (now - earliest[0][1])))
                else:
                    retry_after = int(window_seconds)
                raise HTTPException(
                    status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                    detail=f"请求过于频繁，请 {retry_after} 秒后重试",
                    headers={"Retry-After": str(retry_after)},
                )
        except HTTPException:
            raise
        except Exception:
            # Redis 命令执行失败（如连接中断）：降级放行 + 警告日志
            logger.warning("Redis 命令执行失败，限流降级放行: scope=%s key=%s", scope, key, exc_info=True)

    def clear(self, key: str, scope: str) -> None:
        try:
            from .redis_client import get_redis
            r = get_redis()
            r.delete(f"rate_limit:{scope}:{key}")
        except Exception:
            logger.warning("Redis 不可用，限流缓存清理跳过: scope=%s key=%s", scope, key)

limiter = RedisRateLimiter()


def get_client_ip(request: Request) -> str:
    """获取客户端 IP（默认不信任 X-Forwarded-For，防止伪造绕过限流）"""
    if request.client:
        return request.client.host
    return "unknown"
