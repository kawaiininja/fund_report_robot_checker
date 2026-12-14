"""Channel L 按需运行工作进程 —— 独立进程执行 queued 台账行

运行方式：``python -m app.workers.channel_l_worker``（compose 服务 channel-l-worker）。

职责（Task 8 锁定）：
- 认领：SELECT ... FOR UPDATE SKIP LOCKED 取最早 queued 行，同一事务写入
  running + worker_id + lease_until + last_heartbeat_at（多副本互不抢行）；
- 执行：经 _MODE_EXECUTORS 按技能模式分发；filter 调 runtime._execute_filter_run、
  discover 调 runtime._execute_discover_run（Task 9 注册；本模块绝不渲染
  prompt / 不调 LLM client）；
- 租约：执行期间看门狗协程周期性续租（lease_until / last_heartbeat_at，
  独立会话条件 UPDATE，不干扰执行器会话）；发现运行被取消则取消执行任务
  （asyncio 协作式取消，不杀进程），落 cancelled 终态并清租约；
- 开关：认领时复读 audit_channel_l_ondemand_enabled，禁用则认领行直接
  failed / ondemand_disabled（不挂起）；运行中不打断；
- 恢复：启动 + 周期 tick，租约过期的 running 行重新入队（attempt_count+1），
  超过 MAX_ATTEMPTS 转 failed；每次失败递增 attempt_count 并写错误摘要；
- 留存：启动 + 每小时删除 created_at 超过 180 天的终态运行，每报告至少保留
  最新 20 条；audit_issue.skill_run_id 由 FK ON DELETE SET NULL 置空；
- --check：连接 DB + 读配置后退出（compose healthcheck 用，无 HTTP 端点）。

导入安全：模块级仅常量与函数定义，无任何副作用；入口在 main() / __main__ 守卫内。
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import os
import signal
import socket
import time
from contextlib import suppress
from datetime import datetime, timedelta, timezone

from sqlalchemy import update as sa_update

from ..models.models import AuditSkill, AuditSkillRun
from ..services import channel_l_runtime as rt

logger = logging.getLogger(__name__)

# ---- 可调参数（常量即配置，保持简单）----
DEFAULT_POLL_INTERVAL_SEC = 2.0  # 空转时认领轮询间隔
LEASE_SECONDS = 300  # 认领租约时长（看门狗周期续租）
HEARTBEAT_INTERVAL_SEC = 10.0  # 心跳/续租间隔
RECOVERY_INTERVAL_SEC = 60.0  # 僵死恢复 tick 间隔
RETENTION_INTERVAL_SEC = 3600.0  # 留存清理 tick 间隔
MAX_ATTEMPTS = 3  # 僵死重入队上限（超过转 failed）
RETENTION_DAYS = 180  # 运行台账保留天数
RETENTION_MIN_KEEP_PER_REPORT = 20  # 每报告至少保留的最新条数

_ACTIVE_TRIGGERS = ("robot", "api")
_TERMINAL_STATUSES = ("succeeded", "partial", "failed", "cancelled")


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _default_session_factory():
    """worker 专用会话工厂（绝不使用 API 请求会话）；测试注入自己的工厂。"""
    from ..core.database import SessionLocal

    return SessionLocal


def _default_worker_id() -> str:
    return f"channel-l-worker-{socket.gethostname()}-{os.getpid()}"


# ---------------------------------------------------------------------------
# 失败入账（每次失败：attempt_count+1 + 错误摘要）
# ---------------------------------------------------------------------------


def _mark_failed(db, run: AuditSkillRun, error_code: str, message: str) -> AuditSkillRun:
    summary = dict(run.result_summary or {})
    summary["error_code"] = error_code
    summary["error"] = message[:500]
    run.result_summary = summary
    run.status = "failed"
    run.error_message = message[:2000]
    run.finished_at = _now()
    run.lease_until = None
    run.attempt_count = (run.attempt_count or 0) + 1
    db.commit()
    logger.warning(
        "[ChannelL worker] 运行失败 run_id=%s error_code=%s attempt=%s",
        run.id,
        error_code,
        run.attempt_count,
    )
    return run


# ---------------------------------------------------------------------------
# 认领（claim）
# ---------------------------------------------------------------------------


def claim_next_run(
    db,
    worker_id: str,
    *,
    lease_seconds: int = LEASE_SECONDS,
) -> AuditSkillRun | None:
    """认领最早一条 queued 按需运行；同一事务写入 running + 租约字段。

    - SELECT ... FOR UPDATE SKIP LOCKED：PG 下多副本互不抢同一行
      （SQLite 无行锁，单连接测试环境等价于顺序认领）；
    - 已取消的 queued 行天然被 status 过滤跳过（不标记、不复活）；
    - 认领时复读 ondemand 开关：禁用 → 该行直接 failed / ondemand_disabled，
      返回 None（不挂起）；
    - 零 LLM 模式（SERVER_ZERO_LLM_MODE is True）：写 running 之前终止 →
      该行直接 failed / zero_llm_mode，返回 None（预排队行不执行、不挂起）。
    """
    run = (
        db.query(AuditSkillRun)
        .filter(
            AuditSkillRun.status == "queued",
            AuditSkillRun.trigger.in_(_ACTIVE_TRIGGERS),
        )
        .order_by(AuditSkillRun.created_at.asc())
        .with_for_update(skip_locked=True)
        .first()
    )
    if run is None:
        return None

    # 开关在认领时复读（配置变更后仍排队的旧行不执行、不挂起）
    if not rt.read_ondemand_enabled(db):
        _mark_failed(
            db,
            run,
            "ondemand_disabled",
            f"通道 L 按需运行已禁用（{rt.ONDEMAND_FLAG_KEY}=false），认领即终止",
        )
        return None

    # 零 LLM 模式（FR-M6）：写入 running/租约之前终止 —— 预排队行不执行、
    # 不挂起。显式 is True：测试以 MagicMock / 缺属性 settings 替换。
    if getattr(rt.settings, "SERVER_ZERO_LLM_MODE", False) is True:
        _mark_failed(
            db,
            run,
            "zero_llm_mode",
            f"{rt._ERROR_CODE_MESSAGES['zero_llm_mode']}，认领即终止",
        )
        return None

    now = _now()
    run.status = "running"
    run.worker_id = worker_id
    run.lease_until = now + timedelta(seconds=lease_seconds)
    run.last_heartbeat_at = now
    run.started_at = now
    db.commit()
    logger.info(
        "[ChannelL worker] 认领运行 run_id=%s worker_id=%s lease_until=%s",
        run.id,
        worker_id,
        run.lease_until,
    )
    return run


# ---------------------------------------------------------------------------
# 执行分发（Task 9 只需在 _MODE_EXECUTORS 注册 discover）
# ---------------------------------------------------------------------------


async def _run_filter(db, run: AuditSkillRun) -> AuditSkillRun:
    """filter 执行器：运行时唯一入口（调用时动态解析，便于测试替换）。"""
    return await rt._execute_filter_run(db, run)


async def _run_discover(db, run: AuditSkillRun) -> AuditSkillRun:
    """discover 执行器：运行时唯一入口（Task 9；调用时动态解析，便于测试替换）。"""
    return await rt._execute_discover_run(db, run)


_MODE_EXECUTORS = {
    "filter": _run_filter,
    "discover": _run_discover,
}


async def _lease_watchdog(
    exec_task: asyncio.Task,
    run_id,
    worker_id: str,
    *,
    session_factory,
    interval: float,
    lease_seconds: int,
) -> None:
    """执行期间周期续租 + 取消合作（独立会话，条件 UPDATE 不干扰执行器会话）。

    - 每次 tick：仅当行仍为 running 且归属本 worker 时续租；
    - rowcount==0（行已推进/易主）：复读状态，cancelled → 协作取消执行任务
      （停止派发新 LLM 调用，最坏延迟一个心跳周期，不杀进程）。
    """
    while True:
        await asyncio.sleep(interval)
        if exec_task.done():
            return
        try:
            with session_factory() as hdb:
                now = _now()
                stmt = (
                    sa_update(AuditSkillRun)
                    .where(
                        AuditSkillRun.id == run_id,
                        AuditSkillRun.status == "running",
                        AuditSkillRun.worker_id == worker_id,
                    )
                    .values(
                        lease_until=now + timedelta(seconds=lease_seconds),
                        last_heartbeat_at=now,
                    )
                )
                result = hdb.execute(stmt)
                hdb.commit()
                if result.rowcount == 0:
                    current = hdb.get(AuditSkillRun, run_id)
                    status = current.status if current is not None else None
                    if status == "cancelled":
                        logger.info(
                            "[ChannelL worker] 运行已取消，停止执行 run_id=%s", run_id
                        )
                        exec_task.cancel()
                    return  # 终态/取消/易主：看门狗退出
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("[ChannelL worker] 心跳续租异常 run_id=%s", run_id)


async def execute_claimed_run(
    db,
    run: AuditSkillRun,
    worker_id: str,
    *,
    session_factory=None,
    heartbeat_interval: float = HEARTBEAT_INTERVAL_SEC,
    lease_seconds: int = LEASE_SECONDS,
) -> AuditSkillRun:
    """执行已认领运行：模式分发 + 心跳看门狗 + 终态收尾（清租约）。

    db 必须是 worker 自己 SessionLocal 构造的会话（调用约定见 runtime）。
    """
    session_factory = session_factory or _default_session_factory()
    run_id = run.id

    skill = db.get(AuditSkill, run.skill_id)
    mode = (skill.mode or "") if skill is not None else ""
    executor = _MODE_EXECUTORS.get(mode)
    if executor is None:
        return _mark_failed(db, run, "unknown_mode", f"技能模式无执行器: {mode!r}")

    exec_task = asyncio.create_task(executor(db, run))
    watchdog = asyncio.create_task(
        _lease_watchdog(
            exec_task,
            run_id,
            worker_id,
            session_factory=session_factory,
            interval=heartbeat_interval,
            lease_seconds=lease_seconds,
        )
    )
    try:
        await exec_task
    except asyncio.CancelledError:
        # 看门狗发现运行被取消（协作式取消）：丢弃未提交局部状态，落 cancelled 终态
        db.rollback()
        fresh = db.get(AuditSkillRun, run_id)
        if fresh is not None and fresh.status == "cancelled":
            progress = dict(fresh.progress or {})
            progress["message"] = "cancelled"
            fresh.progress = progress
            fresh.lease_until = None
            db.commit()
            logger.info("[ChannelL worker] 运行落取消终态 run_id=%s", run_id)
            return fresh
        raise  # 外部关闭取消：抛出，租约过期由恢复路径接管
    except Exception as exc:  # 执行器异常 → failed + 错误摘要 + attempt_count+1
        db.rollback()
        fresh = db.get(AuditSkillRun, run_id)
        if fresh is not None and fresh.status == "running":
            return _mark_failed(
                db, fresh, "worker_exception", f"{type(exc).__name__}: {exc}"
            )
        return fresh if fresh is not None else run
    finally:
        watchdog.cancel()
        with suppress(asyncio.CancelledError):
            await watchdog

    # 正常终态（执行器已 commit）：清租约，保留 worker_id/心跳供审计
    run.lease_until = None
    db.commit()
    logger.info(
        "[ChannelL worker] 执行结束 run_id=%s status=%s worker_id=%s",
        run.id,
        run.status,
        worker_id,
    )
    return run


# ---------------------------------------------------------------------------
# 僵死恢复（startup + 周期 tick）
# ---------------------------------------------------------------------------


def recover_stale_runs(db, *, max_attempts: int = MAX_ATTEMPTS, now: datetime | None = None):
    """租约过期的 running 行（worker 已死）：重入队或转 failed。

    attempt_count+1 后仍不超过 max_attempts → queued（清租约/归属）；
    超过 → failed / attempts_exhausted。两种路径都写错误摘要。
    """
    now = now or _now()
    stale = (
        db.query(AuditSkillRun)
        .filter(
            AuditSkillRun.status == "running",
            AuditSkillRun.trigger.in_(_ACTIVE_TRIGGERS),
            AuditSkillRun.lease_until.isnot(None),
            AuditSkillRun.lease_until < now,
        )
        .all()
    )
    stats = {"requeued": 0, "failed": 0}
    for run in stale:
        new_count = (run.attempt_count or 0) + 1
        if new_count > max_attempts:
            summary = dict(run.result_summary or {})
            summary["error_code"] = "attempts_exhausted"
            summary["error"] = (
                f"worker 租约过期且重试次数耗尽（{new_count - 1}/{max_attempts}）"
            )
            run.result_summary = summary
            run.status = "failed"
            run.error_message = summary["error"]
            run.finished_at = now
            run.lease_until = None
            run.attempt_count = new_count
            stats["failed"] += 1
            logger.warning(
                "[ChannelL worker] 僵死运行转 failed run_id=%s attempts=%s",
                run.id,
                new_count,
            )
        else:
            summary = dict(run.result_summary or {})
            summary["last_error_code"] = "lease_expired"
            summary["last_error"] = (
                f"worker {run.worker_id} 租约过期，重新入队（第 {new_count} 次尝试）"
            )
            run.result_summary = summary
            run.status = "queued"
            run.worker_id = None
            run.lease_until = None
            run.attempt_count = new_count
            stats["requeued"] += 1
            logger.warning(
                "[ChannelL worker] 僵死运行重新入队 run_id=%s attempt=%s",
                run.id,
                new_count,
            )
    if stale:
        db.commit()
    return stats


# ---------------------------------------------------------------------------
# 留存清理（startup + 每小时 tick）
# ---------------------------------------------------------------------------


def purge_old_runs(
    db,
    *,
    retention_days: int = RETENTION_DAYS,
    keep_min: int = RETENTION_MIN_KEEP_PER_REPORT,
    now: datetime | None = None,
) -> int:
    """删除超过 retention_days 的终态运行，每报告始终保留最新 >=keep_min 条。

    只删终态行（绝不碰 queued/running）；audit_issue.skill_run_id 由
    FK ON DELETE SET NULL 置空，绝不级联删除 issue。
    """
    now = now or _now()
    cutoff = now - timedelta(days=retention_days)
    report_ids = [
        row[0]
        for row in db.query(AuditSkillRun.report_id)
        .filter(AuditSkillRun.created_at < cutoff)
        .distinct()
        .all()
    ]
    deleted = 0
    for report_id in report_ids:
        keep_ids = {
            row[0]
            for row in db.query(AuditSkillRun.id)
            .filter(AuditSkillRun.report_id == report_id)
            .order_by(AuditSkillRun.created_at.desc())
            .limit(keep_min)
            .all()
        }
        query = db.query(AuditSkillRun).filter(
            AuditSkillRun.report_id == report_id,
            AuditSkillRun.created_at < cutoff,
            AuditSkillRun.status.in_(_TERMINAL_STATUSES),
        )
        if keep_ids:
            query = query.filter(~AuditSkillRun.id.in_(keep_ids))
        deleted += query.delete(synchronize_session=False)
    if deleted:
        db.commit()
        logger.info("[ChannelL worker] 留存清理删除运行 %s 条", deleted)
    return deleted


# ---------------------------------------------------------------------------
# --check 模式（compose healthcheck；无 HTTP 端点）
# ---------------------------------------------------------------------------


def check_connectivity(*, session_factory=None) -> bool:
    """连接 DB + 读配置；成功 True（退出码 0），失败 False（退出码 1）。"""
    from sqlalchemy import text

    try:
        factory = session_factory or _default_session_factory()
        with factory() as db:
            db.execute(text("SELECT 1"))
            enabled = rt.read_ondemand_enabled(db)
        logger.info(
            "[ChannelL worker] check OK: db reachable, ondemand_enabled=%s", enabled
        )
        return True
    except Exception:
        logger.exception("[ChannelL worker] check FAILED")
        return False


# ---------------------------------------------------------------------------
# 主循环
# ---------------------------------------------------------------------------


async def run_worker(
    *,
    worker_id: str | None = None,
    poll_interval: float = DEFAULT_POLL_INTERVAL_SEC,
    session_factory=None,
    stop_event: asyncio.Event | None = None,
    max_runs: int | None = None,
) -> int:
    """认领-执行主循环；返回已处理运行数。SIGTERM/SIGINT 经 stop_event 优雅退出
    （停止认领新行，在途运行执行完毕后退出；进程被强杀时由租约过期恢复接管）。"""
    worker_id = worker_id or _default_worker_id()
    factory = session_factory or _default_session_factory()
    stop_event = stop_event or asyncio.Event()
    processed = 0

    # 启动 tick：僵死恢复 + 留存清理
    with factory() as db:
        recover_stale_runs(db)
        purge_old_runs(db)
    last_recovery = last_retention = time.monotonic()
    logger.info("[ChannelL worker] 启动 worker_id=%s poll=%.1fs", worker_id, poll_interval)

    while not stop_event.is_set():
        claimed = False
        try:
            with factory() as db:
                run = claim_next_run(db, worker_id)
                if run is not None:
                    claimed = True
                    await execute_claimed_run(
                        db, run, worker_id, session_factory=factory
                    )
                    processed += 1
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("[ChannelL worker] 认领/执行循环异常 worker_id=%s", worker_id)

        if max_runs is not None and processed >= max_runs:
            break

        now_mono = time.monotonic()
        # 周期 tick 与认领循环同等防护：瞬时 DB 故障不拖垮 worker 进程。
        # 已知取舍：tick 只在执行间隙触发 —— 一次长运行会推迟本进程对其他
        # worker 僵死行的恢复（恢复节奏受执行时长影响）；多副本部署时由
        # 其他副本的 tick 兜底，单副本时最坏延迟 = 在途运行剩余时长 + tick 间隔
        try:
            if now_mono - last_recovery >= RECOVERY_INTERVAL_SEC:
                with factory() as db:
                    recover_stale_runs(db)
                last_recovery = now_mono
            if now_mono - last_retention >= RETENTION_INTERVAL_SEC:
                with factory() as db:
                    purge_old_runs(db)
                last_retention = now_mono
        except Exception:
            logger.exception("[ChannelL worker] 周期 tick 异常 worker_id=%s", worker_id)

        if not claimed:
            # 可中断 sleep：stop_event 置位即醒
            with suppress(asyncio.TimeoutError):
                await asyncio.wait_for(stop_event.wait(), timeout=poll_interval)

    logger.info(
        "[ChannelL worker] 停止 worker_id=%s processed=%s", worker_id, processed
    )
    return processed


async def _amain(args) -> None:
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        with suppress(NotImplementedError):  # 非 Unix 平台无 add_signal_handler
            loop.add_signal_handler(sig, stop.set)
    await run_worker(
        poll_interval=args.poll_interval,
        stop_event=stop,
        max_runs=1 if args.once else None,
    )


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        prog="channel_l_worker", description="Channel L 按需运行工作进程"
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="连接 DB + 读配置后退出（healthcheck 用）",
    )
    parser.add_argument(
        "--poll-interval",
        type=float,
        default=DEFAULT_POLL_INTERVAL_SEC,
        help="空转时认领轮询间隔（秒）",
    )
    parser.add_argument(
        "--once", action="store_true", help="处理至多一条运行后退出（调试用）"
    )
    args = parser.parse_args(argv)
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
    if args.check:
        return 0 if check_connectivity() else 1
    asyncio.run(_amain(args))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
