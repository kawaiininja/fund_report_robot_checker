"""知识图谱检索与审文对话 KG 流程测试"""

import json
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from fastapi.testclient import TestClient

from app.core.config import settings
from app.core.database import get_db
from app.core.security import get_current_user
from app.main import app
from app.services import kg_service
from app.services.kg_service import KGChunk
from app.services.robot_service import OUT_OF_SCOPE_REPLY
from tests.conftest import _TestingSessionLocal, seed_user


class TestKGChunking:
    def test_split_by_headings(self, tmp_path, monkeypatch):
        md = tmp_path / "a.md"
        md.write_text("# 标题一\n内容一\n\n## 标题二\n内容二\n", encoding="utf-8")
        monkeypatch.setattr(settings, "KG_DOCS_DIR", str(tmp_path))
        chunks = kg_service.load_kg_chunks(force=True)
        assert len(chunks) == 2
        assert chunks[0].heading == "标题一"
        assert "内容一" in chunks[0].text
        assert chunks[1].heading == "标题二"

    def test_missing_dir_returns_empty(self, tmp_path, monkeypatch):
        monkeypatch.setattr(settings, "KG_DOCS_DIR", str(tmp_path / "nope"))
        assert kg_service.load_kg_chunks(force=True) == []


class TestKGRetrieve:
    def test_hit(self):
        """知识图谱相关问题能命中相关块"""
        results = kg_service.retrieve("审核的四个通道分别是什么")
        assert results
        sources = {c.source for c in results}
        assert "business-flows.md" in sources

    def test_miss(self):
        """与知识图谱无关的问题返回空"""
        assert kg_service.retrieve("今天天气怎么样") == []
        assert kg_service.retrieve("红烧肉怎么做") == []

    def test_keywords_boost(self):
        """LLM 提取的关键词参与检索"""
        results = kg_service.retrieve("部署", keywords=["生产环境", "docker-compose"])
        assert results
        assert any(c.source == "integrations.md" for c in results)


def _post_chat(client, message: str) -> list[dict]:
    """读取 SSE 流，返回事件列表"""
    events = []
    with client.stream("POST", "/api/robot/chat", json={"message": message}) as resp:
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
    user = seed_user(db, username="kg_user", role="auditor", allowed_fund_codes=["000072"])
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


async def _fake_understand(message):
    return {"intent": "测试意图", "project_related": True, "keywords": ["审核", "通道"]}


async def _fake_understand_general(message):
    return {"intent": "闲聊", "project_related": False, "keywords": []}


async def _fake_understand_unknown(message):
    return {"intent": "", "project_related": None, "keywords": []}


class TestRobotChatKGFlow:
    def test_out_of_scope_reply(self, chat_client, monkeypatch):
        """项目问题 + 知识图谱未命中 → 固定超纲回复，且不调用 LLM 生成"""
        monkeypatch.setattr(settings, "LLM_CHAT_API_KEY", "sk-test")
        stream_called = []

        async def fake_stream(*a, **kw):
            stream_called.append(True)
            yield "不应出现"

        with (
            patch("app.routers.robot.understand_query", side_effect=_fake_understand),
            patch("app.routers.robot.kg_service.retrieve", return_value=[]),
            patch("app.routers.robot.SessionLocal", _TestingSessionLocal),
            patch("app.services.robot_service.get_chat_client") as gc,
        ):
            gc.return_value.chat_stream = fake_stream
            events = _post_chat(chat_client, "今天天气怎么样")

        chunks = [e["data"]["content"] for e in events if e["event"] == "chunk"]
        assert chunks == [OUT_OF_SCOPE_REPLY]
        assert not stream_called
        # thinking 流程包含语义理解与检索步骤
        labels = [e["data"]["label"] for e in events if e["event"] == "thinking"]
        assert labels[:2] == ["语义理解", "检索知识图谱"]

    def test_kg_hit_streams_answer(self, chat_client, monkeypatch):
        """项目问题 + 知识图谱命中 → 注入图谱内容并流式回答"""
        monkeypatch.setattr(settings, "LLM_CHAT_API_KEY", "sk-test")
        captured: list[dict] = []

        async def fake_stream(messages, **kwargs):
            captured.extend(messages)
            yield "根据知识图谱，"
            yield "共有四个审核通道。"

        chunks = [KGChunk(source="business-flows.md", heading="四通道", text="A/B/U/C 四通道说明")]
        mock_client = MagicMock()
        mock_client.chat_stream = fake_stream

        with (
            patch("app.routers.robot.understand_query", side_effect=_fake_understand),
            patch("app.routers.robot.kg_service.retrieve", return_value=chunks),
            patch("app.routers.robot.SessionLocal", _TestingSessionLocal),
            patch("app.services.robot_service.get_chat_client", return_value=mock_client),
        ):
            events = _post_chat(chat_client, "审核有哪些通道")

        reply = "".join(e["data"]["content"] for e in events if e["event"] == "chunk")
        assert reply == "根据知识图谱，共有四个审核通道。"
        # 知识图谱内容已注入 prompt
        kg_msgs = [m for m in captured if m["role"] == "system" and "KNOWLEDGE_BEGIN" in m["content"]]
        assert kg_msgs and "A/B/U/C 四通道说明" in kg_msgs[0]["content"]
        # thinking 中包含来源文件名
        think_texts = [e["data"]["content"] for e in events if e["event"] == "thinking"]
        assert any("business-flows.md" in t for t in think_texts)

    def test_general_question_uses_model_only(self, chat_client, monkeypatch):
        """非项目问题 → 模型自身能力回答，不检索知识图谱"""
        monkeypatch.setattr(settings, "LLM_CHAT_API_KEY", "sk-test")
        captured: list[dict] = []

        async def fake_stream(messages, **kwargs):
            captured.extend(messages)
            yield "我是 AI 助手。"

        mock_client = MagicMock()
        mock_client.chat_stream = fake_stream

        with (
            patch("app.routers.robot.understand_query", side_effect=_fake_understand_general),
            patch("app.routers.robot.kg_service.retrieve") as mock_retrieve,
            patch("app.routers.robot.SessionLocal", _TestingSessionLocal),
            patch("app.services.robot_service.get_chat_client", return_value=mock_client),
        ):
            events = _post_chat(chat_client, "你是谁")

        reply = "".join(e["data"]["content"] for e in events if e["event"] == "chunk")
        assert reply == "我是 AI 助手。"
        mock_retrieve.assert_not_called()
        # 通用回答不应注入知识图谱
        assert not any("KNOWLEDGE_BEGIN" in m["content"] for m in captured)
        labels = [e["data"]["label"] for e in events if e["event"] == "thinking"]
        assert "问题路由" in labels

    def test_understand_failure_falls_back_to_general(self, chat_client, monkeypatch):
        """语义理解失败（project_related=None）且 KG 未命中 → 回退通用回答"""
        monkeypatch.setattr(settings, "LLM_CHAT_API_KEY", "sk-test")

        async def fake_stream(messages, **kwargs):
            yield "通用回答"

        mock_client = MagicMock()
        mock_client.chat_stream = fake_stream

        with (
            patch("app.routers.robot.understand_query", side_effect=_fake_understand_unknown),
            patch("app.routers.robot.kg_service.retrieve", return_value=[]),
            patch("app.routers.robot.SessionLocal", _TestingSessionLocal),
            patch("app.services.robot_service.get_chat_client", return_value=mock_client),
        ):
            events = _post_chat(chat_client, "任意问题")

        reply = "".join(e["data"]["content"] for e in events if e["event"] == "chunk")
        assert reply == "通用回答"
        labels = [e["data"]["label"] for e in events if e["event"] == "thinking"]
        assert "回退通用回答" in labels
