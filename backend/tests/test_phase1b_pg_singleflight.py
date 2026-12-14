"""Phase 1b Task 2：真实 PG 行锁单飞验收（两个独立 PG Session）。

`TEST_PG_DATABASE_URL` 未配置时 skip；skip 不能记为真实并发 PASS。
Task 10 的独立 PG 门禁须先在目标库完成 `alembic upgrade head` 再执行。
"""

import os
import uuid
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from app.models.models import AuditSession, IntegrationUploadIdempotency, Report
from app.services import integration_idempotency
from tests.conftest import seed_fund, seed_report, seed_user


@pytest.fixture
def pg_session_factory():
    dsn = os.environ.get("TEST_PG_DATABASE_URL")
    if not dsn:
        pytest.skip("TEST_PG_DATABASE_URL 未配置；Task 10 的独立 PG 门禁执行")
    engine = create_engine(dsn)
    factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    yield factory
    engine.dispose()


@pytest.mark.asyncio
@pytest.mark.parametrize("report_status,expected_audit_only", [("待提取", False), ("审核中", True)])
async def test_pg_lock_release_recovers_same_identity(
    pg_session_factory, monkeypatch, report_status, expected_audit_only,
):
    db = pg_session_factory()
    lock_a = pg_session_factory()
    try:
        user = seed_user(db, username=f"pg-{uuid.uuid4().hex[:8]}", role="admin")
        report = seed_report(
            db, seed_fund(db, code=uuid.uuid4().hex[:6]), status=report_status,
        )
        session = AuditSession(report_id=report.id, operator=user.id)
        db.add(session)
        db.flush()
        record = IntegrationUploadIdempotency(
            user_id=user.id, idempotency_key="pg-singleflight", file_sha256="a" * 64,
            report_id=report.id, task_id=session.id, dispatch_state="pending",
        )
        db.add(record)
        db.commit()

        # A 模拟另一 worker 正在执行：事务未提交，行锁真实持有。
        lock_a.query(IntegrationUploadIdempotency).filter_by(id=record.id).with_for_update().one()
        calls = []
        monkeypatch.setattr(integration_idempotency, "SessionLocal", pg_session_factory)

        async def fake_execute(*, task_id, report_id, session_id, operator_id, audit_only):
            calls.append({
                "task_id": task_id, "report_id": report_id,
                "session_id": session_id, "operator_id": operator_id, "audit_only": audit_only,
            })
            with pg_session_factory() as biz_db:
                row = biz_db.get(Report, uuid.UUID(report_id))
                row.status = "待复核"
                biz_db.commit()

        monkeypatch.setattr(integration_idempotency, "_execute_claimed_pipeline", fake_execute)
        assert await integration_idempotency.claim_and_run_idempotent_pipeline(str(report.id)) == "busy"
        assert calls == []

        # 不提交直接关闭，模拟进程崩溃；DB 回滚并释放锁，记录仍为 pending。
        lock_a.rollback()
        lock_a.close()
        assert await integration_idempotency.claim_and_run_idempotent_pipeline(str(report.id)) == "ran"
        assert len(calls) == 1
        assert calls[0]["task_id"] == str(record.task_id)
        assert calls[0]["session_id"] == str(record.task_id)
        assert calls[0]["operator_id"] == str(user.id)
        assert calls[0]["audit_only"] is expected_audit_only
        assert await integration_idempotency.claim_and_run_idempotent_pipeline(str(report.id)) == "done"
        assert len(calls) == 1
        db.expire_all()
        assert db.query(AuditSession).filter_by(report_id=report.id).count() == 1
        assert db.get(IntegrationUploadIdempotency, record.id).dispatch_state == "done"
    finally:
        lock_a.close()
        db.close()
