"""GET /api/robot/sessions 会话列表端点测试"""

import uuid
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app.core.database import get_db
from app.core.security import get_current_user
from app.main import app
from app.models.models import RobotChatMessage
from tests.conftest import seed_user


def _msg(db, session_id, role, content, user_id, created_at):
    m = RobotChatMessage(
        id=uuid.uuid4(), session_id=session_id, role=role,
        content=content, user_id=user_id, created_at=created_at,
    )
    db.add(m)
    return m


@pytest.fixture
def sessions_client(db):
    user = seed_user(db, username="sess_user", role="auditor", allowed_fund_codes=["000072"])
    mock = SimpleNamespace(
        id=user.id, username=user.username, display_name=user.display_name,
        role=user.role, is_active=True, allowed_fund_codes=user.allowed_fund_codes,
    )

    def _db():
        yield db

    app.dependency_overrides[get_db] = _db
    app.dependency_overrides[get_current_user] = lambda: mock
    with TestClient(app) as c:
        yield c, user
    app.dependency_overrides.clear()


class TestListChatSessions:
    def test_groups_and_orders_by_last_active(self, sessions_client, db):
        client, user = sessions_client
        base = datetime(2026, 7, 22, 10, 0)
        s1, s2 = uuid.uuid4(), uuid.uuid4()
        # s1 较早活跃，s2 较新
        _msg(db, s1, "user", "第一条会话的问题", user.id, base)
        _msg(db, s1, "assistant", "回答一", user.id, base + timedelta(minutes=1))
        _msg(db, s2, "user", "第二条会话的问题", user.id, base + timedelta(hours=2))
        db.commit()

        res = client.get("/api/robot/sessions")
        assert res.status_code == 200
        sessions = res.json()["sessions"]
        assert len(sessions) == 2
        assert sessions[0]["session_id"] == str(s2)  # 最后活跃在前
        assert sessions[1]["session_id"] == str(s1)
        assert sessions[1]["title"] == "第一条会话的问题"
        assert sessions[1]["message_count"] == 2
        assert sessions[0]["message_count"] == 1

    def test_title_truncated_at_40_chars(self, sessions_client, db):
        client, user = sessions_client
        sid = uuid.uuid4()
        _msg(db, sid, "user", "长" * 60, user.id, datetime(2026, 7, 22, 9, 0))
        db.commit()

        sessions = client.get("/api/robot/sessions").json()["sessions"]
        assert sessions[0]["title"] == "长" * 40

    def test_excludes_other_users(self, sessions_client, db):
        client, user = sessions_client
        other = seed_user(db, username="sess_other", role="auditor")
        _msg(db, uuid.uuid4(), "user", "别人的会话", other.id, datetime(2026, 7, 22, 12, 0))
        _msg(db, uuid.uuid4(), "user", "我的会话", user.id, datetime(2026, 7, 22, 11, 0))
        db.commit()

        sessions = client.get("/api/robot/sessions").json()["sessions"]
        assert len(sessions) == 1
        assert sessions[0]["title"] == "我的会话"

    def test_caps_at_20_sessions(self, sessions_client, db):
        client, user = sessions_client
        base = datetime(2026, 7, 1, 0, 0)
        for i in range(25):
            _msg(db, uuid.uuid4(), "user", f"问题{i}", user.id, base + timedelta(hours=i))
        db.commit()

        sessions = client.get("/api/robot/sessions").json()["sessions"]
        assert len(sessions) == 20
        assert sessions[0]["title"] == "问题24"  # 最新在前
