"""机器人「这份报告有什么问题」→ 审核面板四维统计"""

import json
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from app.core.database import get_db
from app.core.security import get_current_user
from app.main import app
from app.services.robot_service import (
    format_report_issue_stats_reply,
    is_report_issue_question,
)
from tests.conftest import (
    _TestingSessionLocal,
    seed_fund,
    seed_issue,
    seed_report,
    seed_user,
)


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


@pytest.fixture
def chat_client(db):
    user = seed_user(db, username="ri_user", role="auditor", allowed_fund_codes=["000072"])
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


def test_is_report_issue_question_heuristic():
    assert is_report_issue_question("这份报告有什么问题？")
    assert is_report_issue_question("问题统计一下")
    assert not is_report_issue_question("最近审核质量怎么样")


def test_format_report_issue_stats_reply_four_dims():
    text = format_report_issue_stats_reply(
        "华安媒体互联网混合 q1",
        {"danger": 2, "warning": 3, "info": 1, "skip": 4},
    )
    assert "严重**：2" in text
    assert "警告**：3" in text
    assert "提示**：1" in text
    assert "跳过**：4" in text
    assert "华安媒体互联网混合 q1" in text
    assert "按审核面板「问题」统计" in text


def test_format_report_issue_stats_reply_db_fallback_disclaimer():
    text = format_report_issue_stats_reply(
        "测试基金 q1",
        {"danger": 1, "warning": 0, "info": 0, "skip": 0},
        panel_aligned=False,
    )
    assert "不含面板 UFA 合成项" in text
    assert "按审核面板「问题」统计" not in text


def test_chat_report_issues_uses_panel_stats(chat_client, db):
    fund = seed_fund(db, code="000072", name="测试基金")
    report = seed_report(db, fund=fund, report_type="q1", status="待复核")
    seed_issue(db, report=report, severity="danger", title="严重1")
    # 面板统计优先于 DB：故意传不同数字验证前端口径
    panel_stats = {"danger": 5, "warning": 6, "info": 7, "skip": 8}

    with (
        patch("app.core.config.settings.LLM_API_KEY", "test-key"),
        patch("app.routers.robot.SessionLocal", _TestingSessionLocal),
    ):
        events = _post_chat(
            chat_client,
            "这份报告有什么问题？",
            report_id=str(report.id),
            issue_stats=panel_stats,
        )

    chunks = [e["data"]["content"] for e in events if e.get("event") == "chunk"]
    assert chunks, events
    body = "".join(chunks)
    assert "严重**：5" in body
    assert "警告**：6" in body
    assert "提示**：7" in body
    assert "跳过**：8" in body
    assert "测试基金" in body


def test_chat_report_issues_db_fallback_chunk_disclaimer(chat_client, db):
    """无面板 issue_stats：启发式路径 chunk 须标注不含面板 UFA 合成项。"""
    fund = seed_fund(db, code="000072", name="测试基金")
    report = seed_report(db, fund=fund, report_type="q1", status="待复核")
    seed_issue(db, report=report, severity="danger", title="严重1")

    with (
        patch("app.core.config.settings.LLM_API_KEY", "test-key"),
        patch("app.routers.robot.SessionLocal", _TestingSessionLocal),
    ):
        events = _post_chat(
            chat_client,
            "这份报告有什么问题？",
            report_id=str(report.id),
        )

    body = "".join(e["data"]["content"] for e in events if e.get("event") == "chunk")
    assert "不含面板 UFA 合成项" in body
    assert "按审核面板「问题」统计（与面板四维一致）" not in body
    assert "严重**：1" in body


def test_chat_report_issues_llm_path_db_fallback_chunk_disclaimer(chat_client, db):
    """无面板 issue_stats：LLM 判 report_issues 时 chunk/thinking 均诚实标注。"""
    from unittest.mock import AsyncMock

    fund = seed_fund(db, code="000072", name="测试基金")
    report = seed_report(db, fund=fund, report_type="q1", status="待复核")
    seed_issue(db, report=report, severity="warning", title="警告1")

    with (
        patch("app.core.config.settings.LLM_API_KEY", "test-key"),
        patch("app.routers.robot.SessionLocal", _TestingSessionLocal),
        patch(
            "app.routers.robot.understand_query",
            new=AsyncMock(return_value={
                "project_related": True,
                "query_type": "report_issues",
                "intent": "报告问题统计",
                "keywords": [],
            }),
        ),
    ):
        events = _post_chat(
            chat_client,
            "帮我汇总一下问题数量",
            report_id=str(report.id),
        )

    body = "".join(e["data"]["content"] for e in events if e.get("event") == "chunk")
    thinking = "".join(
        e["data"].get("content", "") for e in events if e.get("event") == "thinking"
    )
    assert "不含面板 UFA 合成项" in body
    assert "按审核面板「问题」统计（与面板四维一致）" not in body
    assert "不含面板 UFA 合成项" in thinking
    assert "按审核面板四维" not in thinking
    assert "警告**：1" in body


def test_chat_report_issues_without_report_id_prompts_workbench(chat_client):
    with (
        patch("app.core.config.settings.LLM_API_KEY", "test-key"),
        patch("app.routers.robot.SessionLocal", _TestingSessionLocal),
    ):
        events = _post_chat(chat_client, "这份报告有什么问题？")
    chunks = [e["data"]["content"] for e in events if e.get("event") == "chunk"]
    body = "".join(chunks)
    assert "审核工作台" in body
