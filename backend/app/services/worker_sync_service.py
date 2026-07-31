"""多 worker 缓存刷新协议 —— 规则发布后确保所有 worker 感知并刷新内存快照。

依据：docs/规则统一治理实施方案-策略A.md §6.3

流程：
1. 规则发布事务提交 → 递增 ruleset_revision.revision
2. 发布 Redis 消息 rules.reload {revision}
3. 每个 worker 收到消息后 reload UFA AST 快照
4. worker 更新 rule_worker_heartbeat（loaded_revision / rules_loaded / heartbeat_at）
5. 发布 API 等待 5s 确认窗口，检查活跃 worker 是否全部 loaded_revision >= target

降级路径：
- Redis 不可用或广播遗漏（外部脚本只递增 revision 不广播）：worker 每 30s 轮询 ruleset_revision 兜底
- DB 加载失败：保留旧快照（§6.3.3）
- 心跳表不可写：本地继续服务，发布 API 降级为 202 Accepted
"""
from __future__ import annotations

import os
import socket
import threading
import time
import uuid
from datetime import datetime, timezone
from typing import Any

from sqlalchemy.orm import Session

from app.core.database import SessionLocal
from app.models.models import RuleWorkerHeartbeat, RulesetRevision


# 全局 worker_id（启动时生成）
_WORKER_ID: str | None = None
_WORKER_ID_LOCK = threading.Lock()


def get_worker_id() -> str:
    """获取当前 worker 的唯一 ID（hostname + pid + boot_time）。"""
    global _WORKER_ID
    if _WORKER_ID is None:
        with _WORKER_ID_LOCK:
            if _WORKER_ID is None:
                _WORKER_ID = f"{socket.gethostname()}-pid{os.getpid()}-{int(time.time())}"
    return _WORKER_ID


def upsert_heartbeat(
    db: Session,
    *,
    loaded_revision: int,
    rules_loaded: bool,
    rules_source: str,
    parse_error_count: int = 0,
    error_summary: str | None = None,
) -> RuleWorkerHeartbeat:
    """更新当前 worker 的心跳记录。"""
    worker_id = get_worker_id()
    hb = db.query(RuleWorkerHeartbeat).filter(
        RuleWorkerHeartbeat.worker_id == worker_id
    ).first()

    now = datetime.now(timezone.utc)
    if hb is None:
        hb = RuleWorkerHeartbeat(
            worker_id=worker_id,
            loaded_revision=loaded_revision,
            rules_loaded=rules_loaded,
            rules_source=rules_source,
            parse_error_count=parse_error_count,
            last_reload_at=now,
            heartbeat_at=now,
            error_summary=error_summary,
        )
        db.add(hb)
    else:
        hb.loaded_revision = loaded_revision
        hb.rules_loaded = rules_loaded
        hb.rules_source = rules_source
        hb.parse_error_count = parse_error_count
        hb.last_reload_at = now
        hb.heartbeat_at = now
        hb.error_summary = error_summary

    db.commit()
    return hb


def update_heartbeat_only(db: Session) -> None:
    """仅更新心跳时间（不 reload，用于定时保活）。"""
    worker_id = get_worker_id()
    hb = db.query(RuleWorkerHeartbeat).filter(
        RuleWorkerHeartbeat.worker_id == worker_id
    ).first()
    now = datetime.now(timezone.utc)
    if hb is None:
        hb = RuleWorkerHeartbeat(
            worker_id=worker_id,
            loaded_revision=0,
            rules_loaded=False,
            heartbeat_at=now,
        )
        db.add(hb)
    else:
        hb.heartbeat_at = now
    db.commit()


def get_active_workers(db: Session, *, max_age_seconds: int = 60) -> list[RuleWorkerHeartbeat]:
    """获取活跃 worker（heartbeat_at 在 max_age_seconds 内）。"""
    from datetime import timedelta
    cutoff = datetime.now(timezone.utc) - timedelta(seconds=max_age_seconds)
    return db.query(RuleWorkerHeartbeat).filter(
        RuleWorkerHeartbeat.heartbeat_at >= cutoff
    ).all()


def check_worker_revision_consistency(
    db: Session, target_revision: int, *, max_age_seconds: int = 60
) -> dict[str, Any]:
    """检查所有活跃 worker 是否已加载到目标 revision。

    返回 {
        "all_consistent": bool,
        "active_count": int,
        "consistent_count": int,
        "inconsistent_workers": [{"worker_id": ..., "loaded_revision": ...}],
    }
    """
    active = get_active_workers(db, max_age_seconds=max_age_seconds)
    inconsistent = [
        {"worker_id": w.worker_id, "loaded_revision": w.loaded_revision}
        for w in active if w.loaded_revision < target_revision
    ]
    return {
        "all_consistent": len(inconsistent) == 0,
        "active_count": len(active),
        "consistent_count": len(active) - len(inconsistent),
        "inconsistent_workers": inconsistent,
    }


# ---- Redis pub/sub 广播 ----

_RELOAD_CHANNEL = "rules.reload"


def broadcast_reload(revision: int) -> bool:
    """发布规则刷新消息到 Redis。

    Redis 不可用时返回 False（调用方应降级为轮询）。
    """
    try:
        from app.core.redis_client import get_redis
        redis = get_redis()
        if redis is None:
            return False
        redis.publish(_RELOAD_CHANNEL, str(revision))
        return True
    except Exception:
        return False


# ---- worker 端监听 ----

_listener_thread: threading.Thread | None = None
_redis_thread: threading.Thread | None = None
_listener_stop = threading.Event()
_POLL_INTERVAL = 30  # 轮询 ruleset_revision 间隔（秒）


def start_reload_listener() -> None:
    """启动后台线程监听规则刷新。

    两条通道并行：
    - Redis pub/sub（快速通道，收到 rules.reload 消息立即 reload）
    - 30s 轮询 ruleset_revision（兜底通道，始终运行）

    轮询必须常驻：notify_rules_changed 等外部进程只递增 revision 不广播，
    若仅在 Redis 不可用时才轮询，Redis 正常时规则变更将永远感知不到。
    线程为 daemon，随主进程退出。
    """
    global _listener_thread, _redis_thread
    if _listener_thread is not None and _listener_thread.is_alive():
        return  # 已启动

    _listener_stop.clear()
    _listener_thread = threading.Thread(target=_poll_loop, daemon=True)
    _listener_thread.start()
    _redis_thread = threading.Thread(target=_redis_loop, daemon=True)
    _redis_thread.start()


def stop_reload_listener() -> None:
    """停止监听线程。"""
    global _listener_stop
    _listener_stop.set()


def _poll_loop() -> None:
    """兜底轮询：每 30s 比对 ruleset_revision，变化时 reload；顺带维持心跳。"""
    while not _listener_stop.is_set():
        _poll_revision_change()
        _listener_stop.wait(_POLL_INTERVAL)


def _redis_loop() -> None:
    """Redis 订阅循环：连接期间阻塞收消息，断开后等待重试。"""
    while not _listener_stop.is_set():
        try:
            _try_redis_subscribe()
        except Exception:
            pass
        _listener_stop.wait(_POLL_INTERVAL)


def _try_redis_subscribe() -> bool:
    """尝试 Redis pub/sub 订阅。成功返回 True。"""
    try:
        from app.core.redis_client import get_redis
        redis = get_redis()
        if redis is None:
            return False

        pubsub = redis.pubsub()
        pubsub.subscribe(_RELOAD_CHANNEL)

        while not _listener_stop.is_set():
            msg = pubsub.get_message(timeout=1.0)
            if msg and msg.get("type") == "message":
                revision_str = msg.get("data", b"").decode("utf-8") if isinstance(msg.get("data"), bytes) else str(msg.get("data", ""))
                try:
                    revision = int(revision_str)
                    _do_reload(revision)
                except ValueError:
                    pass
        pubsub.close()
        return True
    except Exception:
        return False


def _poll_revision_change() -> None:
    """轮询 ruleset_revision，发现变化时 reload；每次轮询顺带更新心跳时间。"""
    try:
        db = SessionLocal()
        try:
            rev = db.query(RulesetRevision).filter(RulesetRevision.id == 1).first()
            current = rev.revision if rev else 0
            last = getattr(_poll_revision_change, "_last_polled_revision", None)
            if last is not None and current > last:
                _do_reload(current)
            elif last is None:
                # 首次轮询：快照即启动时从 DB 加载的当前 revision，直接登记
                upsert_heartbeat(
                    db,
                    loaded_revision=current,
                    rules_loaded=True,
                    rules_source="db",
                )
            else:
                update_heartbeat_only(db)
            _poll_revision_change._last_polled_revision = current
        finally:
            db.close()
    except Exception:
        pass


def _do_reload(revision: int) -> None:
    """执行 reload 并更新心跳。"""
    from app.services.ufa.rules_manager import get_ufa_rules_manager
    from app.services import text_audit_config_service

    # 先清理通道 C 快照缓存，确保即使 UFA reload 抛异常也已失效
    text_audit_config_service.invalidate()

    manager = get_ufa_rules_manager()
    try:
        result = manager.reload()
        rules_loaded = result.get("success", False)
        parse_errors = len(result.get("parse_errors", []))
        rules_source = result.get("rules_source", "db")
    except Exception:
        rules_loaded = False
        parse_errors = 0
        rules_source = "unknown"

    try:
        db = SessionLocal()
        try:
            upsert_heartbeat(
                db,
                loaded_revision=revision,
                rules_loaded=rules_loaded,
                rules_source=rules_source,
                parse_error_count=parse_errors,
            )
        finally:
            db.close()
    except Exception:
        pass  # 心跳写失败不影响服务


# ---- API 辅助 ----

def get_workers_status(db: Session) -> list[dict[str, Any]]:
    """获取所有 worker 状态（用于 GET /api/rules/workers）。"""
    workers = db.query(RuleWorkerHeartbeat).order_by(
        RuleWorkerHeartbeat.heartbeat_at.desc()
    ).all()
    return [
        {
            "worker_id": w.worker_id,
            "loaded_revision": w.loaded_revision,
            "rules_loaded": w.rules_loaded,
            "rules_source": w.rules_source,
            "parse_error_count": w.parse_error_count,
            "last_reload_at": w.last_reload_at.isoformat() if w.last_reload_at else None,
            "heartbeat_at": w.heartbeat_at.isoformat() if w.heartbeat_at else None,
            "error_summary": w.error_summary,
        }
        for w in workers
    ]


def get_target_revision(db: Session) -> int:
    """获取当前目标 revision（ruleset_revision 表中的值）。"""
    rev = db.query(RulesetRevision).filter(RulesetRevision.id == 1).first()
    return rev.revision if rev else 0
