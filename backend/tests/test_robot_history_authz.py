import uuid
from types import SimpleNamespace

from app.core.database import get_db
from app.core.security import get_current_user
from app.main import app
from app.models.models import RobotChatMessage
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
