"""Channel L 共享运行时 —— filter 路径与运行台账测试

覆盖（与任务锁定语义一一对应）：
- UFA 绕过：候选 rule_code=UFA-* 不调 LLM；skip_ufa=false 仍绕过；
  data_validator 来源不当作 UFA；已落库 issue 经 rule_id→Rule.code /
  unified_rule_id→UnifiedRule.code 解析，无法解析绝不当作 UFA
- pipeline 结果形状与 _batch_llm_review 完全一致：
  confirmed=false → None；true → keep+ai_suggestion；null/超时 → keep+unreviewed
- per-report 活跃锁：robot/api 的 queued/running 互斥（ChannelLConflict.active_run_id），
  pipeline trigger 既不阻塞按需运行、也不被按需运行阻塞
- ondemand 开关：audit_channel_l_ondemand_enabled=false → start_run 拒绝且不落 run 行
- 失败错误码：缺 LLM key → failed/llm_key_missing（pipeline 仍全部保留、不失败）；
  熔断器打开 → failed/circuit_open
- ai_suggestion [通道L…] 前缀幂等：两次运行只剩一个前缀
- scope 截断：severity(danger>warning>info) 排序后截断，truncated/dropped 入账
- 模板路径：user_prompt_template 非空 → 直接 chat_json（system+user 双消息）；
  空 → 回退 call_llm_for_review（签名冻结）
- 成本可观测：llm_calls / token_usage(prompt/completion) 写入 result_summary
"""

import asyncio
import uuid
from types import SimpleNamespace

import pytest
from sqlalchemy import select as sa_select

from app.core.circuit_breaker import CircuitBreaker
from app.models.models import (
    AuditIssue,
    AuditSkill,
    AuditSkillRun,
    AuditSkillVersion,
    SystemConfig,
)
from app.services import channel_l_runtime as rt
from app.services.rule_models import IssueCandidate
from tests.conftest import _TestingSessionLocal, seed_fund, seed_issue, seed_report, seed_rule

# ---------------------------------------------------------------------------
# 构造辅助（对齐 test_audit_pipeline_units.py 的 IssueCandidate 构造方式）
# ---------------------------------------------------------------------------


def _cand(**kw) -> IssueCandidate:
    defaults = dict(
        rule_code="R1",
        severity="warning",
        section_id="sec1",
        title="测试问题",
        description="问题描述",
    )
    defaults.update(kw)
    return IssueCandidate(**defaults)


def _empty_structured():
    sec = SimpleNamespace(id="sec1", title="章节一", full_text="章节内容", paragraphs=[])
    return SimpleNamespace(sections=[sec])


def _rule(**kw):
    defaults = dict(id=uuid.uuid4(), code="R1", description="规则描述")
    defaults.update(kw)
    return SimpleNamespace(**defaults)


def _make_filter_version(db, *, template="", config=None, slug="filter-non-ufa-issues"):
    """造一个 published 状态的 filter 技能 + 版本，返回版本对象。"""
    skill = AuditSkill(
        id=uuid.uuid4(),
        slug=slug,
        name="非 UFA 问题复核",
        description="test",
        mode="filter",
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
        system_prompt="你是复核专家",
        user_prompt_template=template,
        config=config
        or {
            "scope": {"skip_ufa": True, "max_candidates": 200},
            "llm": {"temperature": 0.1, "max_tokens": 2000, "per_item_timeout_sec": 30},
            "filter": {
                "on_confirmed_false": "skip_persist",
                "on_confirmed_null": "keep_unreviewed",
            },
        },
    )
    db.add(ver)
    db.flush()
    skill.published_version_id = ver.id
    db.commit()
    db.refresh(ver)
    return ver


def _default_filter_version(db):
    return _make_filter_version(db)


@pytest.fixture()
def llm_key(monkeypatch):
    """让运行时通过 LLM key 门（默认 settings.LLM_API_KEY 为空）。"""
    monkeypatch.setattr(rt, "settings", SimpleNamespace(LLM_API_KEY="test-key"))


@pytest.fixture()
def no_llm_key(monkeypatch):
    monkeypatch.setattr(rt, "settings", SimpleNamespace(LLM_API_KEY=""))


def _open_breaker():
    breaker = CircuitBreaker()
    for _ in range(breaker.failure_threshold):
        breaker.record_failure()
    assert not breaker.allow()
    return breaker


# ---------------------------------------------------------------------------
# pipeline 路径：结果形状契约（与 _batch_llm_review 完全一致）
# ---------------------------------------------------------------------------


async def test_ufa_bypass_no_llm(db, llm_key, monkeypatch):
    ver = _default_filter_version(db)
    calls = []

    async def fake_review(**kwargs):
        calls.append(kwargs)
        return {"confirmed": True, "reasoning": "x", "confidence": 1}

    monkeypatch.setattr("app.services.robot_service.call_llm_for_review", fake_review)
    results = await rt.run_filter_for_pipeline(
        candidates=[_cand(rule_code="UFA-1")],
        structured=_empty_structured(),
        rule_map={},
        skill_version=ver,
        call_llm_for_review=fake_review,
    )
    assert calls == []
    assert results[0]["skip"] is False


async def test_confirmed_false_skips_pipeline_candidate(db, llm_key):
    ver = _default_filter_version(db)

    async def reject(**kwargs):
        return {"confirmed": False, "reasoning": "no", "confidence": 0.9}

    results = await rt.run_filter_for_pipeline(
        candidates=[_cand(rule_code="R1")],
        structured=_empty_structured(),
        rule_map={"R1": _rule()},
        skill_version=ver,
        call_llm_for_review=reject,
    )
    assert results[0] is None


async def test_confirmed_true_keeps_with_suggestion(db, llm_key):
    ver = _default_filter_version(db)

    async def confirm(**kwargs):
        return {"confirmed": True, "reasoning": "成立", "confidence": 0.9}

    results = await rt.run_filter_for_pipeline(
        candidates=[_cand()],
        structured=_empty_structured(),
        rule_map={"R1": _rule()},
        skill_version=ver,
        call_llm_for_review=confirm,
    )
    assert results[0] == {"ai_suggestion": "成立", "skip": False}


async def test_confirmed_none_marked_unreviewed(db, llm_key):
    ver = _default_filter_version(db)

    async def unknown(**kwargs):
        return {"confirmed": None, "reasoning": "调用失败", "confidence": 0.0}

    results = await rt.run_filter_for_pipeline(
        candidates=[_cand()],
        structured=_empty_structured(),
        rule_map={"R1": _rule()},
        skill_version=ver,
        call_llm_for_review=unknown,
    )
    assert results[0]["skip"] is False
    assert results[0]["unreviewed"] is True
    assert "[未复核]" in results[0]["ai_suggestion"]


async def test_total_timeout_keeps_rejected_marks_pending_unreviewed(db, llm_key, monkeypatch):
    """总超时清扫只标记真正未完成的候选：已否决（None）项保持 None 不被复活。

    （回归守卫：修复前清扫会按 results[i] is None 改写，把 confirmed=false
    的已否决项复活为未复核保留。）
    """
    monkeypatch.setattr(rt, "_LLM_REVIEW_TIMEOUT_SEC", 0.3)
    ver = _default_filter_version(db)

    async def mixed(**kwargs):
        if kwargs["issue_title"] == "快拒":
            return {"confirmed": False, "reasoning": "误报", "confidence": 0.9}
        await asyncio.sleep(10)  # 远超总超时
        return {"confirmed": True, "reasoning": "x", "confidence": 1}

    results = await rt.run_filter_for_pipeline(
        candidates=[_cand(title="快拒"), _cand(title="慢一"), _cand(title="慢二")],
        structured=_empty_structured(),
        rule_map={"R1": _rule()},
        skill_version=ver,
        call_llm_for_review=mixed,
    )
    assert results[0] is None  # 已否决：保持 None（confirmed=false 永不入库）
    assert results[1]["unreviewed"] is True
    assert "超时" in results[1]["ai_suggestion"]
    assert results[2]["unreviewed"] is True
    assert "超时" in results[2]["ai_suggestion"]


async def test_data_validator_source_not_treated_as_ufa(db, llm_key):
    """issue_source=data_validator 但业务码非 UFA- → 必须走 LLM。"""
    ver = _default_filter_version(db)
    calls = []

    async def fake_review(**kwargs):
        calls.append(kwargs)
        return {"confirmed": True, "reasoning": "x", "confidence": 1}

    results = await rt.run_filter_for_pipeline(
        candidates=[_cand(rule_code="R1", issue_source="data_validator")],
        structured=_empty_structured(),
        rule_map={"R1": _rule()},
        skill_version=ver,
        call_llm_for_review=fake_review,
    )
    assert len(calls) == 1
    assert results[0]["skip"] is False


async def test_skip_ufa_false_still_bypasses(db, llm_key):
    """UFA 绕过无条件生效 —— config.scope.skip_ufa=false 也不送 LLM。"""
    ver = _make_filter_version(
        db,
        config={
            "scope": {"skip_ufa": False, "max_candidates": 200},
            "llm": {"temperature": 0.1, "max_tokens": 2000, "per_item_timeout_sec": 30},
        },
    )
    calls = []

    async def fake_review(**kwargs):
        calls.append(kwargs)
        return {"confirmed": True, "reasoning": "x", "confidence": 1}

    results = await rt.run_filter_for_pipeline(
        candidates=[_cand(rule_code="UFA-9")],
        structured=_empty_structured(),
        rule_map={"UFA-9": _rule(code="UFA-9")},
        skill_version=ver,
        call_llm_for_review=fake_review,
    )
    assert calls == []
    assert results[0]["skip"] is False


async def test_scope_truncation_orders_and_flags(db, llm_key):
    """max_candidates=2：danger/warning 优先复核，info 被截断为未复核保留。"""
    fund = seed_fund(db)
    report = seed_report(db, fund)
    ver = _make_filter_version(
        db,
        config={
            "scope": {"skip_ufa": True, "max_candidates": 2},
            "llm": {"temperature": 0.1, "max_tokens": 2000, "per_item_timeout_sec": 30},
        },
    )

    async def confirm(**kwargs):
        return {"confirmed": True, "reasoning": "ok", "confidence": 0.9}

    candidates = [
        _cand(severity="info", title="提示问题"),
        _cand(severity="danger", title="严重问题"),
        _cand(severity="warning", title="警告问题"),
    ]
    results = await rt.run_filter_for_pipeline(
        db=db,
        report_id=str(report.id),
        candidates=candidates,
        structured=_empty_structured(),
        rule_map={"R1": _rule()},
        skill_version=ver,
        call_llm_for_review=confirm,
    )
    # info 被截断：保留但标记未复核
    assert results[0]["skip"] is False
    assert results[0]["unreviewed"] is True
    # danger / warning 进入复核
    assert results[1] == {"ai_suggestion": "ok", "skip": False}
    assert results[2] == {"ai_suggestion": "ok", "skip": False}

    run = db.query(AuditSkillRun).filter(AuditSkillRun.trigger == "pipeline").one()
    assert run.result_summary["truncated"] is True
    assert run.result_summary["dropped"] == 1


# ---------------------------------------------------------------------------
# 台账：per-report 活跃锁与 trigger 隔离
# ---------------------------------------------------------------------------


async def test_second_active_run_conflicts(db):
    fund = seed_fund(db)
    report = seed_report(db, fund)
    ver = _default_filter_version(db)

    req = rt.StartRunRequest(report_id=str(report.id), skill_id=str(ver.skill_id), trigger="api")
    run1 = await rt.start_run(db, req)
    assert run1.status == "queued"

    with pytest.raises(rt.ChannelLConflict) as exc_info:
        await rt.start_run(db, req)
    assert exc_info.value.active_run_id == str(run1.id)


async def test_pipeline_trigger_bypasses_lock(db, llm_key):
    """存在 running 的 api 运行时，pipeline 路径不受锁影响。"""
    fund = seed_fund(db)
    report = seed_report(db, fund)
    ver = _default_filter_version(db)
    await rt.start_run(
        db, rt.StartRunRequest(report_id=str(report.id), skill_id=str(ver.skill_id), trigger="api")
    )

    async def confirm(**kwargs):
        return {"confirmed": True, "reasoning": "ok", "confidence": 0.9}

    results = await rt.run_filter_for_pipeline(
        db=db,
        report_id=str(report.id),
        candidates=[_cand()],
        structured=_empty_structured(),
        rule_map={"R1": _rule()},
        skill_version=ver,
        call_llm_for_review=confirm,
    )
    assert len(results) == 1
    assert results[0]["skip"] is False
    pipe_runs = db.query(AuditSkillRun).filter(AuditSkillRun.trigger == "pipeline").all()
    assert len(pipe_runs) == 1
    assert pipe_runs[0].status == "succeeded"


async def test_ondemand_ignores_pipeline_running(db):
    """pipeline 的 running 运行不阻塞按需 start_run。"""
    fund = seed_fund(db)
    report = seed_report(db, fund)
    ver = _default_filter_version(db)
    db.add(
        AuditSkillRun(
            id=uuid.uuid4(),
            skill_id=ver.skill_id,
            skill_version_id=ver.id,
            report_id=report.id,
            trigger="pipeline",
            status="running",
            progress={},
            result_summary={},
        )
    )
    db.commit()

    run = await rt.start_run(
        db, rt.StartRunRequest(report_id=str(report.id), skill_id=str(ver.skill_id), trigger="api")
    )
    assert run.status == "queued"


async def test_cancel_run(db):
    fund = seed_fund(db)
    report = seed_report(db, fund)
    ver = _default_filter_version(db)
    run = await rt.start_run(
        db, rt.StartRunRequest(report_id=str(report.id), skill_id=str(ver.skill_id), trigger="api")
    )
    cancelled = await rt.cancel_run(db, str(run.id), user_id=str(uuid.uuid4()))
    assert cancelled.status == "cancelled"
    with pytest.raises(ValueError):
        await rt.cancel_run(db, str(run.id), user_id=str(uuid.uuid4()))


async def test_cancel_running_run_and_finished_run_rejected(db):
    """条件更新守卫：running 可取消；已结束运行取消抛错且状态不变。"""
    fund = seed_fund(db)
    report = seed_report(db, fund)
    ver = _default_filter_version(db)
    run = await rt.start_run(
        db, rt.StartRunRequest(report_id=str(report.id), skill_id=str(ver.skill_id), trigger="api")
    )
    run.status = "running"  # 模拟 worker 已认领
    db.commit()

    cancelled = await rt.cancel_run(db, str(run.id), user_id=str(uuid.uuid4()))
    assert cancelled.status == "cancelled"

    run2 = await rt.start_run(
        db, rt.StartRunRequest(report_id=str(report.id), skill_id=str(ver.skill_id), trigger="api")
    )
    run2.status = "succeeded"
    db.commit()
    with pytest.raises(ValueError):
        await rt.cancel_run(db, str(run2.id), user_id=str(uuid.uuid4()))
    db.refresh(run2)
    assert run2.status == "succeeded"  # 未被取消改动


async def test_execute_run_skips_cancelled(db, llm_key, monkeypatch):
    """cancel/claim 竞态守卫：执行器复读状态，已取消运行绝不复活。"""
    fund = seed_fund(db)
    report = seed_report(db, fund)
    rule = seed_rule(db, code="R1")
    issue = seed_issue(db, report, rule_id=rule.id)
    ver = _default_filter_version(db)

    async def boom(**kwargs):
        raise AssertionError("已取消运行不应执行")

    monkeypatch.setattr("app.services.robot_service.call_llm_for_review", boom)

    run = await rt.start_run(
        db, rt.StartRunRequest(report_id=str(report.id), skill_id=str(ver.skill_id), trigger="api")
    )
    await rt.cancel_run(db, str(run.id), user_id=str(uuid.uuid4()))
    await rt._execute_filter_run(db, run)

    db.refresh(run)
    db.refresh(issue)
    assert run.status == "cancelled"  # 不被执行器改写为 running/failed
    assert issue.ai_suggestion is None


async def test_execute_run_cancel_mid_loop_keeps_completed(db, llm_key, monkeypatch):
    """逐项取消合作（spec §4.3 锁定语义）：2/4 完成后取消 ——
    已完成条目生效（提交落库、全新会话可见），不再派发新 LLM 调用，
    未派发条目保持未复核，落 cancelled 终态且 progress.done 反映已完成数。"""
    fund = seed_fund(db)
    report = seed_report(db, fund)
    rule = seed_rule(db, code="R1")
    for i in range(4):
        seed_issue(db, report, rule_id=rule.id, title=f"问题{i}")
    ver = _default_filter_version(db)  # 空模板 → 回退 call_llm_for_review 路径

    # 并发度压到 2：取消翻转时后两条尚未取得信号量（保证未派发）
    monkeypatch.setattr(rt, "_LLM_REVIEW_CONCURRENCY", 2)

    calls: list[dict] = []

    async def review_and_cancel(**kwargs):
        calls.append(kwargs)
        if len(calls) == 2:
            # 第 2 条派发时翻转取消。经执行器同一会话提交 —— SQLite 单连接
            # 测试限制；PG 下由 API 进程 cancel_run 提交，标量复读效果一致
            await rt.cancel_run(db, str(run.id), user_id="tester")
        return {"confirmed": True, "reasoning": "成立", "confidence": 0.9}

    monkeypatch.setattr("app.services.robot_service.call_llm_for_review", review_and_cancel)

    run = await rt.start_run(
        db, rt.StartRunRequest(report_id=str(report.id), skill_id=str(ver.skill_id), trigger="api")
    )
    await rt._execute_filter_run(db, run)

    # 翻转后零新增派发
    assert len(calls) == 2

    db.refresh(run)
    assert run.status == "cancelled"
    assert run.finished_at is not None
    assert run.progress["done"] == 2  # 已完成条目数
    assert run.progress["total"] == 4
    assert run.progress["message"] == "cancelled"
    assert run.result_summary["cancelled"] is True
    assert run.result_summary["confirmed"] == 2
    assert run.result_summary["not_dispatched"] == 2

    # 已完成 2 条生效 —— 全新会话可见（已提交）；未派发 2 条保持未复核
    with _TestingSessionLocal() as fresh:
        rows = fresh.query(AuditIssue).filter(AuditIssue.report_id == report.id).all()
        assert len(rows) == 4
        reviewed = [r for r in rows if r.ai_suggestion is not None]
        assert len(reviewed) == 2
        assert {r.ai_suggestion for r in reviewed} == {"[通道L复核] 成立"}
        # 按需路径永不改 issue.status、永不删除
        assert all(r.status == "待处理" for r in rows)


async def test_execute_run_item_error_marks_partial(db, llm_key, monkeypatch):
    """单项复核异常：计数后继续，run 终态 partial；进度 total 从起点即真实。"""
    fund = seed_fund(db)
    report = seed_report(db, fund)
    rule = seed_rule(db, code="R1")
    bad = seed_issue(db, report, rule_id=rule.id, title="坏问题")
    good = seed_issue(db, report, rule_id=rule.id, title="好问题")
    ver = _default_filter_version(db)

    async def flaky(**kwargs):
        if kwargs["issue_title"] == "坏问题":
            raise RuntimeError("LLM boom")
        return {"confirmed": True, "reasoning": "成立", "confidence": 0.9}

    monkeypatch.setattr("app.services.robot_service.call_llm_for_review", flaky)

    run = await rt.start_run(
        db, rt.StartRunRequest(report_id=str(report.id), skill_id=str(ver.skill_id), trigger="api")
    )
    await rt._execute_filter_run(db, run)

    db.refresh(bad)
    db.refresh(good)
    assert run.status == "partial"
    assert run.result_summary["item_errors"] == 1
    assert run.result_summary["confirmed"] == 1
    assert bad.ai_suggestion is None  # 异常项不写建议
    assert good.ai_suggestion == "[通道L复核] 成立"
    assert run.progress == {"done": 2, "total": 2, "message": "done"}


async def test_execute_run_records_items_detail(db, llm_key, monkeypatch):
    """逐条明细落盘（机器人「否决的是哪条」追问的确定性数据源）：
    confirmed/rejected/unreviewed 各一条写入 result_summary["items"]，
    含 issue_id/title/verdict/reason，items_truncated 为 False。"""
    fund = seed_fund(db)
    report = seed_report(db, fund)
    rule = seed_rule(db, code="R1")
    seed_issue(db, report, rule_id=rule.id, title="确认的问题")
    seed_issue(db, report, rule_id=rule.id, title="否决的问题")
    seed_issue(db, report, rule_id=rule.id, title="未复核的问题")
    ver = _default_filter_version(db)

    verdicts = {
        "确认的问题": {"confirmed": True, "reasoning": "成立", "confidence": 0.9},
        "否决的问题": {"confirmed": False, "reasoning": "误报：左右值口径一致", "confidence": 0.8},
        "未复核的问题": {"confirmed": None, "reasoning": "LLM 输出解析失败", "confidence": 0.0},
    }

    async def fake_review(**kwargs):
        return verdicts[kwargs["issue_title"]]

    monkeypatch.setattr("app.services.robot_service.call_llm_for_review", fake_review)

    run = await rt.start_run(
        db, rt.StartRunRequest(report_id=str(report.id), skill_id=str(ver.skill_id), trigger="api")
    )
    await rt._execute_filter_run(db, run)

    db.refresh(run)
    assert run.status == "succeeded"
    items = run.result_summary["items"]
    assert len(items) == 3
    by_title = {it["title"]: it for it in items}
    assert by_title["确认的问题"]["verdict"] == "confirmed"
    assert by_title["确认的问题"]["reason"] == "成立"
    assert by_title["否决的问题"]["verdict"] == "rejected"
    assert by_title["否决的问题"]["reason"] == "误报：左右值口径一致"
    assert by_title["未复核的问题"]["verdict"] == "unreviewed"
    assert all(it["issue_id"] for it in items)
    assert run.result_summary["items_truncated"] is False


async def test_execute_run_writes_progress_per_item(db, llm_key, monkeypatch):
    """每条目至多一次写库（spec §4.3-1 锁定）：多条目运行中 progress.done
    单调推进，且至少一个 0 < done < total 的中间值落库可被 SSE 轮询观测。"""
    fund = seed_fund(db)
    report = seed_report(db, fund)
    rule = seed_rule(db, code="R1")
    for i in range(3):
        seed_issue(db, report, rule_id=rule.id, title=f"问题{i}")
    ver = _default_filter_version(db)

    # 并发压到 1：逐项完成，快照序列确定
    monkeypatch.setattr(rt, "_LLM_REVIEW_CONCURRENCY", 1)

    run = await rt.start_run(
        db, rt.StartRunRequest(report_id=str(report.id), skill_id=str(ver.skill_id), trigger="api")
    )
    run_id = run.id

    snapshots: list[int] = []

    async def review_and_snapshot(**kwargs):
        # 每条目复核期间快照库内进度（标量查询绕开 identity map，与执行器同会话
        # —— SQLite 单连接测试限制；PG 下 SSE 由另一进程轮询，语义一致）
        with db.no_autoflush:
            progress = db.execute(
                sa_select(AuditSkillRun.progress).where(AuditSkillRun.id == run_id)
            ).scalar_one()
        snapshots.append(progress["done"])
        return {"confirmed": True, "reasoning": "成立", "confidence": 0.9}

    monkeypatch.setattr("app.services.robot_service.call_llm_for_review", review_and_snapshot)

    await rt._execute_filter_run(db, run)

    db.refresh(run)
    assert run.status == "succeeded"
    assert run.progress == {"done": 3, "total": 3, "message": "done"}
    # 第 N 条派发时库内 done == N-1：逐项单调推进且经过中间值（修复前恒为 [0, 0, 0]）
    assert snapshots == [0, 1, 2]
    assert any(0 < d < 3 for d in snapshots)


# ---------------------------------------------------------------------------
# ondemand 开关
# ---------------------------------------------------------------------------


async def test_ondemand_flag_disabled_blocks_start(db):
    fund = seed_fund(db)
    report = seed_report(db, fund)
    ver = _default_filter_version(db)
    db.add(SystemConfig(key="audit_channel_l_ondemand_enabled", value="false"))
    db.commit()

    with pytest.raises(rt.ChannelLOndemandDisabled):
        await rt.start_run(
            db,
            rt.StartRunRequest(report_id=str(report.id), skill_id=str(ver.skill_id), trigger="api"),
        )
    assert db.query(AuditSkillRun).count() == 0


# ---------------------------------------------------------------------------
# on-demand 执行：ai_suggestion 前缀幂等 + 永不改 status/删除
# ---------------------------------------------------------------------------


async def test_ai_suggestion_prefix_idempotent_two_runs(db, llm_key, monkeypatch):
    fund = seed_fund(db)
    report = seed_report(db, fund)
    rule = seed_rule(db, code="R1")
    issue = seed_issue(db, report, rule_id=rule.id)
    ver = _default_filter_version(db)  # 空模板 → fallback 路径

    state = {"reasoning": "理由一"}

    async def fake_review(**kwargs):
        return {"confirmed": True, "reasoning": state["reasoning"], "confidence": 0.9}

    monkeypatch.setattr("app.services.robot_service.call_llm_for_review", fake_review)

    run1 = await rt.start_run(
        db, rt.StartRunRequest(report_id=str(report.id), skill_id=str(ver.skill_id), trigger="api")
    )
    await rt._execute_filter_run(db, run1)
    db.refresh(issue)
    assert issue.ai_suggestion == "[通道L复核] 理由一"
    assert issue.status == "待处理"  # 永不改 status

    state["reasoning"] = "理由二"
    run2 = await rt.start_run(
        db, rt.StartRunRequest(report_id=str(report.id), skill_id=str(ver.skill_id), trigger="api")
    )
    await rt._execute_filter_run(db, run2)
    db.refresh(issue)
    assert issue.ai_suggestion == "[通道L复核] 理由二"
    assert issue.ai_suggestion.count("[通道L") == 1
    assert run2.status == "succeeded"


async def test_rejected_issue_marked_suspected_false_positive(db, llm_key, monkeypatch):
    """复核否决（confirmed=False）：写入 [通道L·疑似误报] 前缀供前端标注，仍不改 status。"""
    fund = seed_fund(db)
    report = seed_report(db, fund)
    rule = seed_rule(db, code="R1")
    issue = seed_issue(db, report, rule_id=rule.id)
    ver = _default_filter_version(db)  # 空模板 → fallback 路径

    async def fake_review(**kwargs):
        return {"confirmed": False, "reasoning": "口径一致，非问题", "confidence": 0.9}

    monkeypatch.setattr("app.services.robot_service.call_llm_for_review", fake_review)

    run = await rt.start_run(
        db, rt.StartRunRequest(report_id=str(report.id), skill_id=str(ver.skill_id), trigger="api")
    )
    await rt._execute_filter_run(db, run)
    db.refresh(issue)

    assert issue.ai_suggestion == "[通道L·疑似误报] 口径一致，非问题"
    assert issue.status == "待处理"  # 永不改 status、永不删除
    assert run.result_summary["rejected"] == 1


async def test_rejected_then_confirmed_prefix_switches_no_stack(db, llm_key, monkeypatch):
    """误报↔成立之间重复运行：前缀切换不叠加、不残留旧标记。"""
    fund = seed_fund(db)
    report = seed_report(db, fund)
    rule = seed_rule(db, code="R1")
    issue = seed_issue(db, report, rule_id=rule.id)
    ver = _default_filter_version(db)

    verdict = {"confirmed": False, "reasoning": "疑似误报"}

    async def fake_review(**kwargs):
        return {**verdict, "confidence": 0.9}

    monkeypatch.setattr("app.services.robot_service.call_llm_for_review", fake_review)

    run1 = await rt.start_run(
        db, rt.StartRunRequest(report_id=str(report.id), skill_id=str(ver.skill_id), trigger="api")
    )
    await rt._execute_filter_run(db, run1)
    db.refresh(issue)
    assert issue.ai_suggestion == "[通道L·疑似误报] 疑似误报"

    verdict.update(confirmed=True, reasoning="成立")
    run2 = await rt.start_run(
        db, rt.StartRunRequest(report_id=str(report.id), skill_id=str(ver.skill_id), trigger="api")
    )
    await rt._execute_filter_run(db, run2)
    db.refresh(issue)
    assert issue.ai_suggestion == "[通道L复核] 成立"
    assert issue.ai_suggestion.count("[通道L") == 1


async def test_execute_run_ufa_bypass_and_unresolvable_not_ufa(db, llm_key, monkeypatch):
    """已落库 issue：rule_id→Rule.code=UFA-* 绕过；无规则可解析的 issue 不当作 UFA。"""
    fund = seed_fund(db)
    report = seed_report(db, fund)
    ufa_rule = seed_rule(db, code="UFA-3")
    ufa_issue = seed_issue(db, report, rule_id=ufa_rule.id, title="勾稽问题")
    plain_issue = seed_issue(db, report, rule_id=None, title="无规则问题")
    ver = _default_filter_version(db)

    calls = []

    async def fake_review(**kwargs):
        calls.append(kwargs)
        return {"confirmed": True, "reasoning": "成立", "confidence": 0.9}

    monkeypatch.setattr("app.services.robot_service.call_llm_for_review", fake_review)

    run = await rt.start_run(
        db, rt.StartRunRequest(report_id=str(report.id), skill_id=str(ver.skill_id), trigger="api")
    )
    await rt._execute_filter_run(db, run)

    db.refresh(ufa_issue)
    db.refresh(plain_issue)
    assert ufa_issue.ai_suggestion is None  # 绕过：不写建议
    assert plain_issue.ai_suggestion == "[通道L复核] 成立"  # 非 UFA：正常复核
    assert len(calls) == 1  # 只有无规则问题送 LLM
    assert run.result_summary["bypassed_ufa"] == 1


async def test_execute_run_banned_word_bypasses_quota_and_llm(db, llm_key, monkeypatch):
    fund = seed_fund(db)
    report = seed_report(db, fund)
    banned = seed_issue(
        db, report, severity="danger", title="禁用词问题", issue_source="banned_word",
    )
    plain = seed_issue(
        db, report, severity="warning", title="普通文字问题", issue_source="ai_audit",
    )
    ver = _make_filter_version(
        db,
        config={
            "scope": {"skip_ufa": True, "max_candidates": 1},
            "llm": {"temperature": 0.1, "max_tokens": 2000, "per_item_timeout_sec": 30},
        },
    )
    calls = []

    async def fake_review(**kwargs):
        calls.append(kwargs)
        return {"confirmed": True, "reasoning": "成立", "confidence": 0.9}

    monkeypatch.setattr("app.services.robot_service.call_llm_for_review", fake_review)
    run = await rt.start_run(
        db, rt.StartRunRequest(report_id=str(report.id), skill_id=str(ver.skill_id), trigger="api")
    )
    await rt._execute_filter_run(db, run)

    db.refresh(banned)
    db.refresh(plain)
    assert [call["issue_title"] for call in calls] == ["普通文字问题"]
    assert banned.ai_suggestion is None
    assert plain.ai_suggestion == "[通道L复核] 成立"
    assert run.result_summary["total"] == 2
    assert run.result_summary["reviewed_scope"] == 1
    assert run.result_summary["bypassed_ufa"] == 0


# ---------------------------------------------------------------------------
# 失败错误码
# ---------------------------------------------------------------------------


async def test_missing_llm_key_pipeline_keeps_issues_and_marks_run(db, no_llm_key):
    """pipeline 双闸门路径保持今日行为：缺 key → 全部保留，pipeline 不失败；
    台账记 failed/llm_key_missing。"""
    fund = seed_fund(db)
    report = seed_report(db, fund)
    ver = _default_filter_version(db)

    async def boom(**kwargs):
        raise AssertionError("不应调用 LLM")

    results = await rt.run_filter_for_pipeline(
        db=db,
        report_id=str(report.id),
        candidates=[_cand()],
        structured=_empty_structured(),
        rule_map={"R1": _rule()},
        skill_version=ver,
        call_llm_for_review=boom,
    )
    assert results == [{"ai_suggestion": None, "skip": False}]
    run = db.query(AuditSkillRun).filter(AuditSkillRun.trigger == "pipeline").one()
    assert run.status == "failed"
    assert run.result_summary["error_code"] == "llm_key_missing"
    # 统一约定：error_message 存人类可读消息，机器码只在 result_summary["error_code"]
    assert run.error_message == "LLM_API_KEY 未配置"


async def test_missing_llm_key_execute_run_fails(db, no_llm_key):
    fund = seed_fund(db)
    report = seed_report(db, fund)
    ver = _default_filter_version(db)
    run = await rt.start_run(
        db, rt.StartRunRequest(report_id=str(report.id), skill_id=str(ver.skill_id), trigger="api")
    )
    await rt._execute_filter_run(db, run)
    assert run.status == "failed"
    assert run.result_summary["error_code"] == "llm_key_missing"


# ---------------------------------------------------------------------------
# 零 LLM 模式服务入口守卫（FR-M6）：start_run / run_filter_for_pipeline /
# _execute_filter_run 三个入口全部显式终止，零 LLM 调用、无 queued 副作用
# ---------------------------------------------------------------------------


async def test_start_run_zero_llm_rejected_without_queued_side_effect(db, monkeypatch):
    """零 LLM 模式：start_run 直接拒绝（ZeroLlmModeEnabled），不落 queued 台账。"""
    from app.core.llm_client import ZeroLlmModeEnabled

    fund = seed_fund(db)
    report = seed_report(db, fund)
    ver = _default_filter_version(db)
    monkeypatch.setattr(
        rt, "settings", SimpleNamespace(LLM_API_KEY="test-key", SERVER_ZERO_LLM_MODE=True)
    )

    with pytest.raises(ZeroLlmModeEnabled):
        await rt.start_run(
            db,
            rt.StartRunRequest(
                report_id=str(report.id), skill_id=str(ver.skill_id), trigger="api"
            ),
        )
    assert db.query(AuditSkillRun).count() == 0


async def test_run_filter_for_pipeline_zero_llm_keeps_candidates_without_llm(
    db, monkeypatch
):
    """零 LLM 模式：pipeline 入口不进入复核循环（不得被吞成
    「[未复核] LLM 复核异常」），全部候选保留，台账 failed/zero_llm_mode。"""
    fund = seed_fund(db)
    report = seed_report(db, fund)
    ver = _default_filter_version(db)
    monkeypatch.setattr(
        rt, "settings", SimpleNamespace(LLM_API_KEY="test-key", SERVER_ZERO_LLM_MODE=True)
    )

    async def boom(**kwargs):
        raise AssertionError("零 LLM 模式不应调用 LLM")

    monkeypatch.setattr(rt, "get_audit_client", lambda: SimpleNamespace(chat_json=boom))

    results = await rt.run_filter_for_pipeline(
        db=db,
        report_id=str(report.id),
        candidates=[_cand()],
        structured=_empty_structured(),
        rule_map={"R1": _rule()},
        skill_version=ver,
        call_llm_for_review=boom,
    )
    assert results == [{"ai_suggestion": None, "skip": False}]
    run = db.query(AuditSkillRun).filter(AuditSkillRun.trigger == "pipeline").one()
    assert run.status == "failed"
    assert run.result_summary["error_code"] == "zero_llm_mode"
    assert run.result_summary["llm_calls"] == 0
    assert "零 LLM 模式" in (run.error_message or "")


async def test_execute_filter_run_zero_llm_fails_before_item_loop(db, monkeypatch):
    """零 LLM 模式：执行入口直接 failed/zero_llm_mode，
    条目不得被吞成 item_errors/partial，零 LLM 调用。"""
    fund = seed_fund(db)
    report = seed_report(db, fund)
    rule = seed_rule(db, code="R1")
    issue = seed_issue(db, report, rule_id=rule.id)
    ver = _default_filter_version(db)
    run = AuditSkillRun(
        id=uuid.uuid4(),
        skill_id=ver.skill_id,
        skill_version_id=ver.id,
        report_id=report.id,
        trigger="api",
        status="queued",
        progress={"done": 0, "total": 0, "message": ""},
        result_summary={},
    )
    db.add(run)
    db.commit()
    db.refresh(run)

    monkeypatch.setattr(
        rt, "settings", SimpleNamespace(LLM_API_KEY="test-key", SERVER_ZERO_LLM_MODE=True)
    )

    async def boom(**kwargs):
        raise AssertionError("零 LLM 模式不应调用 LLM")

    monkeypatch.setattr("app.services.robot_service.call_llm_for_review", boom)

    await rt._execute_filter_run(db, run)

    db.refresh(run)
    db.refresh(issue)
    assert run.status == "failed"
    assert run.result_summary["error_code"] == "zero_llm_mode"
    assert "item_errors" not in run.result_summary
    assert run.result_summary["llm_calls"] == 0
    assert issue.ai_suggestion is None


async def test_circuit_open_execute_run_fails(db, llm_key, monkeypatch):
    fund = seed_fund(db)
    report = seed_report(db, fund)
    ver = _default_filter_version(db)
    monkeypatch.setattr(rt, "get_audit_breaker", lambda: _open_breaker())

    run = await rt.start_run(
        db, rt.StartRunRequest(report_id=str(report.id), skill_id=str(ver.skill_id), trigger="api")
    )
    await rt._execute_filter_run(db, run)
    assert run.status == "failed"
    assert run.result_summary["error_code"] == "circuit_open"


async def test_circuit_open_pipeline_unreviewed_keep(db, llm_key, monkeypatch):
    """熔断打开时 pipeline 不失败：有规则的候选按逐项失败等价标记未复核保留。"""
    fund = seed_fund(db)
    report = seed_report(db, fund)
    ver = _default_filter_version(db)
    monkeypatch.setattr(rt, "get_audit_breaker", lambda: _open_breaker())

    async def boom(**kwargs):
        raise AssertionError("不应调用 LLM")

    results = await rt.run_filter_for_pipeline(
        db=db,
        report_id=str(report.id),
        candidates=[_cand()],
        structured=_empty_structured(),
        rule_map={"R1": _rule()},
        skill_version=ver,
        call_llm_for_review=boom,
    )
    assert results[0]["skip"] is False
    assert results[0]["unreviewed"] is True
    run = db.query(AuditSkillRun).filter(AuditSkillRun.trigger == "pipeline").one()
    assert run.status == "failed"
    assert run.result_summary["error_code"] == "circuit_open"


# ---------------------------------------------------------------------------
# LLM 调用路径：模板直达 chat_json / 空模板回退 call_llm_for_review
# ---------------------------------------------------------------------------


async def test_template_path_calls_chat_json_directly(db, llm_key, monkeypatch):
    # 工作记忆注入与本用例无关：屏蔽记忆块，聚焦模板路径的 system prompt 断言
    monkeypatch.setattr(rt, "load_memory_block", lambda scope: "")
    fund = seed_fund(db)
    report = seed_report(db, fund)
    ver = _make_filter_version(
        db, template="标题: {{issue_title}}\n章节: {{section_text}}\n规则: {{rule_description}}"
    )
    ver.system_prompt = "SYS_PROMPT"
    db.commit()

    captured = {}

    class FakeClient:
        async def chat_json(self, messages, **kwargs):
            captured["messages"] = messages
            captured["kwargs"] = kwargs
            return {
                "data": {"confirmed": True, "reasoning": "成立", "confidence": 0.8},
                "usage": {"prompt_tokens": 11, "completion_tokens": 7},
            }

    monkeypatch.setattr(rt, "get_audit_client", lambda: FakeClient())

    async def fallback_boom(**kwargs):
        raise AssertionError("非空模板不应走 fallback")

    results = await rt.run_filter_for_pipeline(
        db=db,
        report_id=str(report.id),
        candidates=[_cand()],
        structured=_empty_structured(),
        rule_map={"R1": _rule()},
        skill_version=ver,
        call_llm_for_review=fallback_boom,
    )
    assert results[0]["ai_suggestion"] == "成立"

    messages = captured["messages"]
    assert messages[0] == {"role": "system", "content": "SYS_PROMPT"}
    assert messages[1]["role"] == "user"
    assert "测试问题" in messages[1]["content"]
    assert "章节内容" in messages[1]["content"]
    assert "规则描述" in messages[1]["content"]
    assert "{{" not in messages[1]["content"]  # 占位符全部渲染

    run = db.query(AuditSkillRun).filter(AuditSkillRun.trigger == "pipeline").one()
    assert run.result_summary["llm_calls"] == 1
    assert run.result_summary["token_usage"] == {"prompt": 11, "completion": 7}


async def test_empty_template_falls_back_to_call_llm_for_review(db, llm_key, monkeypatch):
    ver = _default_filter_version(db)  # 空模板

    class ClientBoom:
        async def chat_json(self, messages, **kwargs):
            raise AssertionError("空模板不应直接调 chat_json")

    monkeypatch.setattr(rt, "get_audit_client", lambda: ClientBoom())
    calls = []

    async def fake_review(**kwargs):
        calls.append(kwargs)
        return {"confirmed": True, "reasoning": "成立", "confidence": 0.9}

    results = await rt.run_filter_for_pipeline(
        candidates=[_cand()],
        structured=_empty_structured(),
        rule_map={"R1": _rule()},
        skill_version=ver,
        call_llm_for_review=fake_review,
    )
    assert len(calls) == 1
    assert set(calls[0]) == {"issue_title", "issue_description", "section_text", "rule_description"}
    assert results[0]["ai_suggestion"] == "成立"


# ---------------------------------------------------------------------------
# /api/health 暴露 ondemand 开关
# ---------------------------------------------------------------------------


def test_health_exposes_ondemand_flag(client):
    resp = client.get("/api/health")
    assert resp.status_code == 200
    data = resp.json()
    assert "channel_l_ondemand_enabled" in data
    assert data["channel_l_ondemand_enabled"] is True  # 缺省/读取失败均默认开


# ---------------------------------------------------------------------------
# try 版本冻结（spec §3.4 锁定：进入 try 即冻结）
# ---------------------------------------------------------------------------


def _make_draft_version(db, *, slug="filter-draft-skill"):
    """造一个 draft 状态的 filter 技能 + v1 draft 版本（未发布）。"""
    skill = AuditSkill(
        id=uuid.uuid4(),
        slug=slug,
        name="草稿技能",
        description="test",
        mode="filter",
        status="draft",
    )
    db.add(skill)
    db.flush()
    ver = AuditSkillVersion(
        id=uuid.uuid4(),
        skill_id=skill.id,
        version=1,
        state="draft",
        title="v1",
        system_prompt="你是复核专家",
        user_prompt_template="",
        config={
            "scope": {"skip_ufa": True, "max_candidates": 200},
            "llm": {"temperature": 0.1, "max_tokens": 2000, "per_item_timeout_sec": 30},
            "filter": {
                "on_confirmed_false": "skip_persist",
                "on_confirmed_null": "keep_unreviewed",
            },
        },
    )
    db.add(ver)
    db.flush()
    db.commit()
    db.refresh(ver)
    return ver


async def test_try_run_freezes_draft_version(db):
    """rule_admin 显式 skill_version_id 试用运行：draft → try（与 queued 台账同事务）。"""
    fund = seed_fund(db)
    report = seed_report(db, fund)
    ver = _make_draft_version(db)

    run = await rt.start_run(
        db,
        rt.StartRunRequest(
            report_id=str(report.id), skill_version_id=str(ver.id), trigger="api"
        ),
    )
    assert run.skill_version_id == ver.id
    db.refresh(ver)
    assert ver.state == "try"


async def test_try_run_idempotent_and_published_untouched(db):
    """重复试用同一版本 → 保持 try；显式运行 published 版本 → 保持 published。"""
    fund = seed_fund(db)
    report = seed_report(db, fund)
    draft_ver = _make_draft_version(db)

    run1 = await rt.start_run(
        db,
        rt.StartRunRequest(
            report_id=str(report.id), skill_version_id=str(draft_ver.id), trigger="api"
        ),
    )
    db.refresh(draft_ver)
    assert draft_ver.state == "try"

    # 第二次试用同一版本（先取消释放 per-report 活跃锁）→ 幂等 no-op
    await rt.cancel_run(db, str(run1.id), user_id="tester")
    run2 = await rt.start_run(
        db,
        rt.StartRunRequest(
            report_id=str(report.id), skill_version_id=str(draft_ver.id), trigger="api"
        ),
    )
    db.refresh(draft_ver)
    assert draft_ver.state == "try"
    assert run2.skill_version_id == draft_ver.id

    # published 版本显式运行：状态不动（published 本就不是可编辑 draft）
    pub_ver = _default_filter_version(db)
    await rt.cancel_run(db, str(run2.id), user_id="tester")
    await rt.start_run(
        db,
        rt.StartRunRequest(
            report_id=str(report.id), skill_version_id=str(pub_ver.id), trigger="api"
        ),
    )
    db.refresh(pub_ver)
    assert pub_ver.state == "published"


# ---------------------------------------------------------------------------
# Task 2: Channel C candidates enter pipeline L even without Rule rows
# ---------------------------------------------------------------------------


async def test_c_candidate_without_rule_still_calls_llm(db, llm_key):
    """ai_audit / TEXT-* 候选在无 Rule 行时仍应走 LLM 复核。"""
    ver = _default_filter_version(db)
    calls = []

    async def fake_review(**kwargs):
        calls.append(kwargs)
        return {"confirmed": True, "reasoning": "成立", "confidence": 0.9}

    results = await rt.run_filter_for_pipeline(
        candidates=[_cand(issue_source="ai_audit", rule_code="TEXT-DIS-sec1")],
        structured=_empty_structured(),
        rule_map={},
        skill_version=ver,
        call_llm_for_review=fake_review,
    )
    assert len(calls) == 1
    assert calls[0]["rule_description"] != ""
    assert results[0] == {"ai_suggestion": "成立", "skip": False}


async def test_non_c_candidate_without_rule_keeps_bypass(db, llm_key):
    """非 C 候选无 Rule 行时维持今日行为：不复核、保留。"""
    ver = _default_filter_version(db)
    calls = []

    async def fake_review(**kwargs):
        calls.append(kwargs)
        return {"confirmed": True, "reasoning": "成立", "confidence": 0.9}

    results = await rt.run_filter_for_pipeline(
        candidates=[_cand(issue_source="data_validator", rule_code="DB-COMPLETE-001")],
        structured=_empty_structured(),
        rule_map={},
        skill_version=ver,
        call_llm_for_review=fake_review,
    )
    assert calls == []
    assert results[0] == {"ai_suggestion": None, "skip": False}
