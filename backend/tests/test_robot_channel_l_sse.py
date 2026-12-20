"""机器人 · 通道 L 工具编排 SSE 契约测试（Task 10）

锁定语义：
- start 流程事件序：tool_call → channel_l_started → (progress) → channel_l_done
  → chunk → done，各事件 JSON 形状符合 spec §4.2
- 解释型问题（「通道 L 是什么」）绝不启动运行
- 未确认不启动：先发 chunk 预览（技能/范围/预计候选数），start_run 不被调用；
  下一条消息明确肯定才启动；否定不启动
- 未绑定报告 → 引导绑定 chunk，不启动
- 轮询到终态即停；进度未变化不发空 channel_l_progress
- 有待确认提案时的无关消息不被通道 L 路径劫持（回退正常路由）
"""

import json
import time
import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient

from app.core.database import get_db
from app.core.security import get_current_user
from app.main import app
from app.models.models import AuditSkill, AuditSkillRun, AuditSkillVersion, RobotChatMessage
from app.services import robot_channel_l_tools as rct
from app.services import robot_service
from tests.conftest import (
    _TestingSessionLocal,
    seed_fund,
    seed_issue,
    seed_report,
    seed_user,
)


# ---------------------------------------------------------------------------
# 构造辅助
# ---------------------------------------------------------------------------


def _post_chat(client, message: str, **extra) -> list[dict]:
    """读取 SSE 流，返回事件列表"""
    payload = {"message": message, **extra}
    events = []
    with client.stream("POST", "/api/robot/chat", json=payload) as resp:
        assert resp.status_code == 200
        event = None
        for line in resp.iter_lines():
            if line.startswith("event: "):
                event = line[len("event: "):]
            elif line.startswith("data: ") and event:
                events.append({"event": event, "data": json.loads(line[len("data: "):])})
                event = None
    return events


@pytest.fixture()
def chat_client(db):
    user = seed_user(db, username="cl_user", role="auditor", allowed_fund_codes=["000072"])
    mock = SimpleNamespace(
        id=user.id, username=user.username, display_name=user.display_name,
        role=user.role, is_active=True, allowed_fund_codes=user.allowed_fund_codes,
    )

    def _db():
        yield db

    app.dependency_overrides[get_db] = _db
    app.dependency_overrides[get_current_user] = lambda: mock
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


@pytest.fixture(autouse=True)
def _fast_tools(monkeypatch):
    """隔离 pending 状态；加速轮询；工具层会话走测试库。"""
    rct._PENDING.clear()
    rct._TERMINAL_RUN.clear()
    monkeypatch.setattr(rct, "_POLL_INTERVAL_SEC", 0.01)
    monkeypatch.setattr(rct, "SessionLocal", _TestingSessionLocal)
    yield
    rct._PENDING.clear()
    rct._TERMINAL_RUN.clear()


def _make_skill(db, slug="filter-non-ufa-issues", mode="filter", name="非 UFA 问题复核"):
    skill = AuditSkill(
        id=uuid.uuid4(), slug=slug, name=name, description="d",
        mode=mode, status="published",
    )
    db.add(skill)
    db.flush()
    ver = AuditSkillVersion(
        id=uuid.uuid4(), skill_id=skill.id, version=1, state="published",
        title="v1", system_prompt="sys", user_prompt_template="{{issue_title}}", config={},
    )
    db.add(ver)
    db.flush()
    skill.published_version_id = ver.id
    db.commit()
    db.refresh(skill)
    db.refresh(ver)
    return skill, ver


def _seed_report(db, code="000072"):
    fund = seed_fund(db, code=code, name=f"基金{code}")
    return seed_report(db, fund)


def _events_of(events, name):
    return [e for e in events if e["event"] == name]


def _chunk_text(events):
    return "".join(e["data"]["content"] for e in _events_of(events, "chunk"))


def _session_id(events):
    return _events_of(events, "session")[0]["data"]["session_id"]


def _run_ns(run_id, status, progress, summary, created_at=None):
    if created_at is None:
        created_at = datetime.now(timezone.utc)
    return SimpleNamespace(
        id=run_id, status=status, progress=progress, result_summary=summary,
        skill_id=uuid.uuid4(), skill_version_id=uuid.uuid4(), report_id=uuid.uuid4(),
        created_by=None, error_message=None, created_at=created_at,
    )


# ---------------------------------------------------------------------------
# 通道 L 意图矩阵（P1-T2）
# ---------------------------------------------------------------------------


class TestChannelLIntentMatrix:
    @pytest.mark.parametrize(
        "message,expect_l",
        [
            ("复核", False),
            ("请复核", False),
            ("通道L复核一下", True),
            ("用通道 L 审一遍", True),
            ("这份报告复核一下", True),
            ("通道Ｌ复核", True),  # 弱词+共现「通道」，非 NFKC 强命中
            ("通道Ｌ", False),  # 裸全角，无「复核」
            ("channelL审一遍", True),
            ("Channel L 复核", True),
            ("帮我看看这条勾稽", False),
            ("复核跑得怎么样了", True),
        ],
    )
    def test_is_channel_l_intent_table(self, message, expect_l):
        assert robot_service.is_channel_l_intent(message) is expect_l

    def test_denial_not_channel_l_intent(self):
        assert robot_service.is_channel_l_intent("不用复核了") is False

    def test_bare_review_chat_not_hijacked_to_channel_l(self, chat_client, db):
        """裸「复核」不进通道 L 路径。"""
        _make_skill(db)
        with (
            patch("app.core.config.settings.LLM_API_KEY", ""),
            patch("app.core.config.settings.LLM_CHAT_API_KEY", ""),
            patch("app.routers.robot.SessionLocal", _TestingSessionLocal),
        ):
            events = _post_chat(chat_client, "复核")
        labels = [e["data"].get("label", "") for e in events if e["event"] == "thinking"]
        assert "识别为通道 L 请求" not in labels


# ---------------------------------------------------------------------------
# 解释型问题：绝不启动运行
# ---------------------------------------------------------------------------


def test_explain_intent_never_starts_run(chat_client, db):
    report = _seed_report(db)
    _make_skill(db)

    with patch("app.services.channel_l_runtime.start_run", new=AsyncMock()) as mock_start:
        events = _post_chat(chat_client, "通道 L 是什么？", report_id=str(report.id))

    assert mock_start.await_count == 0
    assert _events_of(events, "channel_l_started") == []
    assert _events_of(events, "tool_call") == []
    body = _chunk_text(events)
    assert "通道 L" in body
    assert _events_of(events, "done"), events


def test_list_skills_emits_tool_call(chat_client, db):
    _make_skill(db)

    events = _post_chat(chat_client, "通道 L 有哪些技能？")

    tool_calls = _events_of(events, "tool_call")
    assert len(tool_calls) == 1
    assert tool_calls[0]["data"]["tool"] == "list_audit_skills"
    assert "tool_call_id" in tool_calls[0]["data"]
    assert "非 UFA 问题复核" in _chunk_text(events)
    # tool_call 先于 chunk 回答
    types = [e["event"] for e in events]
    assert types.index("tool_call") < types.index("chunk")


@pytest.fixture()
def viewer_client(db):
    """rank 0（未入 ROLE_HIERARCHY）用户：低于 auditor 门槛。"""
    user = seed_user(db, username="cl_viewer", role="viewer", allowed_fund_codes=["000072"])
    mock = SimpleNamespace(
        id=user.id, username=user.username, display_name=user.display_name,
        role=user.role, is_active=True, allowed_fund_codes=user.allowed_fund_codes,
    )

    def _db():
        yield db

    app.dependency_overrides[get_db] = _db
    app.dependency_overrides[get_current_user] = lambda: mock
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


def test_list_skills_requires_auditor_role(viewer_client, db):
    """list_audit_skills 与 start 同一口径：auditor（rank ≥ 1）以下拒绝。"""
    _make_skill(db)

    events = _post_chat(viewer_client, "通道 L 有哪些技能？")

    assert _events_of(events, "tool_call") == []
    body = _chunk_text(events)
    assert "权限" in body
    assert "非 UFA 问题复核" not in body


# ---------------------------------------------------------------------------
# 确认协议：未确认不启动，确认才启动，否定不启动
# ---------------------------------------------------------------------------


def test_start_without_affirmative_emits_preview_only(chat_client, db):
    report = _seed_report(db)
    skill, _ = _make_skill(db)
    seed_issue(db, report=report, severity="danger", title="问题1")
    seed_issue(db, report=report, severity="warning", title="问题2")

    with patch("app.services.channel_l_runtime.start_run", new=AsyncMock()) as mock_start:
        events = _post_chat(
            chat_client, "用通道 L 复核这份报告", report_id=str(report.id)
        )

    assert mock_start.await_count == 0
    assert _events_of(events, "channel_l_started") == []
    body = _chunk_text(events)
    assert "确认" in body
    assert "非 UFA 问题复核" in body
    assert "2 条" in body
    assert _events_of(events, "done"), events
    # 提案已挂起，等待下一条消息确认
    assert rct.has_pending_confirmation(_session_id(events))


def test_denial_does_not_start(chat_client, db):
    report = _seed_report(db)
    _make_skill(db)

    first = _post_chat(chat_client, "用通道 L 复核这份报告", report_id=str(report.id))
    sid = _session_id(first)

    with patch("app.services.channel_l_runtime.start_run", new=AsyncMock()) as mock_start:
        events = _post_chat(chat_client, "不用了", session_id=sid, report_id=str(report.id))

    assert mock_start.await_count == 0
    assert _events_of(events, "channel_l_started") == []
    assert "已取消" in _chunk_text(events)
    assert not rct.has_pending_confirmation(sid)


def test_no_bound_report_guides_binding(chat_client, db):
    _make_skill(db)

    with patch("app.services.channel_l_runtime.start_run", new=AsyncMock()) as mock_start:
        events = _post_chat(chat_client, "用通道 L 复核一下")

    assert mock_start.await_count == 0
    assert _events_of(events, "channel_l_started") == []
    assert "审核工作台" in _chunk_text(events)


def test_unrelated_message_not_hijacked_with_pending(chat_client, db):
    """有待确认提案时，无关消息回退正常路由（不被通道 L 路径劫持）。"""
    report = _seed_report(db)
    _make_skill(db)

    first = _post_chat(chat_client, "用通道 L 复核这份报告", report_id=str(report.id))
    sid = _session_id(first)

    with (
        patch("app.core.config.settings.LLM_API_KEY", ""),
        patch("app.core.config.settings.LLM_CHAT_API_KEY", ""),
        patch("app.services.channel_l_runtime.start_run", new=AsyncMock()) as mock_start,
        patch("app.routers.robot.SessionLocal", _TestingSessionLocal),
    ):
        events = _post_chat(chat_client, "今天天气怎么样", session_id=sid)

    assert mock_start.await_count == 0
    assert _events_of(events, "channel_l_started") == []
    # 正常 Mock 回复路径（未配置 LLM key）
    assert "LLM_API_KEY" in _chunk_text(events)


# ---------------------------------------------------------------------------
# start 流程：事件序 + 形状 + 轮询终止
# ---------------------------------------------------------------------------


def test_confirmed_start_full_event_sequence(chat_client, db):
    """确认后：tool_call → channel_l_started → progress(仅变更) → channel_l_done → chunk → done"""
    report = _seed_report(db)
    skill, ver = _make_skill(db)
    seed_issue(db, report=report, severity="danger", title="问题1")

    first = _post_chat(chat_client, "用通道 L 复核这份报告", report_id=str(report.id))
    sid = _session_id(first)

    summary = {"total": 2, "reviewed_scope": 2, "confirmed": 1, "rejected": 1, "unreviewed": 0}
    # 轮询序列：0/2 → 1/2 → 1/2（重复，不推）→ succeeded（终态即停）
    seq = [
        ("running", {"done": 0, "total": 2, "message": "running"}, {}),
        ("running", {"done": 1, "total": 2, "message": "running"}, {}),
        ("running", {"done": 1, "total": 2, "message": "running"}, {}),
        ("succeeded", {"done": 2, "total": 2, "message": "done"}, summary),
    ]

    async def _fake_get_run(_db, run_id):
        status, progress, result_summary = seq.pop(0)
        return _run_ns(uuid.UUID(run_id), status, progress, result_summary)

    with patch("app.services.channel_l_runtime.get_run", new=AsyncMock(side_effect=_fake_get_run)):
        events = _post_chat(chat_client, "确认", session_id=sid, report_id=str(report.id))

    types = [e["event"] for e in events]
    # 事件序断言
    assert types[0] == "session"
    i_tool = types.index("tool_call")
    i_started = types.index("channel_l_started")
    i_done = types.index("channel_l_done")
    i_chunk = types.index("chunk")
    i_final_done = len(types) - 1 - types[::-1].index("done")
    assert i_tool < i_started < i_done < i_chunk < i_final_done

    # tool_call 形状
    tool = _events_of(events, "tool_call")[0]["data"]
    assert tool["tool"] == "start_channel_l_run"
    assert tool["arguments"]["report_id"] == str(report.id)
    assert tool["tool_call_id"]

    # channel_l_started 形状（真实 start_run 落库，trigger=robot）
    started = _events_of(events, "channel_l_started")[0]["data"]
    assert started["skill_id"] == str(skill.id)
    assert started["skill_version_id"] == str(ver.id)
    assert started["mode"] == "filter"
    assert started["report_id"] == str(report.id)
    run_id = started["run_id"]

    # 进度仅在变化时推送（0/2、1/2 两次；重复的 1/2 不推）
    progress_events = _events_of(events, "channel_l_progress")
    assert [(p["data"]["done"], p["data"]["total"]) for p in progress_events] == [(0, 2), (1, 2)]
    assert all(p["data"]["run_id"] == run_id for p in progress_events)

    # channel_l_done 形状与终态
    done_evt = _events_of(events, "channel_l_done")[0]["data"]
    assert done_evt["run_id"] == run_id
    assert done_evt["status"] == "succeeded"
    assert done_evt["result_summary"]["confirmed"] == 1

    # 自然语言总结在 channel_l_done 之后、done 之前
    body = _chunk_text(events)
    assert "确认 1 条" in body and "否决 1 条" in body

    # 台账：真实 start_run 落库（trigger=robot，session_id 关联）
    run = db.get(AuditSkillRun, uuid.UUID(run_id))
    assert run is not None
    assert run.trigger == "robot"
    assert run.session_id == sid


def test_pending_cleared_after_start(chat_client, db):
    report = _seed_report(db)
    _make_skill(db)

    first = _post_chat(chat_client, "用通道 L 复核这份报告", report_id=str(report.id))
    sid = _session_id(first)

    terminal = _run_ns(uuid.uuid4(), "succeeded", {"done": 1, "total": 1, "message": "done"}, {"confirmed": 1})
    with patch("app.services.channel_l_runtime.get_run", new=AsyncMock(return_value=terminal)):
        _post_chat(chat_client, "好的", session_id=sid, report_id=str(report.id))

    assert not rct.has_pending_confirmation(sid)


# ---------------------------------------------------------------------------
# 跨进程提案（多 worker）：提案标记随 assistant 消息落库，缓存清空后仍生效
# ---------------------------------------------------------------------------


def test_confirmed_start_works_across_processes(chat_client, db):
    """模拟请求落到另一个 worker（进程内缓存为空）：从持久化标记派生提案并启动。"""
    report = _seed_report(db)
    skill, _ = _make_skill(db)
    seed_issue(db, report=report, severity="danger", title="问题1")

    first = _post_chat(chat_client, "用通道 L 复核这份报告", report_id=str(report.id))
    sid = _session_id(first)
    # 提案标记绝不进入 SSE chunk 流（只存在于落库内容尾部）
    assert "channel-l-proposal" not in _chunk_text(first)
    # 提案标记已随 assistant 预览消息落库
    persisted = (
        db.query(RobotChatMessage)
        .filter(RobotChatMessage.session_id == sid, RobotChatMessage.role == "assistant")
        .order_by(RobotChatMessage.created_at.desc())
        .first()
    )
    assert persisted is not None and "channel-l-proposal" in persisted.content

    # 第二个 worker：模块级缓存为空，仅靠 DB 标记
    rct._PENDING.clear()

    terminal = _run_ns(uuid.uuid4(), "succeeded", {"done": 1, "total": 1, "message": "done"}, {"confirmed": 1})
    with patch("app.services.channel_l_runtime.get_run", new=AsyncMock(return_value=terminal)):
        events = _post_chat(chat_client, "确认", session_id=sid, report_id=str(report.id))

    started = _events_of(events, "channel_l_started")
    assert len(started) == 1
    assert started[0]["data"]["skill_id"] == str(skill.id)
    assert started[0]["data"]["report_id"] == str(report.id)
    run = db.get(AuditSkillRun, uuid.UUID(started[0]["data"]["run_id"]))
    assert run is not None
    assert run.trigger == "robot"
    assert run.session_id == sid


def test_expired_marker_does_not_start(chat_client, db, monkeypatch):
    """标记超出 TTL（300s）：即使明确肯定也不启动。"""
    report = _seed_report(db)
    _make_skill(db)

    first = _post_chat(chat_client, "用通道 L 复核这份报告", report_id=str(report.id))
    sid = _session_id(first)

    rct._PENDING.clear()
    monkeypatch.setattr(rct, "_PENDING_TTL_SEC", -1.0)  # 强制标记已过期

    # 提案过期后「确认」不再是确认回复 → 回退正常聊天路径（隔离真实 LLM/DB）
    with (
        patch("app.core.config.settings.LLM_API_KEY", ""),
        patch("app.core.config.settings.LLM_CHAT_API_KEY", ""),
        patch("app.services.channel_l_runtime.start_run", new=AsyncMock()) as mock_start,
        patch("app.routers.robot.SessionLocal", _TestingSessionLocal),
    ):
        events = _post_chat(chat_client, "确认", session_id=sid, report_id=str(report.id))

    assert mock_start.await_count == 0
    assert _events_of(events, "channel_l_started") == []
    assert not rct.has_pending_confirmation(sid)


def test_denial_does_not_start_across_processes(chat_client, db):
    """第二个 worker 上的否定回复：经持久化标记识别为确认回复，不启动且作废提案。"""
    report = _seed_report(db)
    _make_skill(db)

    first = _post_chat(chat_client, "用通道 L 复核这份报告", report_id=str(report.id))
    sid = _session_id(first)
    rct._PENDING.clear()

    with patch("app.services.channel_l_runtime.start_run", new=AsyncMock()) as mock_start:
        events = _post_chat(chat_client, "不用了", session_id=sid, report_id=str(report.id))

    assert mock_start.await_count == 0
    assert _events_of(events, "channel_l_started") == []
    assert "已取消" in _chunk_text(events)
    # 否定回复落库后无标记 → 提案跨进程作废
    assert not rct.has_pending_confirmation(sid)


# ---------------------------------------------------------------------------
# 提案标记卫生：绝不外泄（历史 API / LLM 上下文）；否定表述不出预览；
# 瞬态故障不崩流；进程内缓存有界
# ---------------------------------------------------------------------------


def test_history_endpoint_strips_proposal_marker(chat_client, db):
    """落库内容带标记，但 /robot/history 输出必须剥除（机器状态不外泄）。"""
    report = _seed_report(db)
    _make_skill(db)

    first = _post_chat(chat_client, "用通道 L 复核这份报告", report_id=str(report.id))
    sid = _session_id(first)
    # sanity：落库行确实带标记
    persisted = (
        db.query(RobotChatMessage)
        .filter(RobotChatMessage.session_id == sid, RobotChatMessage.role == "assistant")
        .order_by(RobotChatMessage.created_at.desc())
        .first()
    )
    assert persisted is not None and "channel-l-proposal" in persisted.content

    resp = chat_client.get(f"/api/robot/history/{sid}")
    assert resp.status_code == 200
    contents = [m["content"] for m in resp.json()["messages"]]
    assert contents, "历史消息不应为空"
    assert all("channel-l-proposal" not in c for c in contents)
    # 剥除而非清空：预览正文仍在
    assert any("请回复" in c for c in contents)


def test_llm_history_strips_proposal_marker(chat_client, db):
    """构建 LLM history_dicts 时剥除标记（省 token；模型无从复述伪造标记）。"""
    report = _seed_report(db)
    _make_skill(db)

    first = _post_chat(chat_client, "用通道 L 复核这份报告", report_id=str(report.id))
    sid = _session_id(first)

    captured: dict = {}

    def _fake_general_chat(message, history=None):
        captured["history"] = history

        async def _gen():
            yield "好的"

        return _gen()

    # 无关消息回退正常聊天路径 → _call_llm_stream 读取会话历史
    with (
        patch("app.core.config.settings.LLM_API_KEY", "test-key"),
        patch("app.routers.robot.SessionLocal", _TestingSessionLocal),
        patch(
            "app.routers.robot.understand_query",
            new=AsyncMock(return_value={
                "project_related": False, "query_type": "general",
                "intent": "闲聊", "keywords": [],
            }),
        ),
        patch("app.routers.robot.stream_general_chat", side_effect=_fake_general_chat),
    ):
        _post_chat(chat_client, "今天天气怎么样", session_id=sid)

    history = captured.get("history") or []
    assert history, "LLM 应收到会话历史"
    assert all("channel-l-proposal" not in m["content"] for m in history)
    assert any("请回复" in m["content"] for m in history)


def test_negated_start_intent_shows_no_preview(chat_client, db):
    """「不用复核了」：不进通道 L 路由；无确认预览、无挂起提案。"""
    report = _seed_report(db)
    _make_skill(db)

    assert robot_service.is_channel_l_intent("不用复核了") is False

    with (
        patch("app.services.channel_l_runtime.start_run", new=AsyncMock()) as mock_start,
        patch("app.routers.robot.SessionLocal", _TestingSessionLocal),
        patch("app.core.config.settings.LLM_API_KEY", ""),
        patch("app.core.config.settings.LLM_CHAT_API_KEY", ""),
    ):
        events = _post_chat(chat_client, "不用复核了", report_id=str(report.id))

    assert mock_start.await_count == 0
    assert _events_of(events, "channel_l_started") == []
    assert _events_of(events, "tool_call") == []
    body = _chunk_text(events)
    assert "请回复" not in body
    assert not rct.has_pending_confirmation(_session_id(events))


def test_start_run_transient_error_yields_error_chunk(chat_client, db):
    """start_run 抛非领域异常（如 DB 抖动）：错误落 chunk、done 正常收尾。"""
    report = _seed_report(db)
    _make_skill(db)

    first = _post_chat(chat_client, "用通道 L 复核这份报告", report_id=str(report.id))
    sid = _session_id(first)

    with patch(
        "app.services.channel_l_runtime.start_run",
        new=AsyncMock(side_effect=RuntimeError("db connection reset")),
    ):
        events = _post_chat(chat_client, "确认", session_id=sid, report_id=str(report.id))

    assert _events_of(events, "channel_l_started") == []
    assert "请稍后重试" in _chunk_text(events)
    assert _events_of(events, "done"), events  # 流正常收尾


def test_cancel_run_transient_error_yields_error_chunk(chat_client, db):
    """cancel_run 抛非领域异常：错误落 chunk、done 正常收尾。"""
    report = _seed_report(db)
    skill, ver = _make_skill(db)
    run = _seed_run(db, report, skill, ver, _current_user_id(db), status="running")

    with patch(
        "app.services.channel_l_runtime.cancel_run",
        new=AsyncMock(side_effect=RuntimeError("db connection reset")),
    ):
        events = _post_chat(
            chat_client, f"取消通道 L 运行 {run.id}", report_id=str(report.id)
        )

    assert "请稍后重试" in _chunk_text(events)
    assert _events_of(events, "done"), events
    db.refresh(run)
    assert run.status == "running"  # 未误置为 cancelled


def test_pending_cache_bounded():
    """进程内缓存写入时清扫过期条目并按上限逐出最旧（绝不无界增长）。"""
    rct._PENDING.clear()
    base = time.time()
    for i in range(rct._PENDING_MAX_SIZE + 10):
        rct._set_pending(rct._PendingProposal(
            session_id=f"s{i}", user_id=None, skill_id="sk", skill_slug="sk",
            skill_name="n", mode="filter", report_id="r", ts=base + i * 0.001,
        ))
    assert len(rct._PENDING) <= rct._PENDING_MAX_SIZE
    assert "s0" not in rct._PENDING  # 最旧已被逐出
    assert f"s{rct._PENDING_MAX_SIZE + 9}" in rct._PENDING  # 最新保留
    rct._PENDING.clear()


# ---------------------------------------------------------------------------
# get / cancel 工具
# ---------------------------------------------------------------------------


def _seed_run(db, report, skill, ver, user_id, status="running", lease_until=None):
    run = AuditSkillRun(
        id=uuid.uuid4(), skill_id=skill.id, skill_version_id=ver.id,
        report_id=report.id, trigger="robot", status=status,
        progress={"done": 1, "total": 3, "message": "running"},
        result_summary={}, created_by=user_id,
        lease_until=lease_until,
    )
    db.add(run)
    db.commit()
    db.refresh(run)
    return run


def test_get_run_status_via_chat(chat_client, db):
    report = _seed_report(db)
    skill, ver = _make_skill(db)
    run = _seed_run(db, report, skill, ver, _current_user_id(db), status="running")

    events = _post_chat(chat_client, "复核跑得怎么样了", report_id=str(report.id))

    tool_calls = _events_of(events, "tool_call")
    assert len(tool_calls) == 1
    assert tool_calls[0]["data"]["tool"] == "get_channel_l_run"
    assert tool_calls[0]["data"]["arguments"]["run_id"] == str(run.id)
    body = _chunk_text(events)
    assert "运行中" in body
    assert "1/3" in body


# ---------------------------------------------------------------------------
# 复核明细追问（detail 意图 + 运行标记路由）
# ---------------------------------------------------------------------------


class TestRunDetailHeuristic:
    @pytest.mark.parametrize("message,expect", [
        ("否决的是哪1条", True),
        ("哪些被否决了", True),
        ("未复核的5条具体是哪些", True),
        ("确认了哪些", True),
        ("复核结果", False),    # 无结论词 → get
        ("确认一下", False),    # 无追问词
        ("明细", False),        # 无结论词
    ])
    def test_detail_heuristic(self, message, expect):
        assert rct.looks_like_run_detail_query(message) is expect

    def test_classify_detail_precedence(self):
        assert rct._classify(rct._normalize("否决的是哪1条")) == "detail"
        assert rct._classify(rct._normalize("复核结果")) == "get"
        assert rct._classify(rct._normalize("取消运行")) == "cancel"


def _seed_terminal_run_with_items(db, report, skill, ver, user_id):
    run = AuditSkillRun(
        id=uuid.uuid4(), skill_id=skill.id, skill_version_id=ver.id,
        report_id=report.id, trigger="robot", status="succeeded",
        progress={"done": 3, "total": 3, "message": "done"},
        result_summary={
            "total": 3, "reviewed_scope": 3,
            "confirmed": 1, "rejected": 1, "unreviewed": 1,
            "items": [
                {"issue_id": str(uuid.uuid4()), "title": "被否决的问题甲",
                 "verdict": "rejected", "reason": "误报：左右值口径一致"},
                {"issue_id": str(uuid.uuid4()), "title": "未复核的问题乙",
                 "verdict": "unreviewed", "reason": "LLM 复核超时"},
                {"issue_id": str(uuid.uuid4()), "title": "被确认的问题丙",
                 "verdict": "confirmed", "reason": "成立"},
            ],
        },
        created_by=user_id,
    )
    db.add(run)
    db.commit()
    db.refresh(run)
    return run


def test_detail_followup_after_terminal_summary(chat_client, db):
    """终态总结挂运行标记 → 无关键词追问「否决的是哪条」→ 确定性明细回复；
    明细回复同样挂标记，追问链延续。"""
    report = _seed_report(db)
    skill, ver = _make_skill(db)
    _seed_terminal_run_with_items(db, report, skill, ver, _current_user_id(db))

    # 第一轮：查询结果（建立活动运行标记）
    events1 = _post_chat(chat_client, "复核结果", report_id=str(report.id))
    sid = _session_id(events1)
    assert "确认 1 条" in _chunk_text(events1)

    # 第二轮：明细追问（无任何通道 L 关键词，靠运行标记路由进 detail）
    events2 = _post_chat(
        chat_client, "否决的是哪1条", session_id=sid, report_id=str(report.id)
    )
    tool_calls = _events_of(events2, "tool_call")
    assert len(tool_calls) == 1
    assert tool_calls[0]["data"]["tool"] == "get_channel_l_run_detail"
    body = _chunk_text(events2)
    assert "否决 1 条" in body
    assert "被否决的问题甲" in body
    assert "误报：左右值口径一致" in body
    assert "被确认的问题丙" not in body  # 只答所问

    # 第三轮：追问链延续 —— 明细回复也挂标记，可继续问其他结论桶
    events3 = _post_chat(
        chat_client, "那未复核的具体是哪些", session_id=sid, report_id=str(report.id)
    )
    body3 = _chunk_text(events3)
    assert "未复核的问题乙" in body3
    assert "被否决的问题甲" not in body3


def test_detail_followup_without_marker_falls_through(chat_client, db):
    """无活动运行标记时，「否决的是哪条」不进通道 L 路径（不劫持普通对话）。"""
    report = _seed_report(db)
    skill, ver = _make_skill(db)
    _seed_terminal_run_with_items(db, report, skill, ver, _current_user_id(db))

    with (
        patch("app.core.config.settings.LLM_API_KEY", ""),
        patch("app.core.config.settings.LLM_CHAT_API_KEY", ""),
        patch("app.routers.robot.SessionLocal", _TestingSessionLocal),
    ):
        events = _post_chat(chat_client, "否决的是哪1条", report_id=str(report.id))
    assert not _events_of(events, "tool_call")  # 未触发 get_channel_l_run_detail


def test_detail_old_run_falls_back_to_issue_prefix(chat_client, db):
    """旧运行（无 items 明细）：回退按问题单 [通道L·疑似误报] 标注列举否决项。"""
    report = _seed_report(db)
    skill, ver = _make_skill(db)
    _seed_run(db, report, skill, ver, _current_user_id(db), status="succeeded")
    seed_issue(db, report, title="历史否决的问题", ai_suggestion="[通道L·疑似误报] 口径一致")

    events1 = _post_chat(chat_client, "复核结果", report_id=str(report.id))
    sid = _session_id(events1)
    events2 = _post_chat(
        chat_client, "否决的是哪条", session_id=sid, report_id=str(report.id)
    )
    body = _chunk_text(events2)
    assert "旧版本运行" in body
    assert "历史否决的问题" in body


def test_cancel_run_via_chat(chat_client, db):
    report = _seed_report(db)
    skill, ver = _make_skill(db)
    run = _seed_run(db, report, skill, ver, _current_user_id(db), status="running")

    events = _post_chat(
        chat_client, f"取消通道 L 运行 {run.id}", report_id=str(report.id)
    )

    tool_calls = _events_of(events, "tool_call")
    assert len(tool_calls) == 1
    assert tool_calls[0]["data"]["tool"] == "cancel_channel_l_run"
    assert "已取消" in _chunk_text(events)
    db.refresh(run)
    assert run.status == "cancelled"


def _current_user_id(db):
    from app.models.models import User
    return db.query(User).filter(User.username == "cl_user").first().id


# ---------------------------------------------------------------------------
# 诚实失败：queued_stale / queued_busy / poll_timeout
# ---------------------------------------------------------------------------


def _confirmed_start_with_poll(chat_client, db, get_run_side_effect, monkeypatch):
    """发起确认启动并 mock get_run 轮询序列。"""
    report = _seed_report(db)
    _make_skill(db)
    seed_issue(db, report=report, severity="danger", title="问题1")

    first = _post_chat(chat_client, "用通道 L 复核这份报告", report_id=str(report.id))
    sid = _session_id(first)

    monkeypatch.setattr(rct, "_QUEUED_STALE_SEC", 0.02)
    with patch("app.services.channel_l_runtime.get_run", new=AsyncMock(side_effect=get_run_side_effect)):
        events = _post_chat(chat_client, "确认", session_id=sid, report_id=str(report.id))
    return events


def test_queued_stale_no_alive_worker(chat_client, db, monkeypatch):
    """无存活 running + queued 超时 → progress 与 chunk 均含「未被认领」，不含「仍在执行」。"""

    async def _fake_get_run(_db, rid):
        return _run_ns(
            uuid.UUID(rid),
            "queued",
            {},
            {},
            created_at=datetime.now(timezone.utc) - timedelta(seconds=60),
        )

    events = _confirmed_start_with_poll(chat_client, db, _fake_get_run, monkeypatch)

    progress_msgs = [e["data"]["message"] for e in _events_of(events, "channel_l_progress")]
    assert any("未被" in m or "认领" in m for m in progress_msgs)
    body = _chunk_text(events)
    assert "未被" in body or "认领" in body
    assert "仍在执行" not in body


def test_queued_busy_with_alive_running_worker(chat_client, db, monkeypatch):
    """有 running 且 lease 未过期 + 本 run queued 超时 → 不报「请启动 worker」。"""
    report = _seed_report(db)
    skill, ver = _make_skill(db)
    user_id = _current_user_id(db)
    other_report = _seed_report(db, code="000073")
    _seed_run(
        db, other_report, skill, ver, user_id, status="running",
        lease_until=datetime.now(timezone.utc) + timedelta(minutes=5),
    )
    seed_issue(db, report=report, severity="danger", title="问题1")

    first = _post_chat(chat_client, "用通道 L 复核这份报告", report_id=str(report.id))
    sid = _session_id(first)

    async def _fake_get_run(_db, rid):
        return _run_ns(
            uuid.UUID(rid),
            "queued",
            {},
            {},
            created_at=datetime.now(timezone.utc) - timedelta(seconds=60),
        )

    monkeypatch.setattr(rct, "_QUEUED_STALE_SEC", 0.02)
    monkeypatch.setattr(rct, "_POLL_MAX_SEC", 0.15)
    with patch("app.services.channel_l_runtime.get_run", new=AsyncMock(side_effect=_fake_get_run)):
        events = _post_chat(chat_client, "确认", session_id=sid, report_id=str(report.id))

    combined = " ".join(
        [e["data"].get("message", "") for e in _events_of(events, "channel_l_progress")]
        + [_chunk_text(events)]
    )
    assert "请启动" not in combined and "channel-l-worker" not in combined.lower()
    assert "排队" in combined or "稍候" in combined or "执行中" in combined


def test_poll_timeout_running_still_executing_chunk(chat_client, db, monkeypatch):
    """running 封顶（poll_timeout）时 chunk 仍可含「仍在执行」。"""
    report = _seed_report(db)
    _make_skill(db)
    seed_issue(db, report=report, severity="danger", title="问题1")

    first = _post_chat(chat_client, "用通道 L 复核这份报告", report_id=str(report.id))
    sid = _session_id(first)

    async def _always_running(_db, rid):
        return _run_ns(uuid.UUID(rid), "running", {"done": 1, "total": 99, "message": "running"}, {})

    monkeypatch.setattr(rct, "_POLL_MAX_SEC", 0.05)
    monkeypatch.setattr(rct, "_POLL_INTERVAL_SEC", 0.01)
    with patch("app.services.channel_l_runtime.get_run", new=AsyncMock(side_effect=_always_running)):
        events = _post_chat(chat_client, "确认", session_id=sid, report_id=str(report.id))

    assert "仍在执行" in _chunk_text(events)


def test_requeue_old_created_at_still_queued_stale(chat_client, db, monkeypatch):
    """requeue 后 created_at 偏旧、无活 worker → 仍可 queued_stale（偏严可接受）。"""

    async def _fake_get_run(_db, rid):
        return _run_ns(
            uuid.UUID(rid),
            "queued",
            {},
            {},
            created_at=datetime.now(timezone.utc) - timedelta(hours=2),
        )

    events = _confirmed_start_with_poll(chat_client, db, _fake_get_run, monkeypatch)
    body = _chunk_text(events)
    assert "未被" in body or "认领" in body


# ---------------------------------------------------------------------------
# 诊断上下文标记（问题排查 · Task 4）
# ---------------------------------------------------------------------------


class TestTriageMarkers:
    @staticmethod
    def _seed_u1(db):
        from app.core.security import get_password_hash
        from app.models.models import User
        if db.get(User, "u-1") is None:
            db.add(User(
                id="u-1", username="u1", display_name="u1", role="viewer",
                password_hash=get_password_hash("x"), is_active=True,
            ))
            db.commit()

    def test_roundtrip_context_marker(self):
        marker = rct.encode_triage_context_marker("i-1", "r-1", "u-1")
        payload = rct._decode_triage_marker(f"正文{marker}")
        assert payload["kind"] == "triage"
        assert payload["issue_id"] == "i-1"

    def test_roundtrip_selection_marker(self):
        marker = rct.encode_triage_selection_marker(["i-1", "i-2"], "r-1", "u-1")
        payload = rct._decode_triage_marker(f"正文{marker}")
        assert payload["kind"] == "triage-select"
        assert payload["issue_ids"] == ["i-1", "i-2"]

    def test_strip_internal_markers_removes_both(self):
        triage = rct.encode_triage_context_marker("i-1", "r-1", "u-1")
        proposal = rct._encode_proposal_marker(rct._PendingProposal(
            session_id="s-1", user_id="u-1", skill_id="sk-1", skill_slug="test",
            skill_name="测试技能", mode="filter", report_id="r-1", ts=time.time(),
        ))
        assert rct.strip_internal_markers(f"正文{triage}{proposal}") == "正文"

    def test_active_triage_from_history(self, db):
        self._seed_u1(db)
        from app.models.models import RobotChatMessage
        marker = rct.encode_triage_context_marker("i-1", "r-1", "u-1")
        db.add(RobotChatMessage(session_id="s-t", role="user", content="排查", user_id="u-1"))
        db.add(RobotChatMessage(session_id="s-t", role="assistant", content=f"结论{marker}", user_id="u-1"))
        db.commit()
        active = rct.get_active_triage("s-t", "u-1", db=db)
        assert active is not None and active["kind"] == "triage"

    def test_active_triage_invalidated_by_newer_unmarked_reply(self, db):
        import time as _time
        self._seed_u1(db)
        from app.models.models import RobotChatMessage
        marker = rct.encode_triage_context_marker("i-1", "r-1", "u-1")
        db.add(RobotChatMessage(session_id="s-t2", role="assistant", content=f"结论{marker}", user_id="u-1"))
        db.commit()
        # 构造一条更晚的无标记 assistant 消息
        later = RobotChatMessage(session_id="s-t2", role="assistant", content="新话题", user_id="u-1")
        db.add(later)
        db.commit()
        assert rct.get_active_triage("s-t2", "u-1", db=db) is None

    def test_intent_markers(self):
        assert rct.looks_like_triage_intent("排查一下这个问题") is True
        assert rct.looks_like_triage_intent("为什么会报这条") is True
        assert rct.looks_like_triage_intent("分析一下这个问题为什么报") is True
        assert rct.looks_like_triage_intent("定位这个问题的根因") is True
        # 防劫持：裸「分析/定位」不命中（data_query、原文定位类消息不受影响）
        assert rct.looks_like_triage_intent("分析一下最近的审核质量") is False
        assert rct.looks_like_triage_intent("今天天气怎么样") is False
