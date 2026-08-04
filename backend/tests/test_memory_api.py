"""memory 路由测试"""
from contextlib import contextmanager
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.database import get_db
from app.core.security import get_current_user
from app.main import app
from app.services import memory_service
from tests.conftest import seed_user


@pytest.fixture()
def mem_root(tmp_path, monkeypatch):
    monkeypatch.setattr(Settings, "repo_root", property(lambda self: tmp_path))
    memory_service.invalidate_memory_cache()
    yield tmp_path
    memory_service.invalidate_memory_cache()


class TestMemoryApi:
    def test_list_by_state(self, client: TestClient, mem_root):
        memory_service.write_memory("pending", title="待确认记忆", tags=[], scopes=[], content="c", source={"type": "manual", "ref": ""})
        memory_service.write_memory("confirmed", title="已生效记忆", tags=[], scopes=[], content="c", source={"type": "manual", "ref": ""})
        resp = client.get("/api/memory", params={"state": "pending"})
        assert resp.status_code == 200
        assert resp.json()["total"] == 1
        assert resp.json()["items"][0]["title"] == "待确认记忆"

    def test_create_and_confirm_flow(self, client: TestClient, mem_root):
        resp = client.post("/api/memory", json={"title": "手动记忆", "tags": ["a"], "scopes": ["chat"], "content": "正文"})
        assert resp.status_code == 200
        name = resp.json()["name"]
        detail = client.get(f"/api/memory/{name}").json()
        assert detail["state"] == "confirmed"
        assert detail["confirmed_by"]  # conftest 默认 admin 用户
        # 归档 → 删除
        assert client.post(f"/api/memory/{name}/archive").status_code == 200
        assert client.delete(f"/api/memory/{name}").status_code == 200
        assert client.get(f"/api/memory/{name}").status_code == 404

    def test_propose_chat_409_and_502(self, client: TestClient, mem_root, monkeypatch):
        async def _in_flight(session_id):
            raise memory_service.ProposeInFlight(session_id)
        monkeypatch.setattr(memory_service, "propose_from_chat", _in_flight)
        resp = client.post("/api/memory/propose/chat", json={"session_id": "s1"})
        assert resp.status_code == 409

        from app.core.llm_client import LLMClientError
        async def _llm_fail(session_id):
            raise LLMClientError("boom")
        monkeypatch.setattr(memory_service, "propose_from_chat", _llm_fail)
        resp = client.post("/api/memory/propose/chat", json={"session_id": "s1"})
        assert resp.status_code == 502

    def test_propose_chat_success(self, client: TestClient, mem_root, monkeypatch):
        async def _ok(session_id):
            return "2026-08-04-x.md"
        monkeypatch.setattr(memory_service, "propose_from_chat", _ok)
        resp = client.post("/api/memory/propose/chat", json={"session_id": "s1"})
        assert resp.status_code == 200
        assert resp.json() == {"proposed": True, "name": "2026-08-04-x.md"}


@contextmanager
def _client_as(db: Session, username: str, role: str):
    real_user = seed_user(db, username=username, role=role)

    def _override_get_db():
        try:
            yield db
        finally:
            pass

    mock_user = SimpleNamespace(
        id=real_user.id,
        username=real_user.username,
        display_name=real_user.display_name,
        role=real_user.role,
        is_active=True,
        allowed_fund_codes=getattr(real_user, "allowed_fund_codes", None),
    )
    app.dependency_overrides[get_db] = _override_get_db
    app.dependency_overrides[get_current_user] = lambda: mock_user
    with TestClient(app, raise_server_exceptions=True) as c:
        yield c
    app.dependency_overrides.clear()


class TestMemoryRbac:
    def test_reviewer_create_memory_is_forbidden(self, db: Session, mem_root):
        with _client_as(db, "reviewer_mem", "reviewer") as client:
            resp = client.post(
                "/api/memory",
                json={"title": "越权记忆", "tags": [], "scopes": ["chat"], "content": "正文"},
            )
            assert resp.status_code == 403


class TestIssueHook:
    def _make_issue(self, db):
        import uuid as _u
        from datetime import date
        from app.models.models import Fund, Report, AuditIssue
        fund = Fund(code="F001", name="测试基金")
        db.add(fund)
        db.flush()
        report = Report(fund_id=fund.id, report_type="quarterly", period_end=date(2026, 6, 30))
        db.add(report)
        db.flush()
        issue = AuditIssue(report_id=report.id, severity="warning", title="口径不一致",
                           description="d", status="待处理")
        db.add(issue)
        db.commit()
        return issue

    def test_revised_status_triggers_propose(self, client: TestClient, db, mem_root, monkeypatch):
        calls = []
        def fake_propose(issue_id):
            calls.append(issue_id)
            import asyncio
            return asyncio.sleep(0)
        monkeypatch.setattr(memory_service, "propose_from_issue", fake_propose)
        issue = self._make_issue(db)
        # 待处理 → 已确认 → 已修订
        assert client.patch(f"/api/issues/{issue.id}/status", json={"status": "已确认"}).status_code == 200
        assert calls == []  # 已确认不触发
        assert client.patch(f"/api/issues/{issue.id}/status", json={"status": "已修订"}).status_code == 200
        assert calls == [str(issue.id)]

    def test_closed_status_triggers_propose(self, client: TestClient, db, mem_root, monkeypatch):
        calls = []
        def fake_propose(issue_id):
            calls.append(issue_id)
            import asyncio
            return asyncio.sleep(0)
        monkeypatch.setattr(memory_service, "propose_from_issue", fake_propose)
        issue = self._make_issue(db)
        # 待处理 → 已确认 → 已关闭
        assert client.patch(f"/api/issues/{issue.id}/status", json={"status": "已确认"}).status_code == 200
        assert calls == []  # 已确认不触发
        assert client.patch(f"/api/issues/{issue.id}/status", json={"status": "已关闭"}).status_code == 200
        assert calls == [str(issue.id)]
