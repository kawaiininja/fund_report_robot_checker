"""任务进度路由

任务进度存储基于 Redis（key: audit:task:{task_id}），支持多 Worker 共享。
对上游 reports.py 等调用方保持函数签名不变：
    init_task / update_task_progress / complete_task / fail_task
"""

from __future__ import annotations

import json
import logging
import uuid
from typing import Optional

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from ..core.config import settings
from ..core.data_access import require_report_access
from ..core.database import get_db
from ..core.redis_client import get_redis
from ..core.security import get_current_user
from ..models.models import AuditSession, User

logger = logging.getLogger(__name__)

router = APIRouter()

_KEY_PREFIX = "audit:task:"

# FR-M9：report_id 回填必须是「读取最新 JSON → 仅缺失时补写 → KEEPTTL 保存」的
# Redis 原子读改写；禁止用进入函数前的旧快照整对象覆盖并发写者的新值。
# 返回值：-2 数据损坏 / -1 键不存在 / 0 已有归属（未写入） / 1 已回填
_BACKFILL_REPORT_ID_LUA = """
local key = KEYS[1]
local report_id = ARGV[1]
local raw = redis.call('GET', key)
if not raw then
    return -1
end
if string.sub(raw, 1, 1) ~= '{' then
    return -2
end
local ok, data = pcall(cjson.decode, raw)
if not ok or type(data) ~= 'table' then
    return -2
end
local existing = data['report_id']
if existing ~= nil and existing ~= cjson.null and existing ~= '' then
    return 0
end
data['report_id'] = report_id
local empty_stages = type(data['stages']) == 'table' and next(data['stages']) == nil
if empty_stages then
    data['stages'] = nil
end
local patched = cjson.encode(data)
if empty_stages then
    patched = string.sub(patched, 1, -2) .. ',"stages":[]}'
end
redis.call('SET', key, patched, 'KEEPTTL')
return 1
"""

_BACKFILL_KEY_MISSING = -1
_BACKFILL_CORRUPT = -2

_DB_COMPLETED_STATUSES = frozenset({"待复核", "已完成", "审核完成"})
_DB_RUNNING_STATUSES = frozenset({"待提取", "审核中"})
_MAX_TASK_ERROR_CHARS = 4000


def _key(task_id: str) -> str:
    return f"{_KEY_PREFIX}{task_id}"


def _bound_task_error(error: Optional[str]) -> Optional[str]:
    text_val = (error or "").strip()
    return text_val[:_MAX_TASK_ERROR_CHARS] if text_val else None


def _audit_session_by_task_id(db: Session, task_id: str) -> Optional[AuditSession]:
    try:
        session_uuid = uuid.UUID(str(task_id))
    except (ValueError, TypeError, AttributeError):
        return None
    return db.query(AuditSession).filter(AuditSession.id == session_uuid).first()


def _empty_task(task_id: str) -> dict:
    return {
        "task_id": task_id,
        "status": "running",
        "current_stage": "init",
        "stages": [],
        "issues_found": 0,
        "error": None,
    }


def _read_task(task_id: str, *, raise_on_error: bool) -> Optional[dict]:
    try:
        raw = get_redis().get(_key(task_id))
    except Exception as e:  # noqa: BLE001
        logger.warning("Redis 读取任务失败 task_id=%s err=%s", task_id, e)
        if raise_on_error:
            raise
        return None
    if not raw:
        return None
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        logger.warning("任务数据损坏 task_id=%s", task_id)
        return None
    if not isinstance(parsed, dict):
        logger.warning("任务数据格式非法（非 JSON 对象）task_id=%s", task_id)
        return None
    return parsed


def _load(task_id: str) -> Optional[dict]:
    return _read_task(task_id, raise_on_error=False)


_DEFAULT_LOAD = _load


def _load_for_write(task_id: str) -> Optional[dict]:
    if _load is not _DEFAULT_LOAD:
        return _load(task_id)
    return _read_task(task_id, raise_on_error=True)


def _save(task_id: str, data: dict) -> None:
    try:
        get_redis().set(
            _key(task_id),
            json.dumps(data, ensure_ascii=False),
            ex=settings.TASK_PROGRESS_TTL_SECONDS,
        )
    except Exception as e:  # noqa: BLE001
        logger.error("Redis 写入任务失败 task_id=%s err=%s", task_id, e)
        raise


@router.get("/tasks/{task_id}/progress")
async def get_progress(
    task_id: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """轮询审核任务进度（Redis 优先，支持 AuditSession 持久终态校准与降级）。"""
    task = _load(task_id)
    session = _audit_session_by_task_id(db, task_id)
    report_id = (
        (task.get("report_id") if task else None)
        or (str(session.report_id) if session is not None else None)
    )
    report = (
        require_report_access(db, current_user, report_id)
        if report_id
        else None
    )

    if task:
        result = dict(task)
        if report_id and not result.get("report_id"):
            result["report_id"] = str(report_id)
        if session is not None and session.completed_at is not None:
            result["status"] = "completed"
            result["current_stage"] = "done"
            result["error"] = None
            return result
        if (
            session is not None
            and session.completed_at is None
            and (session.pipeline_failed_at is not None or session.pipeline_error)
        ):
            result["status"] = "failed"
            result["error"] = _bound_task_error(
                session.pipeline_error or result.get("error") or "审核流水线执行失败"
            )
            return result
        return result

    if session is not None:
        error: str | None = None
        current_stage: str | None = None
        if session.completed_at is not None:
            status_val, current_stage = "completed", "done"
        elif session.pipeline_failed_at is not None or session.pipeline_error:
            status_val = "failed"
            error = _bound_task_error(session.pipeline_error or "审核流水线执行失败")
        elif report is not None and report.status in _DB_COMPLETED_STATUSES:
            status_val, current_stage = "completed", "done"
        elif report is not None and report.status in _DB_RUNNING_STATUSES:
            status_val = "running"
        else:
            status_val = "pending"
        return {
            "task_id": str(session.id),
            "report_id": str(session.report_id),
            "status": status_val,
            "current_stage": current_stage,
            "stages": [],
            "issues_found": 0,
            "error": error,
        }

    return {
        "task_id": task_id,
        "status": "pending",
        "current_stage": None,
        "stages": [],
        "issues_found": 0,
        "error": None,
    }


@router.get("/tasks/pipeline")
async def get_pipeline(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """批量处理流水线状态"""
    from ..services.pipeline_metrics import compute_batch_pipeline

    pipeline = compute_batch_pipeline(db)
    sessions = db.query(AuditSession).filter(AuditSession.completed_at.is_(None)).all()
    return {
        **pipeline,
        "active_tasks": [
            {
                "task_id": str(s.id),
                "report_id": str(s.report_id),
                "current_stage": "robot_audit",
                "progress": 0.5,
                "started_at": s.started_at.isoformat() if s.started_at else None,
            }
            for s in sessions
        ],
        "completed_today": pipeline["overview"]["completed"],
        "throughput_per_hour": 0,
        "throughput_data": [],
    }


@router.get("/tasks/events")
async def task_events(
    current_user: User = Depends(get_current_user),
):
    """SSE 实时活动推送"""
    from starlette.responses import StreamingResponse
    import json as _json

    async def event_stream():
        # 发送心跳
        yield f"event: heartbeat\ndata: {_json.dumps({'ts': 'now'})}\n\n"
        # 查询活跃任务
        from ..core.database import SessionLocal
        db = SessionLocal()
        try:
            active = db.query(AuditSession).filter(AuditSession.completed_at.is_(None)).count()
            yield f"event: status\ndata: {_json.dumps({'active_tasks': active})}\n\n"
        except Exception as e:
            logger.warning("SSE event_stream 查询失败: %s", e)
            yield f"event: error\ndata: {_json.dumps({'error': str(e)})}\n\n"
        finally:
            db.close()
        yield f"event: done\ndata: {_json.dumps({})}\n\n"

    return StreamingResponse(event_stream(), media_type="text/event-stream")


def _backfill_report_id(task_id: str, report_id: str) -> int:
    """Lua 原子回填任务归属；Redis 故障向上抛出（调用方按 best-effort 处理）。"""
    try:
        return int(
            get_redis().eval(
                _BACKFILL_REPORT_ID_LUA, 1, _key(task_id), report_id
            )
        )
    except Exception as e:  # noqa: BLE001
        logger.error("Redis 回填任务归属失败 task_id=%s err=%s", task_id, e)
        raise


def init_task(task_id: str, *, report_id: str | None = None) -> dict:
    """显式初始化任务条目。

    供 pipeline 入口调用，避免后续 fail_task / update_task_progress
    在 Redis 条目不存在时静默失效。若已存在则直接返回现有条目
    （仅在缺少 ``report_id`` 时以 Lua 读改写 + KEEPTTL 回填任务归属，
    绝不用旧快照覆盖并发写者的新值）。
    """
    if report_id:
        code = _backfill_report_id(task_id, report_id)
        if code not in (_BACKFILL_KEY_MISSING, _BACKFILL_CORRUPT):
            existing = _load(task_id)
            if existing is None:
                # Lua 已确认键存在但紧随其后的读失败：返回最小视图，不重建覆盖。
                data = _empty_task(task_id)
                data["report_id"] = report_id
                return data
            return existing
    existing = _load_for_write(task_id)
    if existing is not None:
        return existing
    data = _empty_task(task_id)
    if report_id:
        data["report_id"] = report_id
    _save(task_id, data)
    return data


def update_task_progress(
    task_id: str,
    stage: str,
    progress: float,
    issues_found: int = 0,
    *,
    extra: dict | None = None,
    report_id: str | None = None,
):
    """更新任务进度（供 services 层调用）

    Args:
        task_id: 任务 ID
        stage: 当前阶段名
        progress: 进度 0-1
        issues_found: 已发现问题数
        extra: 扩展数据（如子任务状态），合并到任务数据中
        report_id: 可选归属；Redis 键被淘汰后由 ``_empty_task()`` 重建时补写，
            已有归属保持不动
    """
    existing = _load_for_write(task_id)
    if existing is not None and existing.get("status") in ("completed", "failed"):
        return
    data = existing or _empty_task(task_id)
    if report_id and not data.get("report_id"):
        data["report_id"] = report_id
    data["status"] = "running"
    data["current_stage"] = stage
    data["issues_found"] = issues_found

    stages = data.get("stages") or []
    stage_names = [s.get("name") for s in stages]
    if stage in stage_names:
        idx = stage_names.index(stage)
        stages[idx]["progress"] = progress
    else:
        stages.append({"name": stage, "progress": progress})
    data["stages"] = stages

    # 合并扩展数据（子任务状态等），保护核心状态字段不被覆盖
    if extra:
        for key, value in extra.items():
            if key not in _PROTECTED_TASK_KEYS:
                data[key] = value

    _save(task_id, data)


_PROTECTED_TASK_KEYS = frozenset({
    "task_id", "report_id", "status", "current_stage", "stages", "issues_found", "error",
})


def complete_task(
    task_id: str, issues_found: int = 0, *, report_id: str | None = None
):
    """标记任务完成"""
    data = _load_for_write(task_id) or _empty_task(task_id)
    if report_id and not data.get("report_id"):
        data["report_id"] = report_id
    data["status"] = "completed"
    data["issues_found"] = issues_found
    data["current_stage"] = "done"
    _save(task_id, data)


def fail_task(task_id: str, error: str, *, report_id: str | None = None):
    """标记任务失败（如果条目不存在会先创建，避免静默失效）"""
    data = _load_for_write(task_id) or _empty_task(task_id)
    if data.get("status") == "completed":
        return
    if report_id and not data.get("report_id"):
        data["report_id"] = report_id
    data["status"] = "failed"
    data["error"] = error
    _save(task_id, data)
