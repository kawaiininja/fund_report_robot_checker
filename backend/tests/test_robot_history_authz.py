import uuid
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from app.core.database import get_db
from app.core.security import get_current_user
from app.main import app
from app.models.models import RobotChatMessage
from app.routers.robot import _call_llm_stream
from fastapi.testclient import TestClient
from tests.conftest import seed_user


def test_history_hides_other_users_session(db):
    owner = seed_user(db, username="rob_owner", role="auditor", allowed_fund_codes=["000072"])
    other = seed_user(db, username="rob_other", role="auditor", allowed_fund_codes=["000072"])
    sid = uuid.uuid4()
    db.add(RobotChatMessage(
        id=uuid.uuid4(), session_id=sid, role="user",
        content="secret", user_id=owner.id,
    ))
    db.commit()

    def _db():
        yield db

    mock = SimpleNamespace(
        id=other.id, username=other.username, display_name=other.display_name,
        role=other.role, is_active=True, allowed_fund_codes=other.allowed_fund_codes,
    )
    app.dependency_overrides[get_db] = _db
    app.dependency_overrides[get_current_user] = lambda: mock
    with TestClient(app) as c:
        res = c.get(f"/api/robot/history/{sid}")
    app.dependency_overrides.clear()
    assert res.status_code == 200
    assert res.json().get("messages") == []


@pytest.mark.asyncio
async def test_llm_stream_excludes_other_users_history(db):
    """Cross-user session_id must not inject prior messages into LLM context."""
    owner = seed_user(db, username="llm_owner", role="auditor", allowed_fund_codes=["000072"])
    other = seed_user(db, username="llm_other", role="auditor", allowed_fund_codes=["000072"])
    sid = uuid.uuid4()
    db.add(RobotChatMessage(
        id=uuid.uuid4(), session_id=sid, role="user",
        content="secret-from-owner", user_id=owner.id,
    ))
    db.commit()

    captured_messages: list[dict] = []

    async def fake_stream(messages, **kwargs):
        captured_messages.extend(messages)
        yield "ok"

    mock_client = MagicMock()
    mock_client.chat_stream = fake_stream

    from app.services.kg_service import KGChunk
    chunks = [KGChunk(source="test.md", heading="测试", text="测试内容")]

    with patch("app.services.robot_service.get_chat_client", return_value=mock_client):
        async for _ in _call_llm_stream("hello", "kg", chunks, db, str(sid), user_id=other.id):
            pass

    history_contents = [
        m["content"] for m in captured_messages if m["role"] in ("user", "assistant")
    ]
    assert "secret-from-owner" not in history_contents
    assert any(m["content"] == "hello" for m in captured_messages if m["role"] == "user")
