"""机器人数据查询通道（data_query 路由）测试"""

from datetime import datetime
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from fastapi.testclient import TestClient

from app.core.config import settings
from app.core.database import get_db
from app.core.security import get_current_user
from app.main import app
from tests.conftest import (
    _TestingSessionLocal,
    seed_audit_session,
    seed_fund,
    seed_issue,
    seed_report,
    seed_user,
)
from tests.test_kg_service import _post_chat


@pytest.fixture
def chat_client(db):
    user = seed_user(db, username="dq_user", role="auditor", allowed_fund_codes=["000072"])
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


async def _fake_understand_data(message):
    return {
        "intent": "查询近三个工作日审核质量",
        "query_type": "data_query",
        "project_related": True,
        "keywords": ["审核质量", "工作日"],
    }


class TestRobotDataQuery:
    def test_data_query_injects_metrics(self, chat_client, db, monkeypatch):
        """data_query → 数据库指标以 DATA_BEGIN 注入 prompt，LLM 组织回答"""
        monkeypatch.setattr(settings, "LLM_CHAT_API_KEY", "sk-test")
        # 窗口含今天（工作日），造一条今日完成的审核与问题
        fund = seed_fund(db)
        user = seed_user(db, username="dq_op")
        report = seed_report(db, fund, status="审核完成")
        seed_audit_session(db, report, user, started_at=datetime.now(), completed_at=datetime.now())
        seed_issue(db, report, severity="warning")

        captured: list[dict] = []

        async def fake_stream(messages, **kwargs):
            captured.extend(messages)
            yield "近 3 个工作日完成审核 1 份，"
            yield "发现 1 条问题。"

        mock_client = MagicMock()
        mock_client.chat_stream = fake_stream

        with (
            patch("app.routers.robot.understand_query", side_effect=_fake_understand_data),
            patch("app.routers.robot.kg_service.retrieve") as mock_retrieve,
            patch("app.routers.robot.SessionLocal", _TestingSessionLocal),
            patch("app.services.robot_service.get_chat_client", return_value=mock_client),
        ):
            events = _post_chat(chat_client, "最近三个工作日的审核质量怎么样")

        reply = "".join(e["data"]["content"] for e in events if e["event"] == "chunk")
        assert reply == "近 3 个工作日完成审核 1 份，发现 1 条问题。"
        # 数据通道不检索知识图谱
        mock_retrieve.assert_not_called()
        # 指标 JSON 已注入 prompt，且为真实计算数字
        data_msgs = [m for m in captured if m["role"] == "system" and "DATA_BEGIN" in m["content"]]
        assert data_msgs
        assert '"reports_audited": 1' in data_msgs[0]["content"]
        assert '"warning": 1' in data_msgs[0]["content"]
        # thinking 流程：语义理解 → 识别为数据查询 → 查询审核数据库
        labels = [e["data"]["label"] for e in events if e["event"] == "thinking"]
        assert labels == ["语义理解", "识别为数据查询", "查询审核数据库"]

    def test_data_query_empty_window(self, chat_client, monkeypatch):
        """窗口内零数据 → 注入 reports_audited=0，由 LLM 据实回答"""
        monkeypatch.setattr(settings, "LLM_CHAT_API_KEY", "sk-test")
        captured: list[dict] = []

        async def fake_stream(messages, **kwargs):
            captured.extend(messages)
            yield "最近 3 个工作日没有审核记录。"

        mock_client = MagicMock()
        mock_client.chat_stream = fake_stream

        with (
            patch("app.routers.robot.understand_query", side_effect=_fake_understand_data),
            patch("app.routers.robot.SessionLocal", _TestingSessionLocal),
            patch("app.services.robot_service.get_chat_client", return_value=mock_client),
        ):
            events = _post_chat(chat_client, "最近三个工作日审得怎么样")

        reply = "".join(e["data"]["content"] for e in events if e["event"] == "chunk")
        assert reply == "最近 3 个工作日没有审核记录。"
        data_msgs = [m for m in captured if m["role"] == "system" and "DATA_BEGIN" in m["content"]]
        assert data_msgs and '"reports_audited": 0' in data_msgs[0]["content"]

    def test_legacy_response_without_query_type_unchanged(self, chat_client, monkeypatch):
        """旧格式响应（无 query_type，仅 project_related=False）仍走通用回答"""
        monkeypatch.setattr(settings, "LLM_CHAT_API_KEY", "sk-test")

        async def fake_understand_legacy(message):
            return {"intent": "闲聊", "project_related": False, "keywords": []}

        async def fake_stream(messages, **kwargs):
            yield "通用回答"

        mock_client = MagicMock()
        mock_client.chat_stream = fake_stream

        with (
            patch("app.routers.robot.understand_query", side_effect=fake_understand_legacy),
            patch("app.routers.robot.kg_service.retrieve") as mock_retrieve,
            patch("app.routers.robot.SessionLocal", _TestingSessionLocal),
            patch("app.services.robot_service.get_chat_client", return_value=mock_client),
        ):
            events = _post_chat(chat_client, "你是谁")

        reply = "".join(e["data"]["content"] for e in events if e["event"] == "chunk")
        assert reply == "通用回答"
        mock_retrieve.assert_not_called()
        labels = [e["data"]["label"] for e in events if e["event"] == "thinking"]
        assert labels == ["语义理解", "问题路由"]
