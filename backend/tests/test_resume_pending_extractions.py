"""resume_interrupted_pipelines 重投逻辑测试"""

import asyncio
import uuid

import pytest

from app.services import extraction_pipeline
from app.services.extraction_pipeline import resume_interrupted_pipelines


class _FakeQuery:
    def __init__(self, rows):
        self._rows = rows

    def filter(self, *args, **kwargs):
        return self

    def order_by(self, *args, **kwargs):
        return self

    def all(self):
        return self._rows


class _FakeSession:
    """按查询的模型分别返回 report 行 / audit_session 行 / 幂等行"""

    def __init__(self, report_rows, session_rows, idempotency_rows=()):
        self._report_rows = report_rows
        self._session_rows = session_rows
        self._idempotency_rows = idempotency_rows
        self.closed = False

    def query(self, *entities):
        class_names = {getattr(e, "__name__", None) for e in entities}
        if "IntegrationUploadIdempotency" in class_names:
            return _FakeQuery(self._idempotency_rows)
        names = {getattr(e, "name", None) for e in entities}
        # db.query(Report.id, Report.status) → 两个标量列
        if "id" in names and "status" in names:
            return _FakeQuery(self._report_rows)
        return _FakeQuery(self._session_rows)

    def close(self):
        self.closed = True

    def get_bind(self):
        from tests.conftest import _test_engine
        return _test_engine


def _patch_db(monkeypatch, report_rows, session_rows=(), idempotency_rows=()):
    import app.core.database as database

    session = _FakeSession(report_rows, session_rows, idempotency_rows)
    monkeypatch.setattr(database, "SessionLocal", lambda: session)
    return session


def _patch_pipelines(monkeypatch):
    calls = {"extract": [], "audit": [], "init": [], "init_kwargs": []}

    async def fake_extract(task_id, report_id):
        calls["extract"].append((task_id, report_id))

    async def fake_audit(task_id, report_id, session_id, **kwargs):
        calls["audit"].append((task_id, report_id, session_id, kwargs))

    monkeypatch.setattr(extraction_pipeline, "run_extraction_pipeline", fake_extract)
    monkeypatch.setattr(extraction_pipeline, "run_audit_pipeline", fake_audit)
    monkeypatch.setattr(
        extraction_pipeline,
        "init_task",
        lambda t, **_kw: (calls["init"].append(t), calls["init_kwargs"].append((t, _kw))),
    )
    return calls


async def test_pending_extract_reports_get_full_pipeline(monkeypatch):
    rows = [(uuid.uuid4(), "待提取"), (uuid.uuid4(), "待审核")]
    _patch_db(monkeypatch, rows)
    calls = _patch_pipelines(monkeypatch)

    resumed = await resume_interrupted_pipelines()
    await asyncio.sleep(0)

    assert resumed == {"extract": 2, "audit": 0}
    assert sorted(r[1] for r in calls["extract"]) == sorted(str(r[0]) for r in rows)
    assert calls["audit"] == []


async def test_auditing_reports_resume_audit_only_with_latest_session(monkeypatch):
    report_id = uuid.uuid4()
    old_session, new_session = uuid.uuid4(), uuid.uuid4()
    _patch_db(
        monkeypatch,
        [(report_id, "审核中")],
        # 已按 created_at desc 排列：第一条是最新会话
        [(report_id, new_session), (report_id, old_session)],
    )
    calls = _patch_pipelines(monkeypatch)

    resumed = await resume_interrupted_pipelines()
    await asyncio.sleep(0)

    assert resumed == {"extract": 0, "audit": 1}
    assert calls["extract"] == []
    tid, rid, sid, kwargs = calls["audit"][0]
    assert tid == str(new_session)
    assert rid == str(report_id)
    assert sid == str(new_session)
    assert kwargs.get("audit_only") is True
    assert calls["init_kwargs"][0] == (str(new_session), {"report_id": str(report_id)})


async def test_auditing_report_without_session_falls_back_to_full_pipeline(monkeypatch):
    report_id = uuid.uuid4()
    _patch_db(monkeypatch, [(report_id, "审核中")], [])
    calls = _patch_pipelines(monkeypatch)

    resumed = await resume_interrupted_pipelines()
    await asyncio.sleep(0)

    assert resumed == {"extract": 0, "audit": 1}
    assert [r[1] for r in calls["extract"]] == [str(report_id)]
    assert calls["audit"] == []


async def test_nothing_interrupted_queues_nothing(monkeypatch):
    session = _patch_db(monkeypatch, [])
    calls = _patch_pipelines(monkeypatch)

    resumed = await resume_interrupted_pipelines()

    assert resumed == {"extract": 0, "audit": 0}
    assert calls["init"] == []
    assert session.closed


async def test_session_closed_when_query_fails(monkeypatch):
    import app.core.database as database

    class _BoomSession:
        def __init__(self):
            self.closed = False

        def query(self, *args, **kwargs):
            raise RuntimeError("db down")

        def close(self):
            self.closed = True

    session = _BoomSession()
    monkeypatch.setattr(database, "SessionLocal", lambda: session)

    with pytest.raises(RuntimeError):
        await resume_interrupted_pipelines()
    assert session.closed


async def test_audit_runs_after_extraction_semaphore_released(monkeypatch):
    """审核阶段不得持有提取信号量，否则提取槽位会被慢 LLM 审核占满"""
    monkeypatch.setattr(
        extraction_pipeline, "_extraction_semaphore", asyncio.Semaphore(1)
    )
    locked_during_extract = []
    locked_during_audit = []

    async def fake_body(task_id, report_id):
        locked_during_extract.append(
            extraction_pipeline._extraction_semaphore.locked()
        )
        return "session-1"

    async def fake_audit(task_id, report_id, session_id, **kwargs):
        locked_during_audit.append(
            extraction_pipeline._extraction_semaphore.locked()
        )

    monkeypatch.setattr(extraction_pipeline, "_run_extraction_pipeline_body", fake_body)
    monkeypatch.setattr(extraction_pipeline, "run_audit_pipeline", fake_audit)

    await extraction_pipeline.run_extraction_pipeline("task-1", "report-1")

    assert locked_during_extract == [True]
    assert locked_during_audit == [False]


async def test_run_audit_with_limit_has_no_outer_semaphore(monkeypatch):
    """run_audit_with_limit 是 run_audit_pipeline 的透传，不包外层信号量。

    审核并发现在由 audit_pipeline 内部的 _NUMERIC_SEMAPHORE / _CHANNEL_C_SEMAPHORE
    控制；本入口自身不应再限流。
    """
    running = 0
    max_running = 0

    async def fake_audit(task_id, report_id, session_id, **kwargs):
        nonlocal running, max_running
        running += 1
        max_running = max(max_running, running)
        await asyncio.sleep(0.01)
        running -= 1

    monkeypatch.setattr(extraction_pipeline, "run_audit_pipeline", fake_audit)

    await asyncio.gather(
        *(
            extraction_pipeline.run_audit_with_limit(f"t{i}", f"r{i}", f"s{i}")
            for i in range(5)
        )
    )

    assert max_running == 5
