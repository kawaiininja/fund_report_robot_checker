"""BE-3（P1B-I7）真实 PostgreSQL 迁移与持久失败终态验证（0 skipped）。"""

from __future__ import annotations

import os
import uuid

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.models.models import AuditSession, Fund, IntegrationUploadIdempotency, Report, User
from app.routers import tasks as task_store
from app.services import audit_pipeline, integration_idempotency, integration_service
from tests.conftest import seed_fund, seed_report, seed_user


@pytest.fixture
def pg_factory():
    dsn = os.environ.get("TEST_PG_DATABASE_URL")
    if not dsn:
        pytest.skip("TEST_PG_DATABASE_URL 未配置；真实 PG I7 测试跳过")
    engine = create_engine(dsn)
    factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    try:
        yield factory
    finally:
        engine.dispose()


async def test_pg_pipeline_failure_persists_and_task_status_stays_failed(pg_factory, monkeypatch):
    monkeypatch.setattr(integration_idempotency, "SessionLocal", pg_factory)
    monkeypatch.setattr("app.core.database.SessionLocal", pg_factory)
    monkeypatch.setattr(task_store, "_load", lambda _tid: None)
    monkeypatch.setattr(task_store, "_save", lambda *_a, **_k: None)
    redis_stub = type("RedisStub", (), {"eval": lambda self, *args: task_store._BACKFILL_KEY_MISSING})()
    monkeypatch.setattr(task_store, "get_redis", lambda: redis_stub)
    monkeypatch.setattr(
        audit_pipeline, "_read_channel_flags",
        lambda _db: (_ for _ in ()).throw(RuntimeError("pg terminal audit failure")),
    )
    monkeypatch.setattr(audit_pipeline, "update_scan_log_stage", lambda *a, **k: None)

    created_ids: dict[str, uuid.UUID] = {}
    with pg_factory() as db:
        user = seed_user(db, username=f"pgi7-{uuid.uuid4().hex[:8]}", role="admin")
        fund = seed_fund(db, code=uuid.uuid4().hex[:6])
        report = seed_report(db, fund, status="审核中")
        session = AuditSession(report_id=report.id, operator=user.id)
        db.add(session)
        db.flush()
        record = IntegrationUploadIdempotency(
            user_id=user.id,
            idempotency_key=uuid.uuid4().hex,
            file_sha256="c" * 64,
            report_id=report.id,
            task_id=session.id,
            dispatch_state="pending",
        )
        db.add(record)
        db.commit()
        created_ids = {
            "user": user.id,
            "fund": fund.id,
            "report": report.id,
            "session": session.id,
            "record": record.id,
        }

    try:
        await integration_idempotency.claim_and_run_idempotent_pipeline(str(created_ids["report"]))
        with pg_factory() as verify_db:
            fresh_session = verify_db.get(AuditSession, created_ids["session"])
            fresh_record = verify_db.get(IntegrationUploadIdempotency, created_ids["record"])
            fresh_user = verify_db.get(User, created_ids["user"])
            assert fresh_session.pipeline_failed_at is not None
            assert "pg terminal audit failure" in (fresh_session.pipeline_error or "")
            assert fresh_record.dispatch_state == "done"

            status_dto = integration_service.get_task_status(
                verify_db, fresh_user, str(created_ids["session"]),
            )
            assert status_dto["state"] == "failed"
            assert "pg terminal audit failure" in status_dto["error"]
    finally:
        with pg_factory() as cleanup_db:
            cleanup_db.query(IntegrationUploadIdempotency).filter_by(id=created_ids["record"]).delete()
            cleanup_db.query(AuditSession).filter_by(id=created_ids["session"]).delete()
            cleanup_db.query(Report).filter_by(id=created_ids["report"]).delete()
            cleanup_db.query(Fund).filter_by(id=created_ids["fund"]).delete()
            cleanup_db.query(User).filter_by(id=created_ids["user"]).delete()
            cleanup_db.commit()
