"""DELETE /api/robot/sessions/{session_id} 会话删除端点测试"""

import uuid
from datetime import datetime
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app.core.database import get_db
from app.core.security import get_current_user
from app.main import app
from app.models.models import RobotChatMessage
from tests.conftest import seed_user


def _msg(db, session_id, role, content, user_id, created_at=None):
    m = RobotChatMessage(
        id=uuid.uuid4(),
        session_id=session_id,
        role=role,
        content=content,
        user_id=user_id,
        created_at=created_at or datetime(2026, 7, 22, 10, 0),
    )
    db.add(m)
    return m


@pytest.fixture
def delete_client(db):
    user = seed_user(db, username="del_user", role="auditor", allowed_fund_codes=["000072"])
    mock = SimpleNamespace(
        id=user.id,
        username=user.username,
        display_name=user.display_name,
        role=user.role,
        is_active=True,
        allowed_fund_codes=user.allowed_fund_codes,
    )

    def _db():
        yield db

    app.dependency_overrides[get_db] = _db
    app.dependency_overrides[get_current_user] = lambda: mock
    with TestClient(app) as c:
        yield c, user
    app.dependency_overrides.clear()


class TestDeleteChatSession:
    def test_deletes_own_session_messages(self, delete_client, db):
        client, user = delete_client
        sid = uuid.uuid4()
        keep = uuid.uuid4()
        _msg(db, sid, "user", "要删的问题", user.id)
        _msg(db, sid, "assistant", "要删的回答", user.id)
        _msg(db, keep, "user", "保留的问题", user.id)
        db.commit()

        res = client.delete(f"/api/robot/sessions/{sid}")
        assert res.status_code == 200
        body = res.json()
        assert body["session_id"] == str(sid)
        assert body["deleted"] == 2

        remaining = db.query(RobotChatMessage).filter(RobotChatMessage.user_id == user.id).all()
        assert len(remaining) == 1
        assert remaining[0].session_id == keep

        sessions = client.get("/api/robot/sessions").json()["sessions"]
        assert len(sessions) == 1
        assert sessions[0]["session_id"] == str(keep)

    def test_404_when_session_missing(self, delete_client):
        client, _user = delete_client
        res = client.delete(f"/api/robot/sessions/{uuid.uuid4()}")
        assert res.status_code == 404

    def test_cannot_delete_other_users_session(self, delete_client, db):
        client, user = delete_client
        other = seed_user(db, username="del_other", role="auditor")
        sid = uuid.uuid4()
        _msg(db, sid, "user", "别人的会话", other.id)
        db.commit()

        res = client.delete(f"/api/robot/sessions/{sid}")
        assert res.status_code == 404

        still = (
            db.query(RobotChatMessage)
            .filter(RobotChatMessage.session_id == sid, RobotChatMessage.user_id == other.id)
            .count()
        )
        assert still == 1
        assert user.id != other.id
