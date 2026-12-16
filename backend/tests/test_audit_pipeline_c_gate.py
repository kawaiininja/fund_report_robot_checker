"""管线闸门 → L → persist → verdict 集成测试。

- 优先测抽出的 apply_quote_gate 纯函数
- 再补 audit_pipeline.run_audit_pipeline 的集成向断言
"""

import asyncio
import uuid
from datetime import date, datetime, timezone

import pytest

from app.core.security import get_password_hash
from app.models.models import AuditIssue, AuditSession, Fund, Report, Rule, SystemConfig, User
from app.routers import tasks as router_tasks
from app.services import audit_pipeline as ap
from app.services import channel_l_runtime, db_validator, text_auditor
from app.services.db_validator import DBValidationResult
from app.services.pipeline_c_l import (
    apply_quote_gate,
    is_channel_c_candidate,
    should_persist_after_review,
)
from app.services.rule_models import IssueCandidate


@pytest.fixture
def bind_pipeline_db(monkeypatch, db):
    """让 audit_pipeline 内部 SessionLocal 使用测试会话。

    直接返回 db 本身（而非新建 sessionmaker），避免 SQLite StaticPool
    多会话事务隔离导致 pipeline 写入对测试会话不可见。pipeline 的
    db.close() 被置为 no-op，防止提前关闭测试会话。
    """
    from app.core import database as core_db

    monkeypatch.setattr(core_db, "SessionLocal", lambda: db)
    monkeypatch.setattr(db, "close", lambda: None)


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
                    "full_text": "本章正文内容足够长，包含一段合法引用文本。",
                    "paragraphs": [{"text": "本章正文内容足够长，包含一段合法引用文本。"}],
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


def test_apply_quote_gate_keeps_c_with_valid_quote_and_drops_mismatch():
    sections_by_id = {
        "sec1": "本章正文内容足够长，包含一段合法引用文本。",
    }
    valid = IssueCandidate(
        rule_code="TEXT-DIS-sec1",
        severity="warning",
        section_id="sec1",
        title="合法问题",
        description="问题描述\n原文引用: 包含一段合法引用文本",
        issue_source="ai_audit",
    )
    mismatch = IssueCandidate(
        rule_code="TEXT-DIS-sec1",
        severity="warning",
        section_id="sec1",
        title="非法问题",
        description="问题描述\n原文引用: 这段文字不存在于正文当中",
        issue_source="ai_audit",
    )
    numeric = IssueCandidate(
        rule_code="DB-COMPLETE-001",
        severity="warning",
        section_id="sec1",
        title="数值问题",
        description="数值问题描述",
        issue_source="data_validator",
    )

    result = apply_quote_gate([valid, mismatch, numeric], sections_by_id)
    assert result == [valid, numeric]


def test_apply_quote_gate_non_c_never_goes_through_gate():
    """非 C 候选即使 description 里没有 quote 也要原样保留。"""
    sections_by_id = {"sec1": "任何正文"}
    b = IssueCandidate(
        rule_code="DB-COMPLETE-001",
        severity="warning",
        section_id="sec1",
        title="数值问题",
        description="",
        issue_source="data_validator",
    )
    assert apply_quote_gate([b], sections_by_id) == [b]


def test_apply_quote_gate_keeps_c_with_description_quote_when_quote_none():
    """quote 为 None/空白时，回退 description 的「原文引用」仍通过闸门。"""
    sections_by_id = {"sec1": "本章正文内容足够长，包含一段合法引用文本。"}
    none_quote = IssueCandidate(
        rule_code="TEXT-DIS-sec1",
        severity="warning",
        section_id="sec1",
        title="问题A",
        description="描述\n原文引用: 包含一段合法引用文本",
        issue_source="ai_audit",
        quote=None,
    )
    blank_quote = IssueCandidate(
        rule_code="TEXT-DIS-sec1",
        severity="warning",
        section_id="sec1",
        title="问题B",
        description="描述\n原文引用: 包含一段合法引用文本",
        issue_source="ai_audit",
        quote="  ",
    )

    assert apply_quote_gate([none_quote, blank_quote], sections_by_id) == [
        none_quote,
        blank_quote,
    ]


def test_banned_word_with_text_prefix_is_not_c_candidate_and_survives_l_verdict():
    """banned_word 即使 rule_code 以 TEXT- 开头也不是 C 候选；L 否决/未复核后仍保留。"""
    banned = IssueCandidate(
        rule_code="TEXT-保本",
        severity="danger",
        section_id="sec1",
        title="禁用词：保本",
        description="命中禁用词「保本」\n原文引用: 本产品保本保收益",
        issue_source="banned_word",
        element_type="text",
    )

    assert is_channel_c_candidate(banned) is False
    # L 明确否决（review_result=None）仍保留
    assert should_persist_after_review(
        candidate=banned, review_result=None, llm_review_enabled=True,
    ) == (True, "")
    # L 未复核（unreviewed）也保留
    assert should_persist_after_review(
        candidate=banned,
        review_result={"ai_suggestion": "[未复核] x", "skip": False, "unreviewed": True},
        llm_review_enabled=True,
    ) == (True, "")
    # L 运行失败也保留
    assert should_persist_after_review(
        candidate=banned, review_result=None, llm_review_enabled=True, llm_failed=True,
    ) == (True, "")


@pytest.mark.asyncio
async def test_quote_mismatch_c_never_reaches_l(db, monkeypatch, bind_pipeline_db, caplog):
    """quote 不在正文的 C 候选不出现在传给 run_filter_for_pipeline 的 candidates。"""
    report, session = _make_report_with_session(db)
    db.add(SystemConfig(key="audit_channel_u_enabled", value="false"))
    db.add(SystemConfig(key="audit_channel_b_enabled", value="false"))
    db.add(SystemConfig(key="audit_channel_l_enabled", value="true"))
    db.commit()

    monkeypatch.setattr(ap.settings, "LLM_API_KEY", "sk-test")

    async def fake_run_text_audit(*args, **kwargs):
        return [
            {
                "rule_code": "TEXT-DIS-sec1",
                "severity": "warning",
                "section_id": "sec1",
                "title": "问题A",
                "description": "描述\n原文引用: 这段文字不存在于正文当中",
            },
            {
                "rule_code": "TEXT-DIS-sec1",
                "severity": "warning",
                "section_id": "sec1",
                "title": "问题B",
                "description": "描述\n原文引用: 包含一段合法引用文本",
            },
        ]

    captured_candidates = None

    async def fake_run_filter_for_pipeline(*args, **kwargs):
        nonlocal captured_candidates
        captured_candidates = kwargs.get("candidates")
        return [{"ai_suggestion": None, "skip": False} for _ in captured_candidates]

    monkeypatch.setattr(text_auditor, "run_text_audit", fake_run_text_audit)
    monkeypatch.setattr(channel_l_runtime, "run_filter_for_pipeline", fake_run_filter_for_pipeline)

    with caplog.at_level("INFO", logger="app.services.pipeline_c_l"):
        await ap.run_audit_pipeline(
            task_id=str(uuid.uuid4()),
            report_id=str(report.id),
            session_id=str(session.id),
            audit_only=True,
        )

    assert captured_candidates is not None
    assert len(captured_candidates) == 1
    assert captured_candidates[0].title == "问题B"
    assert "quote_gate dropped" in caplog.text


@pytest.mark.asyncio
async def test_unreviewed_c_not_persisted_and_verdict_counts_it(db, monkeypatch, bind_pipeline_db):
    """L 返回 unreviewed 的 C 不入库；robot_verdict 含 '1 条文字问题未获复核'。"""
    report, session = _make_report_with_session(db)
    db.add(SystemConfig(key="audit_channel_u_enabled", value="false"))
    db.add(SystemConfig(key="audit_channel_b_enabled", value="false"))
    db.add(SystemConfig(key="audit_channel_l_enabled", value="true"))
    db.commit()

    monkeypatch.setattr(ap.settings, "LLM_API_KEY", "sk-test")

    async def fake_run_text_audit(*args, **kwargs):
        return [
            {
                "rule_code": "TEXT-DIS-sec1",
                "severity": "warning",
                "section_id": "sec1",
                "title": "问题A",
                "description": "描述\n原文引用: 包含一段合法引用文本",
            },
        ]

    async def fake_run_filter_for_pipeline(*args, **kwargs):
        return [{"ai_suggestion": "[未复核] x", "skip": False, "unreviewed": True}]

    monkeypatch.setattr(text_auditor, "run_text_audit", fake_run_text_audit)
    monkeypatch.setattr(channel_l_runtime, "run_filter_for_pipeline", fake_run_filter_for_pipeline)

    await ap.run_audit_pipeline(
        task_id=str(uuid.uuid4()),
        report_id=str(report.id),
        session_id=str(session.id),
        audit_only=True,
    )

    issues = db.query(AuditIssue).filter(AuditIssue.report_id == report.id).all()
    assert len(issues) == 0

    db.refresh(session)
    assert "1 条文字问题未获复核" in (session.robot_verdict or "")


@pytest.mark.asyncio
async def test_l_off_valid_quote_c_persists(db, monkeypatch, bind_pipeline_db):
    """L 关闭时，有合法 quote 的 C 候选直接入库。"""
    report, session = _make_report_with_session(db)
    db.add(SystemConfig(key="audit_channel_u_enabled", value="false"))
    db.add(SystemConfig(key="audit_channel_b_enabled", value="false"))
    db.add(SystemConfig(key="audit_channel_l_enabled", value="false"))
    db.commit()

    monkeypatch.setattr(ap.settings, "LLM_API_KEY", "sk-test")

    async def fake_run_text_audit(*args, **kwargs):
        return [
            {
                "rule_code": "TEXT-DIS-sec1",
                "severity": "warning",
                "section_id": "sec1",
                "title": "问题A",
                "description": "描述\n原文引用: 包含一段合法引用文本",
            },
        ]

    monkeypatch.setattr(text_auditor, "run_text_audit", fake_run_text_audit)

    await ap.run_audit_pipeline(
        task_id=str(uuid.uuid4()),
        report_id=str(report.id),
        session_id=str(session.id),
        audit_only=True,
    )

    issues = db.query(AuditIssue).filter(AuditIssue.report_id == report.id).all()
    db.refresh(session)
    assert len(issues) == 1
    assert issues[0].title == "问题A"


@pytest.mark.asyncio
async def test_no_half_package_regression(db, monkeypatch, bind_pipeline_db):
    """规格 §8 用例 4：中途不得见半包。"""
    report, session = _make_report_with_session(db)
    db.add(SystemConfig(key="audit_channel_u_enabled", value="false"))
    db.add(SystemConfig(key="audit_channel_b_enabled", value="false"))
    db.add(SystemConfig(key="audit_channel_l_enabled", value="false"))
    db.commit()

    monkeypatch.setattr(ap.settings, "LLM_API_KEY", "sk-test")

    gate = asyncio.Event()

    async def blocking_run_text_audit(*args, **kwargs):
        await gate.wait()
        return [
            {
                "rule_code": "TEXT-DIS-sec1",
                "severity": "warning",
                "section_id": "sec1",
                "title": "问题A",
                "description": "描述\n原文引用: 包含一段合法引用文本",
            },
        ]

    monkeypatch.setattr(text_auditor, "run_text_audit", blocking_run_text_audit)

    task = asyncio.create_task(
        ap.run_audit_pipeline(
            task_id=str(uuid.uuid4()),
            report_id=str(report.id),
            session_id=str(session.id),
            audit_only=True,
        )
    )

    # 给事件循环一点调度时间，确保已经启动子任务
    await asyncio.sleep(0.05)

    issues = db.query(AuditIssue).filter(AuditIssue.report_id == report.id).all()
    db.refresh(report)
    assert len(issues) == 0
    assert report.status != "待复核"

    gate.set()
    await task

    issues = db.query(AuditIssue).filter(AuditIssue.report_id == report.id).all()
    db.refresh(report)
    assert len(issues) == 1
    assert report.status == "待复核"


@pytest.mark.asyncio
async def test_llm_filter_failure_drops_c_but_keeps_numeric(db, monkeypatch, bind_pipeline_db):
    """L filter 抛错时 C 候选不入库，数值/B 候选仍入库，verdict 提示 LLM 复核未完成。"""
    report, session = _make_report_with_session(
        db,
        sections=[
            {
                "id": "sec1",
                "title": "测试章节",
                "full_text": "本章正文内容足够长，包含一段合法引用文本。",
                "paragraphs": [{"text": "本章正文内容足够长，包含一段合法引用文本。"}],
            }
        ],
    )
    # 让 Channel B 能跑到：parsed_structure 里有 extracted_data
    report.parsed_structure = {
        **report.parsed_structure,
        "extracted_data": {"fund_name": "测"},
    }
    db.add(report)
    db.commit()

    db.add(SystemConfig(key="audit_channel_u_enabled", value="false"))
    db.add(SystemConfig(key="audit_channel_b_enabled", value="true"))
    db.add(SystemConfig(key="audit_channel_l_enabled", value="true"))
    db.commit()

    monkeypatch.setattr(ap.settings, "LLM_API_KEY", "sk-test")

    async def fake_run_text_audit(*args, **kwargs):
        return [
            {
                "rule_code": "TEXT-DIS-sec1",
                "severity": "warning",
                "section_id": "sec1",
                "title": "文字问题",
                "description": "描述\n原文引用: 包含一段合法引用文本",
            },
        ]

    def fake_run_db_validation(report_id, extracted_data):
        result = DBValidationResult()
        result.checked_fields = 1
        result.add_issue(
            IssueCandidate(
                rule_code="DB-COMPLETE-001",
                severity="warning",
                section_id="sec1",
                title="数值问题",
                description="数值问题描述",
                issue_source="data_validator",
                element_type="data",
            )
        )
        return result

    async def failing_run_filter_for_pipeline(*args, **kwargs):
        raise RuntimeError("LLM filter failed")

    progress_calls = []
    task_states = []
    tasks_mem = {}
    monkeypatch.setattr(router_tasks, "_load", lambda tid: tasks_mem.get(str(tid)))
    monkeypatch.setattr(router_tasks, "_save", lambda tid, payload: tasks_mem.__setitem__(str(tid), dict(payload)))
    redis_stub = type("RedisStub", (), {"eval": lambda self, *args: router_tasks._BACKFILL_KEY_MISSING})()
    monkeypatch.setattr(router_tasks, "get_redis", lambda: redis_stub)
    original_update_task_progress = router_tasks.update_task_progress

    def capture_update_task_progress(task_id, stage, progress, *args, **kwargs):
        progress_calls.append({"stage": stage, "progress": progress, "args": args, "kwargs": kwargs})
        result = original_update_task_progress(task_id, stage, progress, *args, **kwargs)
        task_states.append(router_tasks._load(task_id)["status"])
        return result

    monkeypatch.setattr(text_auditor, "run_text_audit", fake_run_text_audit)
    monkeypatch.setattr(router_tasks, "update_task_progress", capture_update_task_progress)
    monkeypatch.setattr(db_validator, "run_db_validation", fake_run_db_validation)
    monkeypatch.setattr(channel_l_runtime, "run_filter_for_pipeline", failing_run_filter_for_pipeline)

    task_id = str(uuid.uuid4())
    await ap.run_audit_pipeline(
        task_id=task_id,
        report_id=str(report.id),
        session_id=str(session.id),
        audit_only=True,
    )

    issues = db.query(AuditIssue).filter(AuditIssue.report_id == report.id).order_by(AuditIssue.title).all()
    assert len(issues) == 1
    assert issues[0].title == "数值问题"

    db.refresh(session)
    assert "LLM 复核未完成" in (session.robot_verdict or "")

    assert "failed" not in task_states
    assert tasks_mem[task_id]["status"] == "completed"
    llm_review_calls = [c for c in progress_calls if c.get("stage") == "llm_review"]
    assert any(
        c.get("kwargs", {}).get("extra", {}).get("subtask_llm", {}).get("status") == "failed"
        for c in llm_review_calls
    )


@pytest.mark.asyncio
async def test_non_c_confirmed_false_not_persisted(db, monkeypatch, bind_pipeline_db):
    """回归：非 C 候选在 L 成功返回 confirmed=false 时不应入库。"""
    report, session = _make_report_with_session(
        db,
        sections=[
            {
                "id": "sec1",
                "title": "测试章节",
                "full_text": "本章正文内容足够长，包含一段合法引用文本。",
                "paragraphs": [{"text": "本章正文内容足够长，包含一段合法引用文本。"}],
            }
        ],
    )
    # 让 Channel B 产出一个非 C 候选
    report.parsed_structure = {
        **report.parsed_structure,
        "extracted_data": {"fund_name": "测"},
    }
    db.add(report)
    db.commit()

    db.add(SystemConfig(key="audit_channel_u_enabled", value="false"))
    db.add(SystemConfig(key="audit_channel_b_enabled", value="true"))
    db.add(SystemConfig(key="audit_channel_l_enabled", value="true"))

    # 为候选创建匹配的 Rule 行，确保 persist 路径能解析 rule_id
    rule = Rule(
        id=uuid.uuid4(),
        code="DB-COMPLETE-001",
        name="数值规则",
        category="data",
        expression="",
        severity="warning",
        enabled=True,
    )
    db.add(rule)
    db.commit()

    monkeypatch.setattr(ap.settings, "LLM_API_KEY", "sk-test")

    def fake_run_db_validation(report_id, extracted_data):
        result = DBValidationResult()
        result.checked_fields = 1
        result.add_issue(
            IssueCandidate(
                rule_code="DB-COMPLETE-001",
                severity="warning",
                section_id="sec1",
                title="数值问题",
                description="数值问题描述",
                issue_source="data_validator",
                element_type="data",
            )
        )
        return result

    async def fake_run_filter_for_pipeline(*args, **kwargs):
        return [None]

    monkeypatch.setattr(db_validator, "run_db_validation", fake_run_db_validation)
    monkeypatch.setattr(channel_l_runtime, "run_filter_for_pipeline", fake_run_filter_for_pipeline)

    await ap.run_audit_pipeline(
        task_id=str(uuid.uuid4()),
        report_id=str(report.id),
        session_id=str(session.id),
        audit_only=True,
    )

    issues = db.query(AuditIssue).filter(AuditIssue.report_id == report.id).all()
    assert len(issues) == 0


@pytest.mark.asyncio
async def test_non_c_llm_failed_keeps_persist(db, monkeypatch, bind_pipeline_db):
    """回归：非 C 候选在 L filter 抛错时保持原行为，仍应入库。"""
    report, session = _make_report_with_session(
        db,
        sections=[
            {
                "id": "sec1",
                "title": "测试章节",
                "full_text": "本章正文内容足够长，包含一段合法引用文本。",
                "paragraphs": [{"text": "本章正文内容足够长，包含一段合法引用文本。"}],
            }
        ],
    )
    report.parsed_structure = {
        **report.parsed_structure,
        "extracted_data": {"fund_name": "测"},
    }
    db.add(report)
    db.commit()

    db.add(SystemConfig(key="audit_channel_u_enabled", value="false"))
    db.add(SystemConfig(key="audit_channel_b_enabled", value="true"))
    db.add(SystemConfig(key="audit_channel_l_enabled", value="true"))

    rule = Rule(
        id=uuid.uuid4(),
        code="DB-COMPLETE-001",
        name="数值规则",
        category="data",
        expression="",
        severity="warning",
        enabled=True,
    )
    db.add(rule)
    db.commit()

    monkeypatch.setattr(ap.settings, "LLM_API_KEY", "sk-test")

    def fake_run_db_validation(report_id, extracted_data):
        result = DBValidationResult()
        result.checked_fields = 1
        result.add_issue(
            IssueCandidate(
                rule_code="DB-COMPLETE-001",
                severity="warning",
                section_id="sec1",
                title="数值问题",
                description="数值问题描述",
                issue_source="data_validator",
                element_type="data",
            )
        )
        return result

    async def failing_run_filter_for_pipeline(*args, **kwargs):
        raise RuntimeError("LLM filter failed")

    monkeypatch.setattr(db_validator, "run_db_validation", fake_run_db_validation)
    monkeypatch.setattr(channel_l_runtime, "run_filter_for_pipeline", failing_run_filter_for_pipeline)

    await ap.run_audit_pipeline(
        task_id=str(uuid.uuid4()),
        report_id=str(report.id),
        session_id=str(session.id),
        audit_only=True,
    )

    issues = db.query(AuditIssue).filter(AuditIssue.report_id == report.id).all()
    assert len(issues) == 1
    assert issues[0].title == "数值问题"


@pytest.mark.asyncio
async def test_text_audit_failure_sets_text_failed_and_verdict(db, monkeypatch, bind_pipeline_db):
    """run_text_audit 抛错时 subtask_text extra 报 failed，verdict 提示文字审核未完成。"""
    report, session = _make_report_with_session(db)
    db.add(SystemConfig(key="audit_channel_u_enabled", value="false"))
    db.add(SystemConfig(key="audit_channel_b_enabled", value="false"))
    db.add(SystemConfig(key="audit_channel_l_enabled", value="false"))
    db.commit()

    monkeypatch.setattr(ap.settings, "LLM_API_KEY", "sk-test")

    async def failing_run_text_audit(*args, **kwargs):
        raise RuntimeError("text audit failed")

    progress_calls = []
    original_update_task_progress = router_tasks.update_task_progress

    def capture_update_task_progress(task_id, stage, progress, *args, **kwargs):
        progress_calls.append({"stage": stage, "progress": progress, "args": args, "kwargs": kwargs})
        return original_update_task_progress(task_id, stage, progress, *args, **kwargs)

    monkeypatch.setattr(text_auditor, "run_text_audit", failing_run_text_audit)
    monkeypatch.setattr(router_tasks, "update_task_progress", capture_update_task_progress)

    await ap.run_audit_pipeline(
        task_id=str(uuid.uuid4()),
        report_id=str(report.id),
        session_id=str(session.id),
        audit_only=True,
    )

    db.refresh(session)
    assert "文字审核未完成" in (session.robot_verdict or "")

    text_calls = [c for c in progress_calls if c.get("stage") == "parallel_audit"]
    assert any(
        c.get("kwargs", {}).get("extra", {}).get("subtask_text", {}).get("status") == "failed"
        for c in text_calls
    )
