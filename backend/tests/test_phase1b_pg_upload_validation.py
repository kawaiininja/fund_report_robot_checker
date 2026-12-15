"""BE-2（P1B-I4）真实 PostgreSQL 负例：40 字 report_type 在落盘前被 422 拒绝，DB 与文件系统均零残留。"""

from __future__ import annotations

import os
import uuid
from io import BytesIO

import pytest
from fastapi import UploadFile
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.core import file_safety
from app.models.models import AuditSession, IntegrationUploadIdempotency, Report
from app.services import integration_service
from tests.conftest import seed_fund, seed_user


@pytest.fixture
def pg_db():
    dsn = os.environ.get("TEST_PG_DATABASE_URL")
    if not dsn:
        pytest.skip("TEST_PG_DATABASE_URL 未配置；真实 PG 负例门禁执行")
    engine = create_engine(dsn)
    factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    db = factory()
    try:
        yield db
    finally:
        db.close()
        engine.dispose()


async def test_pg_overlong_report_type_rejected_with_zero_db_and_disk_residual(
    pg_db, tmp_path, monkeypatch,
):
    """PG VARCHAR(20) 下 40 字符 report_type 必须在落盘前 422，且 uploads 目录与 DB 均零新增。"""
    from docx import Document
    from fastapi import HTTPException

    upload_dir = tmp_path / "pg_uploads"
    upload_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(file_safety, "UPLOAD_ROOT", upload_dir)

    fund = seed_fund(pg_db, code=uuid.uuid4().hex[:6])
    user = seed_user(pg_db, username=f"pgi4-{uuid.uuid4().hex[:8]}", role="admin")
    before_reports = pg_db.query(Report).filter_by(fund_id=fund.id).count()
    before_sessions = pg_db.query(AuditSession).filter_by(operator=user.id).count()
    before_idem = pg_db.query(IntegrationUploadIdempotency).filter_by(user_id=user.id).count()

    buf = BytesIO()
    doc = Document()
    doc.add_paragraph("PG 测试")
    doc.save(buf)
    buf.seek(0)
    upload_file = UploadFile(file=buf, filename=f"{fund.code}_report.docx")

    with pytest.raises(HTTPException) as excinfo:
        await integration_service.upload_and_audit_stream(
            pg_db,
            user,
            upload=upload_file,
            idempotency_key=f"pg-i4-{uuid.uuid4().hex[:6]}",
            fund_code=fund.code,
            report_type="年" * 40,
            period_end="2026-12-31",
        )

    assert excinfo.value.status_code == 422
    assert excinfo.value.detail["code"] == "INVALID_REPORT_TYPE"
    assert list(upload_dir.iterdir()) == [], "拒绝非法 report_type 不得先落盘"
    assert pg_db.query(Report).filter_by(fund_id=fund.id).count() == before_reports
    assert pg_db.query(AuditSession).filter_by(operator=user.id).count() == before_sessions
    assert pg_db.query(IntegrationUploadIdempotency).filter_by(user_id=user.id).count() == before_idem
