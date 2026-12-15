"""Phase 1b Task 2：数据库幂等上传与真实异步审核（FR-M19 / I-11 / I-12）。

覆盖：
- 同 key 同 hash 重放已提交身份、不重复建 Report / 调度；
- 无 key / 空白 key 各自建档且不写幂等表；
- 同 key 异 hash 409 IDEMPOTENCY_CONFLICT；
- 首次建档调度失败补偿（行/会话/报告/文件全清），重放调度失败保留已提交身份；
- Redis 故障不影响数据库幂等；
- 超大文件 413、非法类型 415、非法期末与越权基金零副作用；
- 槽位门控单飞：槽位耗尽不得提前借锁连接（opened == []）；
- resume 在事件循环内每报告让出、不连续借锁连接；
- `_resolve_extraction_session` 复用幂等 session / 保留旧缺省建会话；
- `_idempotency_owns_active_session` 不认领后续新审核会话。
"""

from datetime import datetime, timezone
from io import BytesIO
import asyncio
import uuid
from types import SimpleNamespace
from unittest.mock import MagicMock
import pytest
from docx import Document
from app.core.config import settings
from app.models.models import AuditSession, IntegrationUploadIdempotency, Report
from app.services import extraction_pipeline, integration_idempotency, integration_service
from tests.conftest import _TestingSessionLocal, seed_fund, seed_report

DOCX_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
UPLOAD_URL = "/api/v1/integration/reports/upload-and-audit"


@pytest.fixture
def uploaded_docx():
    buffer = BytesIO()
    document = Document()
    document.add_heading("年度报告", level=1)
    document.add_paragraph("本基金力争稳健收益，过往业绩不预示未来表现。")
    document.save(buffer)
    return buffer.getvalue()


@pytest.fixture
def scheduled_pipelines(monkeypatch):
    calls = []
    integration_idempotency._IN_FLIGHT_IDEMPOTENT_REPORTS.clear()
    monkeypatch.setattr(integration_idempotency, "SessionLocal", _TestingSessionLocal)
    monkeypatch.setattr("app.core.database.SessionLocal", _TestingSessionLocal)

    def fake_idempotent_schedule(report_id: str):
        with _TestingSessionLocal() as session:
            record = (
                session.query(IntegrationUploadIdempotency)
                .filter(IntegrationUploadIdempotency.report_id == uuid.UUID(report_id))
                .one_or_none()
            )
            if record is None or record.dispatch_state != "pending":
                return "busy"
            calls.append({
                "task_id": str(record.task_id),
                "report_id": str(record.report_id),
                "session_id": str(record.task_id),
                "operator_id": str(record.user_id),
                "idempotent": True,
            })
            record.dispatch_state = "done"
            session.commit()
            return "scheduled"

    def fake_unkeyed_schedule(task_id, report_id, **kwargs):
        calls.append({"task_id": task_id, "report_id": report_id, "idempotent": False, **kwargs})
        return MagicMock()

    monkeypatch.setattr(integration_idempotency, "schedule_idempotent_pipeline", fake_idempotent_schedule)
    monkeypatch.setattr(integration_service, "schedule_extraction_pipeline", fake_unkeyed_schedule)
    yield calls
    integration_idempotency._IN_FLIGHT_IDEMPOTENT_REPORTS.clear()


def upload(client, content, *, key="client-2026-annual-v1", extra=None):
    data = {} if key is None else {"idempotency_key": key}
    data.update(extra or {})
    return client.post(
        UPLOAD_URL,
        files={"file": ("000001_年度报告.docx", content, DOCX_MIME)},
        data=data,
    )


def test_same_key_replays_committed_identity_without_duplicate(
    db, api_key_client, uploaded_docx, scheduled_pipelines,
):
    seed_fund(db, code="000001")
    first = upload(api_key_client, uploaded_docx)
    # 第一次提交后响应丢失；重试必须查询数据库身份，而不是再创建 Report。
    second = upload(api_key_client, uploaded_docx)

    assert first.status_code == second.status_code == 200
    assert first.json()["result"] == second.json()["result"]
    assert first.json()["result"]["idempotency_persisted"] is True
    assert db.query(Report).count() == 1
    assert len(scheduled_pipelines) == 1
    assert first.elapsed.total_seconds() < 2


def test_missing_key_never_shares_identity(
    db, api_key_client, uploaded_docx, scheduled_pipelines,
):
    seed_fund(db, code="000001")
    first = upload(api_key_client, uploaded_docx, key=None)
    second = upload(api_key_client, uploaded_docx, key=None)
    assert first.json()["result"]["report_id"] != second.json()["result"]["report_id"]
    assert db.query(Report).count() == 2
    assert len(scheduled_pipelines) == 2


def test_same_key_different_hash_conflicts(
    db, api_key_client, uploaded_docx, scheduled_pipelines,
):
    seed_fund(db, code="000001")
    assert upload(api_key_client, uploaded_docx).status_code == 200
    conflict = upload(api_key_client, uploaded_docx + b"different")
    assert conflict.status_code == 409
    assert conflict.json()["code"] == "IDEMPOTENCY_CONFLICT"
    assert db.query(Report).count() == 1
    assert len(scheduled_pipelines) == 1


@pytest.mark.asyncio
async def test_resume_and_retry_share_one_claim_and_original_identity(
    db, api_key_client, uploaded_docx, scheduled_pipelines, monkeypatch,
):
    seed_fund(db, code="000001")
    with monkeypatch.context() as scoped:
        # 另一 worker/后台任务正执行幂等单飞：首次响应返回原身份，但不启动第二条流水线。
        scoped.setattr(
            integration_idempotency, "schedule_idempotent_pipeline", lambda _report_id: "busy",
        )
        first = upload(api_key_client, uploaded_docx)
    record = db.query(IntegrationUploadIdempotency).one()
    assert record.dispatch_state == "pending"
    assert len(scheduled_pipelines) == 0

    # 锁释放后，启动恢复与客户端重试走同一个 helper；done 后两者都不再调度。
    await extraction_pipeline.resume_interrupted_pipelines()
    second = upload(api_key_client, uploaded_docx)
    await extraction_pipeline.resume_interrupted_pipelines()

    assert len(scheduled_pipelines) == 1
    call = scheduled_pipelines[0]
    assert call["task_id"] == str(record.task_id)
    assert call["session_id"] == str(record.task_id)
    assert call["operator_id"] == str(api_key_client.user.id)
    assert second.json()["result"]["report_id"] == first.json()["result"]["report_id"]
    assert second.json()["result"]["task_id"] == str(record.task_id)
    assert db.query(Report).count() == 1
    assert db.query(AuditSession).count() == 1


def test_redis_outage_does_not_break_durable_idempotency(
    db, api_key_client, uploaded_docx, scheduled_pipelines, monkeypatch,
):
    seed_fund(db, code="000001")
    def unavailable():
        raise RuntimeError("redis down")
    monkeypatch.setattr("app.core.redis_client.get_redis", unavailable)
    monkeypatch.setattr("app.routers.tasks.get_redis", unavailable)

    first = upload(api_key_client, uploaded_docx)
    second = upload(api_key_client, uploaded_docx)
    assert first.status_code == second.status_code == 200
    assert first.json()["result"] == second.json()["result"]
    assert first.json()["result"]["idempotency_persisted"] is True
    assert db.query(Report).count() == 1
    assert len(scheduled_pipelines) == 1


def test_oversized_file_is_413(db, api_key_client):
    seed_fund(db, code="000001")
    oversized = b"%PDF-" + b"0" * (50 * 1024 * 1024)
    response = api_key_client.post(
        UPLOAD_URL,
        files={"file": ("000001_年度报告.pdf", oversized, "application/pdf")},
    )
    assert response.status_code == 413
    assert response.json()["code"] == "FILE_TOO_LARGE"
    assert db.query(Report).count() == 0


@pytest.mark.parametrize("filename,content", [
    ("000001_年度报告.doc", b"%PDF-not-a-docx"),
    ("000001_年度报告.docx", b"not-a-zip"),
])
def test_invalid_file_type_has_no_side_effects(
    db, api_key_client, filename, content,
):
    seed_fund(db, code="000001")
    response = api_key_client.post(UPLOAD_URL, files={"file": (filename, content, DOCX_MIME)})
    assert response.status_code == 415
    assert response.json()["code"] == "UNSUPPORTED_FILE_TYPE"
    assert db.query(Report).count() == 0


def test_invalid_period_and_forbidden_fund_have_no_side_effects(
    db, api_key_client, uploaded_docx,
):
    seed_fund(db, code="000001")
    bad_period = upload(api_key_client, uploaded_docx, extra={"period_end": "2026-99-99"})
    assert bad_period.status_code == 422
    assert bad_period.json()["code"] == "INVALID_PERIOD_END"

    api_key_client.user.role = "fund_accountant"
    api_key_client.user.allowed_fund_codes = ["999999"]
    db.commit()
    denied = upload(api_key_client, uploaded_docx)
    assert denied.status_code == 403
    assert denied.json()["code"] == "FORBIDDEN_FUND"
    assert db.query(Report).count() == 0


def test_blank_key_behaves_as_missing(db, api_key_client, uploaded_docx, scheduled_pipelines):
    seed_fund(db, code="000001")
    first = upload(api_key_client, uploaded_docx, key="   ")
    second = upload(api_key_client, uploaded_docx, key="   ")
    assert first.json()["result"]["report_id"] != second.json()["result"]["report_id"]
    assert db.query(Report).count() == 2
    assert len(scheduled_pipelines) == 2


def test_sync_schedule_failure_compensates_before_retry(
    db, api_key_client, uploaded_docx, scheduled_pipelines, monkeypatch,
):
    seed_fund(db, code="000001")
    def boom(*args, **kwargs):
        raise RuntimeError("no running loop")
    with monkeypatch.context() as scoped:
        scoped.setattr(integration_idempotency, "schedule_idempotent_pipeline", boom)
        failed = upload(api_key_client, uploaded_docx)
    assert failed.status_code == 500
    assert failed.json()["code"] == "SCHEDULE_FAILED"
    assert db.query(Report).count() == 0
    assert db.query(AuditSession).count() == 0
    assert db.query(IntegrationUploadIdempotency).count() == 0

    recovered = upload(api_key_client, uploaded_docx)
    assert recovered.status_code == 200
    assert db.query(Report).count() == 1
    assert len(scheduled_pipelines) == 1


def test_replay_schedule_failure_preserves_committed_identity(
    db, api_key_client, uploaded_docx, scheduled_pipelines, monkeypatch,
):
    seed_fund(db, code="000001")
    with monkeypatch.context() as scoped:
        scoped.setattr(integration_idempotency, "schedule_idempotent_pipeline", lambda _report_id: "busy")
        first = upload(api_key_client, uploaded_docx)
    def boom(*args, **kwargs):
        raise RuntimeError("no running loop")
    with monkeypatch.context() as scoped:
        scoped.setattr(integration_idempotency, "schedule_idempotent_pipeline", boom)
        failed = upload(api_key_client, uploaded_docx)
    assert failed.status_code == 500
    assert db.query(Report).count() == 1
    assert db.query(AuditSession).count() == 1
    assert db.query(IntegrationUploadIdempotency).one().dispatch_state == "pending"

    recovered = upload(api_key_client, uploaded_docx)
    assert recovered.json()["result"]["report_id"] == first.json()["result"]["report_id"]
    assert db.query(Report).count() == 1
    assert len(scheduled_pipelines) == 1


def test_schedule_uses_running_loop_and_keeps_strong_reference(monkeypatch):
    created = []
    task = MagicMock()
    loop = SimpleNamespace(create_task=lambda coro: (created.append(coro), task)[1])
    monkeypatch.setattr(asyncio, "get_running_loop", lambda: loop)

    integration_service.schedule_extraction_pipeline("task-1", "report-1")
    assert len(created) == 1
    # N-8：强引用集合仅在 integration_idempotency.py 归属，经模块属性访问。
    assert task in integration_idempotency._BACKGROUND_TASKS
    task.add_done_callback.assert_called_once()
    created[0].close()
    integration_idempotency._BACKGROUND_TASKS.discard(task)


def test_upload_workbench_url_is_null_in_prod_without_base(
    db, api_key_client, uploaded_docx, scheduled_pipelines, monkeypatch,
):
    seed_fund(db, code="000001")
    monkeypatch.setattr(settings, "APP_DEBUG", False)
    monkeypatch.setattr(settings, "INTEGRATION_WEB_BASE_URL", "")
    response = upload(api_key_client, uploaded_docx, key=None)
    assert response.status_code == 200
    assert response.json()["result"]["workbench_url"] is None


def test_schedule_idempotent_pipeline_dedupes_and_cleans_on_loop_error(monkeypatch):
    integration_idempotency._IN_FLIGHT_IDEMPOTENT_REPORTS.clear()
    created = []
    task = MagicMock()
    loop = SimpleNamespace(create_task=lambda coro: (created.append(coro), task)[1])
    monkeypatch.setattr(asyncio, "get_running_loop", lambda: loop)

    assert integration_idempotency.schedule_idempotent_pipeline("report-1") == "scheduled"
    assert integration_idempotency.schedule_idempotent_pipeline("report-1") == "busy"
    assert len(created) == 1
    assert task in integration_idempotency._BACKGROUND_TASKS
    created[0].close()
    integration_idempotency._BACKGROUND_TASKS.discard(task)
    integration_idempotency._IN_FLIGHT_IDEMPOTENT_REPORTS.clear()

    def fail_create_task(coro):
        raise RuntimeError("loop stopped")

    monkeypatch.setattr(asyncio, "get_running_loop", lambda: SimpleNamespace(create_task=fail_create_task))
    with pytest.raises(RuntimeError, match="loop stopped"):
        integration_idempotency.schedule_idempotent_pipeline("report-2")
    assert "report-2" not in integration_idempotency._IN_FLIGHT_IDEMPOTENT_REPORTS


@pytest.mark.asyncio
@pytest.mark.parametrize("report_status,expected_audit_only", [("待提取", False), ("审核中", True)])
async def test_slot_exhausted_does_not_open_lock_session_for_extract_or_audit(
    db, api_key_client, monkeypatch, report_status, expected_audit_only,
):
    report = seed_report(db, seed_fund(db, code="000001"), status=report_status)
    session = AuditSession(report_id=report.id, operator=api_key_client.user.id)
    db.add(session)
    db.flush()
    record = IntegrationUploadIdempotency(
        user_id=api_key_client.user.id, idempotency_key="slot-gate", file_sha256="d" * 64,
        report_id=report.id, task_id=session.id, dispatch_state="pending",
    )
    db.add(record)
    db.commit()

    sem = asyncio.Semaphore(1)
    await sem.acquire()
    monkeypatch.setattr(integration_idempotency, "_PIPELINE_SLOT_SEMAPHORE", sem)
    opened = []

    def tracked_session():
        opened.append(1)
        return _TestingSessionLocal()

    monkeypatch.setattr(integration_idempotency, "SessionLocal", tracked_session)
    calls = []

    async def fake_execute(*, task_id, report_id, session_id, operator_id, audit_only):
        calls.append({
            "task_id": task_id, "report_id": report_id,
            "session_id": session_id, "operator_id": operator_id, "audit_only": audit_only,
        })
        with _TestingSessionLocal() as biz_db:
            row = biz_db.get(Report, uuid.UUID(report_id))
            row.status = "待复核"
            biz_db.commit()

    monkeypatch.setattr(integration_idempotency, "_execute_claimed_pipeline", fake_execute)

    task = asyncio.create_task(integration_idempotency.claim_and_run_idempotent_pipeline(str(report.id)))
    await asyncio.sleep(0)
    await asyncio.sleep(0)
    assert not task.done()
    assert opened == []
    assert calls == []

    sem.release()
    result = await task
    assert result == "ran"
    assert len(opened) == 1
    assert len(calls) == 1
    assert calls[0]["audit_only"] is expected_audit_only
    assert calls[0]["task_id"] == str(record.task_id)
    db.expire_all()
    assert db.get(IntegrationUploadIdempotency, record.id).dispatch_state == "done"
    assert not sem.locked()


@pytest.mark.asyncio
async def test_resume_yields_and_does_not_checkout_lock_sessions_in_loop(
    db, api_key_client, monkeypatch,
):
    integration_idempotency._IN_FLIGHT_IDEMPOTENT_REPORTS.clear()
    records = []
    for idx in range(5):
        status = "待提取" if idx % 2 == 0 else "审核中"
        report = seed_report(db, seed_fund(db, code=f"00000{idx}"), status=status)
        session = AuditSession(report_id=report.id, operator=api_key_client.user.id)
        db.add(session)
        db.flush()
        record = IntegrationUploadIdempotency(
            user_id=api_key_client.user.id, idempotency_key=f"resume-{idx}", file_sha256="e" * 64,
            report_id=report.id, task_id=session.id, dispatch_state="pending",
        )
        db.add(record)
        records.append(record)
    db.commit()

    sem = asyncio.Semaphore(1)
    await sem.acquire()
    monkeypatch.setattr(integration_idempotency, "_PIPELINE_SLOT_SEMAPHORE", sem)
    lock_opened = []

    def tracked_lock_session():
        lock_opened.append(1)
        return _TestingSessionLocal()

    monkeypatch.setattr(integration_idempotency, "SessionLocal", tracked_lock_session)
    monkeypatch.setattr("app.core.database.SessionLocal", _TestingSessionLocal)

    async def fake_execute(*, task_id, report_id, session_id, operator_id, audit_only):
        with _TestingSessionLocal() as biz_db:
            row = biz_db.get(Report, uuid.UUID(report_id))
            row.status = "待复核"
            biz_db.commit()

    monkeypatch.setattr(integration_idempotency, "_execute_claimed_pipeline", fake_execute)

    resumed = await extraction_pipeline.resume_interrupted_pipelines()
    assert resumed == {"extract": 3, "audit": 2}
    assert lock_opened == []

    sem.release()
    await asyncio.gather(*list(integration_idempotency._BACKGROUND_TASKS))
    db.expire_all()
    assert all(db.get(IntegrationUploadIdempotency, r.id).dispatch_state == "done" for r in records)
    assert integration_idempotency._IN_FLIGHT_IDEMPOTENT_REPORTS == set()


def test_resolve_extraction_session_reuses_id_or_preserves_legacy_creation(
    db, api_key_client,
):
    report = seed_report(db, seed_fund(db, code="000001"))
    original = AuditSession(report_id=report.id, operator=api_key_client.user.id)
    db.add(original)
    db.commit()

    reused = extraction_pipeline._resolve_extraction_session(
        db, report, session_id=str(original.id), operator_id=str(uuid.uuid4()),
    )
    assert reused.id == original.id
    assert reused.operator == api_key_client.user.id
    assert db.query(AuditSession).count() == 1

    legacy = extraction_pipeline._resolve_extraction_session(
        db, report, session_id=None, operator_id=None,
    )
    assert legacy.id != original.id
    assert legacy.operator == api_key_client.user.id  # 既有首个 admin 行为
    assert db.query(AuditSession).count() == 2


def test_idempotency_resume_ownership_does_not_capture_newer_audit(
    db, api_key_client,
):
    report = seed_report(db, seed_fund(db, code="000001"), status="审核中")
    original = AuditSession(report_id=report.id, operator=api_key_client.user.id)
    newer = AuditSession(report_id=report.id, operator=api_key_client.user.id)
    db.add_all([original, newer])
    db.flush()
    record = IntegrationUploadIdempotency(
        user_id=api_key_client.user.id, idempotency_key="initial-upload", file_sha256="c" * 64,
        report_id=report.id, task_id=original.id, dispatch_state="done",
    )
    assert extraction_pipeline._idempotency_owns_active_session(record, original) is True
    assert extraction_pipeline._idempotency_owns_active_session(record, newer) is False


# ---------------------------------------------------------------------------
# BE-2（P1B-I4）：report_type 落盘前校验 + 全异常文件路径零残留
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("bad_type", ["global", "default", "bogus_type", "x" * 21, "年" * 40])
def test_upload_rejects_invalid_or_overlong_report_type_before_disk_write(
    db, api_key_client, uploaded_docx, scheduled_pipelines, tmp_path, monkeypatch, bad_type,
):
    from app.core import file_safety

    upload_dir = tmp_path / "uploads"
    upload_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(file_safety, "UPLOAD_ROOT", upload_dir)
    seed_fund(db, code="000001")

    resp = upload(
        api_key_client,
        uploaded_docx,
        extra={"report_type": bad_type, "period_end": "2026-12-31"},
    )
    assert resp.status_code == 422
    assert resp.json()["code"] == "INVALID_REPORT_TYPE"
    assert list(upload_dir.iterdir()) == []
    assert db.query(Report).count() == 0

    # MCP 侧同样拦截超长/非法 report_type 且不落盘
    import base64

    mcp_resp = api_key_client.post(
        "/mcp",
        json={
            "jsonrpc": "2.0",
            "id": 42,
            "method": "tools/call",
            "params": {
                "name": "upload_and_audit",
                "arguments": {
                    "filename": "000001_report.docx",
                    "content_base64": base64.b64encode(uploaded_docx).decode("ascii"),
                    "fund_code": "000001",
                    "report_type": bad_type,
                    "period_end": "2026-12-31",
                },
            },
        },
    )
    assert mcp_resp.status_code == 200
    body = mcp_resp.json()
    if "error" in body:
        assert body["error"]["data"]["code"] == "INVALID_PARAMS"
    else:
        assert body["result"]["isError"] is True
        assert __import__("json").loads(body["result"]["content"][0]["text"])["code"] == "INVALID_REPORT_TYPE"
    assert list(upload_dir.iterdir()) == []


@pytest.mark.parametrize("raw_type", ["annual", "年报", "semi", "半年报", "中报", "q1", "q2", "q3", "q4", "季报", "一季报"])
def test_upload_accepts_valid_report_types_and_preserves_original_value(
    db, api_key_client, uploaded_docx, scheduled_pipelines, tmp_path, monkeypatch, raw_type,
):
    from app.core import file_safety

    upload_dir = tmp_path / "uploads"
    upload_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(file_safety, "UPLOAD_ROOT", upload_dir)
    seed_fund(db, code="000001")

    resp = upload(
        api_key_client,
        uploaded_docx,
        key=None,
        extra={"report_type": raw_type, "period_end": "2026-12-31"},
    )
    assert resp.status_code == 200
    saved = db.query(Report).one()
    assert saved.report_type == raw_type


@pytest.mark.parametrize("stage", ["flush_data_error", "log_action", "commit_operational_error"])
def test_upload_cleans_up_disk_file_on_all_db_and_audit_failures(
    db, api_key_client, uploaded_docx, scheduled_pipelines, tmp_path, monkeypatch, stage,
):
    from sqlalchemy.exc import DataError, OperationalError
    from app.core import file_safety

    upload_dir = tmp_path / "uploads"
    upload_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(file_safety, "UPLOAD_ROOT", upload_dir)
    seed_fund(db, code="000001")

    if stage == "flush_data_error":
        monkeypatch.setattr(
            db, "flush",
            lambda *a, **k: (_ for _ in ()).throw(DataError("INSERT", {}, Exception("value too long"))),
        )
    elif stage == "log_action":
        monkeypatch.setattr(
            integration_service, "log_action",
            lambda *a, **k: (_ for _ in ()).throw(RuntimeError("audit log down")),
        )
    elif stage == "commit_operational_error":
        # 先预热 last_used_at，避免 require_scope -> _touch_last_used() 的认证提交在写盘前提前触发失败
        api_key_client.api_key.last_used_at = datetime.now(timezone.utc)
        db.commit()
        monkeypatch.setattr(
            db, "commit",
            lambda *a, **k: (_ for _ in ()).throw(OperationalError("COMMIT", {}, Exception("deadlock"))),
        )

    resp = upload(api_key_client, uploaded_docx)
    assert resp.status_code == 500
    assert list(upload_dir.iterdir()) == [], f"{stage} 遗留了孤儿文件: {list(upload_dir.iterdir())}"
    assert db.query(Report).count() == 0
    assert db.query(AuditSession).count() == 0
    assert db.query(IntegrationUploadIdempotency).count() == 0


def test_save_upload_file_cleans_partial_file_on_oserror(tmp_path):
    from fastapi import UploadFile
    from app.core.file_safety import save_upload_file

    class _PartialBoomStream(BytesIO):
        def __init__(self, first_chunk: bytes):
            super().__init__(first_chunk)
            self._reads = 0

        def read(self, size: int = -1) -> bytes:
            self._reads += 1
            if self._reads == 1:
                return super().read(size)
            raise OSError("disk full")

    dest = tmp_path / "uploads" / "partial.docx"
    upload_obj = UploadFile(file=_PartialBoomStream(b"PK\x03\x04" + b"x" * 1024), filename="a.docx")
    with pytest.raises(OSError, match="disk full"):
        save_upload_file(upload_obj, dest)
    assert not dest.exists(), "写盘中途 OSError 不得留下截断残文件"


def test_legacy_upload_route_validates_report_type_and_cleans_up_on_commit_error(
    db, client, uploaded_docx, tmp_path, monkeypatch,
):
    from sqlalchemy.exc import OperationalError
    from app.core import file_safety

    upload_dir = tmp_path / "uploads"
    upload_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(file_safety, "UPLOAD_ROOT", upload_dir)
    seed_fund(db, code="000001")

    bad = client.post(
        "/api/reports/upload",
        files={"file": ("000001_年度报告.docx", uploaded_docx, DOCX_MIME)},
        data={"report_type": "x" * 40, "period_end": "2026-12-31"},
    )
    assert bad.status_code == 422
    assert bad.json()["detail"]["code"] == "INVALID_REPORT_TYPE"
    assert list(upload_dir.iterdir()) == []

    monkeypatch.setattr(
        db, "commit",
        lambda *a, **k: (_ for _ in ()).throw(OperationalError("COMMIT", {}, Exception("db down"))),
    )
    with pytest.raises(OperationalError):
        client.post(
            "/api/reports/upload",
            files={"file": ("000001_年度报告.docx", uploaded_docx, DOCX_MIME)},
            data={"report_type": "年报", "period_end": "2026-12-31"},
        )
    assert list(upload_dir.iterdir()) == [], "老上传端点失败不得留下孤儿文件"
    assert db.query(Report).count() == 0


def test_integrity_error_replay_keeps_existing_identity_and_leaves_no_new_file(
    db, api_key_client, uploaded_docx, scheduled_pipelines, tmp_path, monkeypatch,
):
    """IntegrityError 唯一冲突重放语义不回归，且本次临时落盘文件必须被删除。"""
    from sqlalchemy.exc import IntegrityError
    from app.core import file_safety

    upload_dir = tmp_path / "uploads"
    upload_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(file_safety, "UPLOAD_ROOT", upload_dir)
    seed_fund(db, code="000001")

    first = upload(api_key_client, uploaded_docx)
    assert first.status_code == 200
    saved_files_after_first = list(upload_dir.iterdir())
    assert len(saved_files_after_first) == 1

    real_find = integration_idempotency.find_idempotent_upload
    find_calls = {"n": 0}

    def find_miss_then_hit(*args, **kwargs):
        find_calls["n"] += 1
        if find_calls["n"] == 1:
            return None
        return real_find(*args, **kwargs)

    monkeypatch.setattr(integration_idempotency, "find_idempotent_upload", find_miss_then_hit)
    real_commit = db.commit
    commit_calls = {"n": 0}

    def commit_once_conflict():
        commit_calls["n"] += 1
        if commit_calls["n"] == 1:
            raise IntegrityError("INSERT", {}, Exception("uq_integration_upload_user_key"))
        return real_commit()

    monkeypatch.setattr(db, "commit", commit_once_conflict)
    replayed = upload(api_key_client, uploaded_docx)
    assert replayed.status_code == 200
    assert replayed.json()["result"] == first.json()["result"]
    assert list(upload_dir.iterdir()) == saved_files_after_first
    assert db.query(Report).count() == 1


# BE-2（P1B-M7）：上传大小单一配置源 + 统一 413 FILE_TOO_LARGE
def test_upload_limit_honors_max_upload_size_mb_and_413_error_code(
    db, api_key_client, monkeypatch,
):
    from fastapi import HTTPException
    from app.services.integration_http import integration_http_error

    seed_fund(db, code="000001")
    monkeypatch.setattr(settings, "MAX_UPLOAD_SIZE_MB", 1)

    over_1mb = b"%PDF-" + b"0" * (1 * 1024 * 1024 + 128)
    resp = api_key_client.post(
        UPLOAD_URL,
        files={"file": ("000001_年度报告.pdf", over_1mb, "application/pdf")},
        data={"report_type": "annual", "period_end": "2026-12-31"},
    )
    assert resp.status_code == 413
    body = resp.json()
    assert body["code"] == "FILE_TOO_LARGE"
    assert "50 MB" not in body["error"]
    assert "1 MB" not in body["error"]

    mapped = integration_http_error(HTTPException(status_code=413, detail="too large"))
    assert mapped.status_code == 413
    assert __import__("json").loads(mapped.body)["code"] == "FILE_TOO_LARGE"

    assert integration_service._upload_max_bytes() == 1 * 1024 * 1024
    monkeypatch.setattr(settings, "MAX_UPLOAD_SIZE_MB", 100)
    assert integration_service._upload_max_bytes() == 100 * 1024 * 1024
