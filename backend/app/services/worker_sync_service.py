"""多 worker 缓存刷新协议 —— 规则发布后确保所有 worker 感知并刷新内存快照。

依据：docs/规则统一治理实施方案-策略A.md §6.3

流程：
1. 规则发布事务提交 → 递增 ruleset_revision.revision
2. 发布 Redis 消息 rules.reload {revision}
3. 每个 worker 收到消息后 reload UFA AST 快照
4. worker 更新 rule_worker_heartbeat（loaded_revision / rules_loaded / heartbeat_at）
5. 发布 API 等待 5s 确认窗口，检查活跃 worker 是否全部 loaded_revision >= target

降级路径：
- Redis 不可用：worker 每 30s 轮询 ruleset_revision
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
_listener_stop = threading.Event()
_POLL_INTERVAL = 30  # Redis 不可用时轮询间隔（秒）


def start_reload_listener() -> None:
    """启动后台线程监听 Redis rules.reload 消息。

    收到消息后调用 UFARulesManager.reload() 刷新内存快照。
    Redis 不可用时降级为 30s 轮询 ruleset_revision。
    线程为 daemon，随主进程退出。
    """
    global _listener_thread, _listener_stop
    if _listener_thread is not None and _listener_thread.is_alive():
        return  # 已启动

    _listener_stop.clear()
    _listener_thread = threading.Thread(target=_reload_listener_loop, daemon=True)
    _listener_thread.start()


def stop_reload_listener() -> None:
    """停止监听线程。"""
    global _listener_stop
    _listener_stop.set()


def _reload_listener_loop() -> None:
    """监听循环：优先 Redis pub/sub，降级轮询。"""
    from app.services.ufa.rules_manager import get_ufa_rules_manager

    last_known_revision = 0

    while not _listener_stop.is_set():
        try:
            # 尝试 Redis pub/sub
            redis_ok = _try_redis_subscribe()
            if not redis_ok:
                # Redis 不可用，降级轮询
                _poll_revision_change()
        except Exception:
            pass

        # 无论 Redis 还是轮询，都 sleep 一小段避免 CPU 空转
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
    """轮询 ruleset_revision，发现变化时 reload。"""
    try:
        db = SessionLocal()
        try:
            rev = db.query(RulesetRevision).filter(RulesetRevision.id == 1).first()
            current = rev.revision if rev else 0
            global _last_polled_revision
            if hasattr(_poll_revision_change, "_last_polled_revision"):
                if current > _poll_revision_change._last_polled_revision:
                    _do_reload(current)
            _poll_revision_change._last_polled_revision = current
        finally:
            db.close()
    except Exception:
        pass


def _do_reload(revision: int) -> None:
    """执行 reload 并更新心跳。"""
    from app.services.ufa.rules_manager import get_ufa_rules_manager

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
