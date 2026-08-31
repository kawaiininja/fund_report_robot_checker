"""审核管线并发信号量回归。

- 数值子任务并发上限 3（per-process asyncio.Semaphore）
- 文字子任务（通道 C）并发上限 1，且仅在真正调用 run_text_audit 时持有
- 两入口 run_audit_pipeline / run_audit_with_limit 共用同一把 C 锁
- C 结束后释放锁，下一份可在当前这份的 L 复核期间进入 C
"""

import asyncio
import inspect
import uuid
from datetime import date, datetime, timezone

import pytest

from app.core.security import get_password_hash
from app.models.models import AuditSession, Fund, Report, SystemConfig, User
from app.services import audit_pipeline as ap
from app.services import extraction_pipeline as ep
from app.services import text_auditor


@pytest.fixture
def bind_pipeline_db(monkeypatch, db):
    """让 audit_pipeline 内部 SessionLocal 使用测试 SQLite 引擎，
    避免直接调用 run_audit_pipeline 时连到真实 PostgreSQL。"""
    from sqlalchemy.orm import sessionmaker

    from app.core import database as core_db

    maker = sessionmaker(bind=db.get_bind())
    monkeypatch.setattr(core_db, "SessionLocal", maker)


@pytest.mark.asyncio
async def test_channel_c_semaphore_is_one():
    """模块级 C 锁容量为 1：三并发竞争者峰值只能到 1。"""
    current = 0
    peak = 0

    async def holder():
        nonlocal current, peak
        async with ap._CHANNEL_C_SEMAPHORE:
            current += 1
            peak = max(peak, current)
            await asyncio.sleep(0.05)
            current -= 1

    await asyncio.gather(holder(), holder(), holder())
    assert peak == 1


@pytest.mark.asyncio
async def test_numeric_semaphore_is_three():
    """模块级数值锁容量为 3：五并发竞争者峰值可到 3。"""
    current = 0
    peak = 0

    async def holder():
        nonlocal current, peak
        async with ap._NUMERIC_SEMAPHORE:
            current += 1
            peak = max(peak, current)
            await asyncio.sleep(0.05)
            current -= 1

    await asyncio.gather(*(holder() for _ in range(5)))
    assert peak == 3


@pytest.mark.asyncio
async def test_c_release_allows_overlap_with_l():
    """规格 §4.1 / 第 1 期完成标准：C 槽释放后，下一份可进入 C，
    而上一份的 L 复核尚未结束。"""
    order = []

    async def report1():
        async with ap._CHANNEL_C_SEMAPHORE:
            order.append("c1")
        order.append("l1_start")
        await asyncio.sleep(0.05)
        order.append("l1_end")

    async def report2():
        await asyncio.sleep(0.01)
        async with ap._CHANNEL_C_SEMAPHORE:
            order.append("c2")

    await asyncio.gather(report1(), report2())
    assert order.index("c2") < order.index("l1_end")


def _make_report_with_session(db, sections=None):
    user = User(
        id=uuid.uuid4(),
        username=f"tester_{uuid.uuid4().hex[:8]}",
        display_name="测试用户",
        role="admin",
        password_hash=get_password_hash("Test1234!"),
        is_active=True,
    )
    db.add(user)
    db.flush()
    fund_code = f"F{uuid.uuid4().hex[:6].upper()}"
    fund = Fund(id=uuid.uuid4(), code=fund_code, name="测", type="混合型")
    db.add(fund)
    db.flush()
    report = Report(
        id=uuid.uuid4(),
        fund_id=fund.id,
        report_type="年报",
        period_end=date(2025, 12, 31),
        status="审核中",
        parsed_structure={
            "sections": sections
            or [
                {
                    "id": "sec1",
                    "title": "测试章节",
                    "full_text": "本章正文内容足够长。",
                    "paragraphs": [{"text": "本章正文内容足够长。"}],
                }
            ]
        },
    )
    db.add(report)
    db.flush()
    session = AuditSession(
        id=uuid.uuid4(),
        report_id=report.id,
        operator=user.id,
        started_at=datetime.now(timezone.utc),
    )
    db.add(session)
    db.commit()
    db.refresh(report)
    db.refresh(session)
    return report, session


@pytest.mark.asyncio
async def test_c_disabled_does_not_hold_lock(db, monkeypatch, bind_pipeline_db):
    """通道 C 关闭时，_run_text_subtask 的 skipped 路径不得占用 C 锁。"""
    report, session = _make_report_with_session(db)
    db.add(SystemConfig(key="audit_channel_c_enabled", value="false"))
    db.commit()

    monkeypatch.setattr(ap.settings, "LLM_API_KEY", "sk-test")

    await ap.run_audit_pipeline(
        task_id=str(uuid.uuid4()),
        report_id=str(report.id),
        session_id=str(session.id),
        audit_only=True,
    )
    assert not ap._CHANNEL_C_SEMAPHORE.locked()
    db.refresh(report)
    assert report.status == "待复核"


@pytest.mark.asyncio
async def test_c_no_llm_key_does_not_hold_lock(db, monkeypatch, bind_pipeline_db):
    """无 LLM key 时，_run_text_subtask 的 skipped 路径不得占用 C 锁。"""
    report, session = _make_report_with_session(db)
    monkeypatch.setattr(ap.settings, "LLM_API_KEY", "")

    await ap.run_audit_pipeline(
        task_id=str(uuid.uuid4()),
        report_id=str(report.id),
        session_id=str(session.id),
        audit_only=True,
    )
    assert not ap._CHANNEL_C_SEMAPHORE.locked()
    db.refresh(report)
    assert report.status == "待复核"


@pytest.mark.asyncio
async def test_two_entry_points_share_channel_c_lock(db, monkeypatch, bind_pipeline_db):
    """规格 §8 用例 3：run_audit_pipeline 与 run_audit_with_limit
    共用同一把 C 锁；并发跑两份报告时峰值 in-flight 为 1，
    且两份均正常落到 待复核。"""
    report1, session1 = _make_report_with_session(db)
    report2, session2 = _make_report_with_session(db)

    # 只保留 C，关掉 U/B/L 以收窄 mock 面
    db.add(SystemConfig(key="audit_channel_u_enabled", value="false"))
    db.add(SystemConfig(key="audit_channel_b_enabled", value="false"))
    db.add(SystemConfig(key="audit_channel_l_enabled", value="false"))
    db.commit()

    monkeypatch.setattr(ap.settings, "LLM_API_KEY", "sk-test")

    in_flight = 0
    peak = 0

    async def fake_run_text_audit(*args, **kwargs):
        nonlocal in_flight, peak
        in_flight += 1
        peak = max(peak, in_flight)
        await asyncio.sleep(0.05)
        in_flight -= 1
        return []

    monkeypatch.setattr(text_auditor, "run_text_audit", fake_run_text_audit)

    await asyncio.gather(
        ap.run_audit_pipeline(
            task_id=str(uuid.uuid4()),
            report_id=str(report1.id),
            session_id=str(session1.id),
            audit_only=True,
        ),
        ep.run_audit_with_limit(
            task_id=str(uuid.uuid4()),
            report_id=str(report2.id),
            session_id=str(session2.id),
        ),
    )

    assert peak == 1
    db.refresh(report1)
    db.refresh(report2)
    assert report1.status == "待复核"
    assert report2.status == "待复核"


def test_run_audit_with_limit_no_audit_semaphore():
    """run_audit_with_limit 不再包整段 pipeline 的 _audit_semaphore。"""
    source = inspect.getsource(ep.run_audit_with_limit)
    assert "_audit_semaphore" not in source
