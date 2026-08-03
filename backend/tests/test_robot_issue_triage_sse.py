"""机器人 · 问题排查诊断 SSE 契约测试

锁定语义：
- 显式 issue_id 直进诊断：thinking → chunk（含根因分类）→ done；首轮结论回写 ai_suggestion
- 不支持类型（ai_audit/manual）确定性拒绝，不调 LLM
- 问题不存在/无权限确定性提示，不调 LLM
- 追问（活动诊断标记）带历史调 LLM，不回写
- 点名解析：唯一命中进诊断；多候选列编号，下一轮数字选中；零命中提示
"""

import json
import uuid
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app.core.database import get_db
from app.core.security import get_current_user
from app.main import app
from app.models.models import RobotChatMessage
from app.services import issue_triage_service as ts
from app.services import robot_channel_l_tools as rct
from tests.conftest import (
    _TestingSessionLocal,
    seed_fund,
    seed_issue,
    seed_report,
    seed_user,
)


def _post_chat(client, message: str, **extra) -> list[dict]:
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
    user = seed_user(db, username="tg_user", role="auditor", allowed_fund_codes=["000072"])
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
def _tools_db(monkeypatch):
    monkeypatch.setattr(rct, "SessionLocal", _TestingSessionLocal)
    yield


@pytest.fixture()
def fake_llm(monkeypatch):
    """mock 诊断 LLM 流；captured 收集调用消息。"""
    captured = []

    async def _fake(messages):
        captured.append(messages)
        for c in ["根因分类：公式错误\n", "依据：左值少了跨期项，建议检查规则表达式。"]:
            yield c

    monkeypatch.setattr(ts, "stream_issue_triage", _fake)
    return captured


def _report(db, code="000072"):
    fund = seed_fund(db, code=code, name=f"基金{code}")
    return seed_report(db, fund)


def _chunk_text(events):
    return "".join(e["data"]["content"] for e in events if e["event"] == "chunk")


class TestExplicitIssueId:
    def test_first_round_streams_and_writes_back(self, chat_client, db, fake_llm):
        report = _report(db)
        issue = seed_issue(db, report, issue_source="rule", title="净值披露不一致")
        events = _post_chat(chat_client, "排查一下这个问题：净值披露不一致", issue_id=str(issue.id))
        text = _chunk_text(events)
        assert "根因分类：公式错误" in text
        db.refresh(issue)
        assert issue.ai_suggestion is not None and "[通道L排查" in issue.ai_suggestion
        assert "公式错误" in issue.ai_suggestion
        # assistant 消息尾部带诊断上下文标记
        last = (
            db.query(RobotChatMessage)
            .filter(RobotChatMessage.role == "assistant")
            .order_by(RobotChatMessage.created_at.desc())
            .first()
        )
        assert "<!--issue-triage:" in last.content

    def test_unsupported_source_rejected_without_llm(self, chat_client, db, fake_llm):
        report = _report(db)
        issue = seed_issue(db, report, issue_source="ai_audit", title="文本表述问题")
        events = _post_chat(chat_client, "排查一下", issue_id=str(issue.id))
        assert "暂不支持" in _chunk_text(events)
        assert fake_llm == []

    def test_missing_issue_rejected_without_llm(self, chat_client, db, fake_llm):
        events = _post_chat(chat_client, "排查一下", issue_id=str(uuid.uuid4()))
        assert "不存在" in _chunk_text(events)
        assert fake_llm == []


class TestFollowup:
    def test_followup_uses_history_and_skips_writeback(self, chat_client, db, fake_llm):
        report = _report(db)
        issue = seed_issue(db, report, issue_source="rule", title="净值披露不一致")
        events = _post_chat(chat_client, "排查一下这个问题", issue_id=str(issue.id))
        session_id = [e for e in events if e["event"] == "session"][0]["data"]["session_id"]
        db.refresh(issue)
        first_write = issue.ai_suggestion

        events2 = _post_chat(chat_client, "再展开讲讲依据", session_id=session_id)
        assert "根因分类" in _chunk_text(events2)
        # 追问消息带上了第一轮历史
        assert len(fake_llm) == 2
        followup_messages = fake_llm[1]
        assert any("公式错误" in m["content"] for m in followup_messages if m["role"] == "assistant")
        assert "【用户追问】再展开讲讲依据" in followup_messages[-1]["content"]
        # 追问不回写
        db.refresh(issue)
        assert issue.ai_suggestion == first_write


class TestPointName:
    def test_unique_title_hit(self, chat_client, db, fake_llm):
        report = _report(db)
        issue = seed_issue(db, report, issue_source="rule", title="净值披露不一致")
        events = _post_chat(
            chat_client, "帮我排查一下净值披露不一致这条问题", report_id=str(report.id),
        )
        assert "根因分类" in _chunk_text(events)
        db.refresh(issue)
        assert issue.ai_suggestion is not None

    def test_multi_candidates_then_select(self, chat_client, db, fake_llm):
        report = _report(db)
        seed_issue(db, report, issue_source="rule", title="净值披露不一致")
        seed_issue(db, report, issue_source="rule", title="净值披露缺失")
        events = _post_chat(chat_client, "排查净值披露的问题", report_id=str(report.id))
        text = _chunk_text(events)
        assert "候选" in text and "1." in text and "2." in text
        assert fake_llm == []
        session_id = [e for e in events if e["event"] == "session"][0]["data"]["session_id"]
        events2 = _post_chat(chat_client, "1", session_id=session_id)
        assert "根因分类" in _chunk_text(events2)

    def test_zero_hit(self, chat_client, db, fake_llm):
        report = _report(db)
        seed_issue(db, report, issue_source="rule", title="净值披露不一致")
        events = _post_chat(chat_client, "排查一下完全不相关的东西", report_id=str(report.id))
        assert "没有命中" in _chunk_text(events)
        assert fake_llm == []


class TestRoutingPriority:
    def test_explicit_issue_id_bypasses_intent(self, chat_client, db, fake_llm):
        """消息无意图关键词，仅凭 issue_id 也进诊断。"""
        report = _report(db)
        issue = seed_issue(db, report, issue_source="rule", title="净值披露不一致")
        events = _post_chat(chat_client, "你好", issue_id=str(issue.id))
        assert "根因分类" in _chunk_text(events)
        db.refresh(issue)
        assert "[通道L排查" in issue.ai_suggestion

    def test_compound_sentence_prefers_channel_l(self, chat_client, db, fake_llm):
        """「复核+为什么报」复合句走通道 L（start 意图），不进诊断。"""
        report = _report(db)
        issue = seed_issue(db, report, issue_source="rule", title="净值披露不一致")
        events = _post_chat(
            chat_client, "复核一下这个问题，为什么报它",
            report_id=str(report.id),
        )
        thinking_labels = [e["data"]["label"] for e in events if e["event"] == "thinking"]
        assert "识别为通道 L 请求" in thinking_labels
        assert fake_llm == []
        db.refresh(issue)
        assert issue.ai_suggestion is None

    def test_report_stats_question_skips_triage(self, chat_client, db, fake_llm):
        """活动诊断标记存在时，报告统计问题仍走确定性统计。"""
        report = _report(db)
        issue = seed_issue(db, report, issue_source="rule", title="净值披露不一致")
        events = _post_chat(chat_client, "排查一下", issue_id=str(issue.id))
        session_id = [e for e in events if e["event"] == "session"][0]["data"]["session_id"]
        events2 = _post_chat(
            chat_client, "这份报告有什么问题",
            session_id=session_id, report_id=str(report.id),
        )
        text = _chunk_text(events2)
        assert "根因分类" not in text
        assert "按审核面板「问题」统计（与面板四维一致）" in text
        assert len(fake_llm) == 1  # 只有第一轮诊断调了 LLM
