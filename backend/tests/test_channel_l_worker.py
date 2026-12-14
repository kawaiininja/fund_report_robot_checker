"""channel_l_worker 测试 —— 认领 / 租约 / 恢复 / 留存 / 执行收尾

覆盖（Task 8 锁定语义）：
- SELECT ... FOR UPDATE SKIP LOCKED 认领（SQLite 无行锁，以顺序两次认领模拟；
  PG 语义下第二个 worker 的 SELECT 会跳过已锁行，效果与第二次认领返回 None 一致）
- 认领同事务写入 running + worker_id + lease_until + last_heartbeat_at
- 认领前取消的 queued 行绝不执行（保持 cancelled，不做任何标记）
- 认领时 ondemand 开关禁用 → 直接 failed / ondemand_disabled（不挂起）
- 僵死恢复：租约过期 → 重新入队（attempt_count+1）；超过最大次数 → failed
- 执行异常 → failed + 错误摘要入账 + attempt_count+1
- 运行中取消 → 停止派发新 LLM 调用，落 cancelled 终态，清租约
- discover 模式 → 分发到 runtime._execute_discover_run（Task 9 注册）；
  未注册模式 → unknown_mode 终态失败
- 留存：删除 >180 天运行，每报告至少保留最新 20 条；
  audit_issue.skill_run_id 随 FK ON DELETE SET NULL 置空（绝不删 issue）
"""

import asyncio
import uuid
from datetime import datetime, timedelta, timezone

import pytest

from app.models.models import (
    AuditIssue,
    AuditSkill,
    AuditSkillRun,
    AuditSkillVersion,
    SystemConfig,
)
from app.services import channel_l_runtime as rt
from app.services.channel_l_runtime import ONDEMAND_FLAG_KEY
from app.workers import channel_l_worker as wk
from tests.conftest import _TestingSessionLocal, seed_fund, seed_issue, seed_report


# ---------------------------------------------------------------------------
# 构造辅助
# ---------------------------------------------------------------------------


def _make_skill(db, slug="filter-skill", mode="filter"):
    skill = AuditSkill(
        id=uuid.uuid4(),
        slug=slug,
        name="测试技能",
        description="d",
        mode=mode,
        status="published",
    )
    db.add(skill)
    db.flush()
    ver = AuditSkillVersion(
        id=uuid.uuid4(),
        skill_id=skill.id,
        version=1,
        state="published",
        title="v1",
        system_prompt="sys",
        user_prompt_template="{{issue_title}}",
        config={},
    )
    db.add(ver)
    db.flush()
    skill.published_version_id = ver.id
    db.commit()
    db.refresh(skill)
    db.refresh(ver)
    return skill, ver


def _make_report(db, code="040008"):
    fund = seed_fund(db, code=code, name=f"基金{code}")
    return seed_report(db, fund)


def _make_run(db, skill, ver, report, status="queued", **over):
    defaults = dict(
        id=uuid.uuid4(),
        skill_id=skill.id,
        skill_version_id=ver.id,
        report_id=report.id,
        trigger="api",
        status=status,
        progress={"done": 0, "total": 0, "message": ""},
        result_summary={},
    )
    defaults.update(over)
    run = AuditSkillRun(**defaults)
    db.add(run)
    db.commit()
    db.refresh(run)
    return run


# ---------------------------------------------------------------------------
# 认领（claim）
# ---------------------------------------------------------------------------


def _aware(dt: datetime) -> datetime:
    """SQLite 读出为 naive datetime（按 UTC 存储）；PG timestamptz 为 aware。"""
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt


def test_claim_sets_lease_fields_atomically(db):
    skill, ver = _make_skill(db)
    report = _make_report(db)
    _make_run(db, skill, ver, report)

    before = datetime.now(timezone.utc)
    run = wk.claim_next_run(db, "worker-1")
    assert run is not None
    assert run.status == "running"
    assert run.worker_id == "worker-1"
    assert run.lease_until is not None and _aware(run.lease_until) > before
    assert run.last_heartbeat_at is not None
    assert run.started_at is not None


def test_second_claim_gets_nothing(db):
    """SQLite 单连接无 SKIP LOCKED；顺序两次认领模拟两个 worker 竞争。

    PG 语义：worker A 的 SELECT ... FOR UPDATE SKIP LOCKED 锁住行后，
    worker B 的同语句跳过该行 —— 与本测试「第二次认领返回 None」一致。
    """
    skill, ver = _make_skill(db)
    report = _make_report(db)
    _make_run(db, skill, ver, report)

    first = wk.claim_next_run(db, "worker-1")
    assert first is not None
    second = wk.claim_next_run(db, "worker-2")
    assert second is None


def test_claim_skips_already_cancelled(db):
    """认领前已取消的 queued 行：绝不执行，保持 cancelled，不做任何标记。"""
    skill, ver = _make_skill(db)
    report = _make_report(db)
    run = _make_run(db, skill, ver, report)
    run = asyncio.run(rt.cancel_run(db, str(run.id), user_id="tester"))
    assert run.status == "cancelled"

    claimed = wk.claim_next_run(db, "worker-1")
    assert claimed is None
    db.refresh(run)
    assert run.status == "cancelled"
    assert run.worker_id is None
    assert run.lease_until is None


def test_claim_ondemand_disabled_fails_run(db):
    """认领时开关禁用：queued 行直接 failed / ondemand_disabled（不挂起）。"""
    skill, ver = _make_skill(db)
    report = _make_report(db)
    run = _make_run(db, skill, ver, report)
    db.add(SystemConfig(id=uuid.uuid4(), key=ONDEMAND_FLAG_KEY, value="false"))
    db.commit()

    claimed = wk.claim_next_run(db, "worker-1")
    assert claimed is None
    db.refresh(run)
    assert run.status == "failed"
    assert run.result_summary["error_code"] == "ondemand_disabled"
    assert run.error_message
    assert run.finished_at is not None
    assert run.attempt_count == 1  # 每次失败递增


def test_claim_zero_llm_fails_before_running(db, monkeypatch):
    """零 LLM 模式：认领即终止（failed/zero_llm_mode），绝不写入 running 租约。"""
    skill, ver = _make_skill(db)
    report = _make_report(db)
    run = _make_run(db, skill, ver, report)
    monkeypatch.setattr(rt.settings, "SERVER_ZERO_LLM_MODE", True)

    assert wk.claim_next_run(db, "worker-zero") is None
    db.refresh(run)
    assert run.status == "failed"
    assert run.result_summary["error_code"] == "zero_llm_mode"
    assert run.worker_id is None
    assert run.lease_until is None


# ---------------------------------------------------------------------------
# 僵死恢复（recovery）
# ---------------------------------------------------------------------------


def _stale_run(db, skill, ver, report, attempt_count=0):
    return _make_run(
        db,
        skill,
        ver,
        report,
        status="running",
        worker_id="dead-worker",
        lease_until=datetime.now(timezone.utc) - timedelta(seconds=10),
        last_heartbeat_at=datetime.now(timezone.utc) - timedelta(minutes=5),
        attempt_count=attempt_count,
    )


def test_recover_stale_lease_requeues(db):
    skill, ver = _make_skill(db)
    report = _make_report(db)
    run = _stale_run(db, skill, ver, report, attempt_count=0)

    stats = wk.recover_stale_runs(db)
    assert stats["requeued"] == 1
    assert stats["failed"] == 0
    db.refresh(run)
    assert run.status == "queued"
    assert run.attempt_count == 1
    assert run.worker_id is None
    assert run.lease_until is None
    assert run.result_summary.get("last_error_code") == "lease_expired"  # 错误摘要


def test_recover_stale_fails_after_max_attempts(db):
    skill, ver = _make_skill(db)
    report = _make_report(db)
    run = _stale_run(db, skill, ver, report, attempt_count=wk.MAX_ATTEMPTS)

    stats = wk.recover_stale_runs(db)
    assert stats["requeued"] == 0
    assert stats["failed"] == 1
    db.refresh(run)
    assert run.status == "failed"
    assert run.attempt_count == wk.MAX_ATTEMPTS + 1
    assert run.result_summary["error_code"] == "attempts_exhausted"
    assert run.error_message
    assert run.finished_at is not None


def test_recover_ignores_valid_lease(db):
    skill, ver = _make_skill(db)
    report = _make_report(db)
    run = _make_run(
        db,
        skill,
        ver,
        report,
        status="running",
        worker_id="live-worker",
        lease_until=datetime.now(timezone.utc) + timedelta(minutes=5),
        attempt_count=0,
    )

    stats = wk.recover_stale_runs(db)
    assert stats == {"requeued": 0, "failed": 0}
    db.refresh(run)
    assert run.status == "running"
    assert run.worker_id == "live-worker"


# ---------------------------------------------------------------------------
# 执行收尾（execute_claimed_run）
# ---------------------------------------------------------------------------


async def test_execute_terminal_exception_marks_failed(db, monkeypatch):
    skill, ver = _make_skill(db)
    report = _make_report(db)
    _make_run(db, skill, ver, report)
    run = wk.claim_next_run(db, "worker-1")

    async def boom(db_, run_):
        raise RuntimeError("boom")

    monkeypatch.setattr(rt, "_execute_filter_run", boom)
    await wk.execute_claimed_run(
        db, run, "worker-1", session_factory=_TestingSessionLocal
    )

    db.refresh(run)
    assert run.status == "failed"
    assert "boom" in (run.error_message or "")
    assert run.result_summary["error_code"] == "worker_exception"
    assert run.attempt_count == 1
    assert run.finished_at is not None
    assert run.lease_until is None  # 终态清租约


async def test_execute_cancelled_mid_loop(db, monkeypatch):
    """运行中取消：停止派发新 LLM 调用，落 cancelled 终态（不杀进程）。"""
    skill, ver = _make_skill(db)
    report = _make_report(db)
    _make_run(db, skill, ver, report)
    run = wk.claim_next_run(db, "worker-1")

    dispatches: list[int] = []

    async def fake_execute(db_, run_):
        for i in range(1000):
            dispatches.append(i)  # 模拟逐项 LLM 派发
            await asyncio.sleep(0.01)
        return run_

    monkeypatch.setattr(rt, "_execute_filter_run", fake_execute)

    async def _cancel_soon():
        await asyncio.sleep(0.15)
        with _TestingSessionLocal() as db2:
            await rt.cancel_run(db2, str(run.id), user_id="tester")

    result, _ = await asyncio.gather(
        wk.execute_claimed_run(
            db,
            run,
            "worker-1",
            session_factory=_TestingSessionLocal,
            heartbeat_interval=0.03,
        ),
        _cancel_soon(),
    )

    assert result.status == "cancelled"
    frozen = len(dispatches)
    assert frozen < 1000  # 未跑完整个循环
    await asyncio.sleep(0.1)
    assert len(dispatches) == frozen  # 取消后不再派发新调用
    db.refresh(run)
    assert run.status == "cancelled"
    assert run.lease_until is None


async def test_execute_discover_mode_dispatches_to_runtime(db, monkeypatch):
    """discover 模式分发到 runtime._execute_discover_run（Task 9 注册）。"""
    skill, ver = _make_skill(db, slug="discover-skill", mode="discover")
    report = _make_report(db)
    _make_run(db, skill, ver, report)
    run = wk.claim_next_run(db, "worker-1")

    called = {}

    async def fake_execute(db_, run_):
        called["run_id"] = run_.id
        return run_

    monkeypatch.setattr(rt, "_execute_discover_run", fake_execute)
    await wk.execute_claimed_run(
        db, run, "worker-1", session_factory=_TestingSessionLocal
    )

    assert called["run_id"] == run.id
    db.refresh(run)
    assert run.status == "running"  # 执行器替身未推进终态；分发本身已验证
    assert run.lease_until is None  # 正常收尾清租约


# ---------------------------------------------------------------------------
# 留存（retention）
# ---------------------------------------------------------------------------


def test_retention_deletes_old_keeps_newest_20_and_sets_null(db):
    skill, ver = _make_skill(db)
    report1 = _make_report(db, code="040008")
    report2 = _make_report(db, code="050001")
    old_ts = datetime.now(timezone.utc) - timedelta(days=200)
    new_ts = datetime.now(timezone.utc) - timedelta(days=10)

    # report1：22 条旧 + 3 条新 = 25 条 → 保留最新 20，删除最旧 5 条
    old_runs = [
        _make_run(
            db, skill, ver, report1, status="succeeded",
            created_at=old_ts + timedelta(minutes=i),
        )
        for i in range(22)
    ]
    for i in range(3):
        _make_run(
            db, skill, ver, report1, status="succeeded",
            created_at=new_ts + timedelta(minutes=i),
        )
    # report2：仅 5 条旧运行 → 不足 20 条保护线，全保留
    for i in range(5):
        _make_run(
            db, skill, ver, report2, status="succeeded",
            created_at=old_ts + timedelta(minutes=i),
        )

    # 关联一个将被删除的旧运行的 issue —— 留存删除绝不级联删 issue
    doomed = old_runs[0]
    issue = seed_issue(db, report1)
    issue.skill_run_id = doomed.id
    db.commit()

    deleted = wk.purge_old_runs(db)
    assert deleted == 5

    remaining1 = (
        db.query(AuditSkillRun).filter(AuditSkillRun.report_id == report1.id).count()
    )
    assert remaining1 == 20
    remaining2 = (
        db.query(AuditSkillRun).filter(AuditSkillRun.report_id == report2.id).count()
    )
    assert remaining2 == 5  # newest-20 保护优先于 180 天门槛

    # FK ON DELETE SET NULL：issue 保留，skill_run_id 置空
    db.refresh(issue)
    assert issue is not None
    assert issue.skill_run_id is None
    assert db.query(AuditIssue).count() == 1


def test_retention_keeps_recent_rows(db):
    skill, ver = _make_skill(db)
    report = _make_report(db)
    for i in range(25):
        _make_run(
            db, skill, ver, report, status="succeeded",
            created_at=datetime.now(timezone.utc) - timedelta(days=10, minutes=i),
        )
    assert wk.purge_old_runs(db) == 0  # 全部 <180 天，不删
    assert db.query(AuditSkillRun).count() == 25


# ---------------------------------------------------------------------------
# --check 模式
# ---------------------------------------------------------------------------


def test_check_connectivity_ok():
    assert wk.check_connectivity(session_factory=_TestingSessionLocal) is True


def test_check_connectivity_failure_returns_false():
    def _broken():
        raise RuntimeError("no db")

    assert wk.check_connectivity(session_factory=_broken) is False


def test_main_check_mode_exit_code(monkeypatch):
    monkeypatch.setattr(wk, "check_connectivity", lambda **kw: True)
    assert wk.main(["--check"]) == 0
