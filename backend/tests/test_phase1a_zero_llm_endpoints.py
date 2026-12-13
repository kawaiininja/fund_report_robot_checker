"""Phase 1a Task 3：零 LLM 端点统一 503 契约测试。

- LLM 专属端点（robot chat / channel-L 运行 / memory propose / reports extract /
  admin llm reset）在零 LLM 模式下一律返回 503 ZERO_LLM_MODE_ENABLED；
- 守卫先于副作用：不排队台账、不重置连接池、不触发提炼；
- issues 状态钩子与 memory_service.propose_from_issue() 在零 LLM 下不触 LLM；
- /api/health 暴露 llm_mode 字段。
"""

import uuid

import pytest
from fastapi.testclient import TestClient

from app.core import llm_client as llm_client_module
from app.core.config import settings
from app.main import app  # noqa: F401  确保异常处理器注册
from app.models.models import RobotChatMessage
from app.services import channel_l_runtime, memory_service
from tests.conftest import seed_fund, seed_issue, seed_report

ERROR_BODY = {
    "code": "ZERO_LLM_MODE_ENABLED",
    "message": "服务端已切换为纯规则模式，文字与智能对话审核请通过 HuaAnWork 平台执行",
}


@pytest.fixture()
def zero_llm_mode(monkeypatch):
    monkeypatch.setattr(settings, "SERVER_ZERO_LLM_MODE", True)
    return settings


def _seed_report(db, code: str = "040008"):
    fund = seed_fund(db, code=code, name=f"基金{code}")
    return seed_report(db, fund)


# ---- 端点 503 矩阵 ----


def test_robot_chat_returns_503(client: TestClient, zero_llm_mode):
    resp = client.post("/api/robot/chat", json={"message": "你好", "session_id": "zero-llm"})
    assert resp.status_code == 503
    assert resp.json() == ERROR_BODY


def test_channel_l_runs_returns_503_before_queued_ledger(
    client: TestClient, zero_llm_mode, db, monkeypatch
):
    report = _seed_report(db)
    started = {"called": False}

    async def fake_start_run(*args, **kwargs):
        started["called"] = True
        raise AssertionError("zero-LLM mode must not queue channel-L run")

    monkeypatch.setattr(channel_l_runtime, "start_run", fake_start_run)

    resp = client.post(
        "/api/channel-l/runs",
        json={"report_id": str(report.id), "slug": "filter-non-ufa-issues"},
    )
    assert resp.status_code == 503
    assert resp.json() == ERROR_BODY
    assert started["called"] is False


@pytest.mark.parametrize("with_messages", [False, True])
def test_memory_propose_chat_returns_503(
    client: TestClient, zero_llm_mode, db, monkeypatch, with_messages
):
    session_id = uuid.uuid4()
    if with_messages:
        db.add(RobotChatMessage(session_id=session_id, role="user", content="历史对话"))
        db.commit()

    distilled = {"n": 0}

    async def fake_distill(*args, **kwargs):
        distilled["n"] += 1
        raise AssertionError("zero-LLM mode must not distill")

    monkeypatch.setattr(memory_service, "_distill", fake_distill)

    resp = client.post("/api/memory/propose/chat", json={"session_id": str(session_id)})
    assert resp.status_code == 503
    assert resp.json() == ERROR_BODY
    assert distilled["n"] == 0


@pytest.mark.parametrize("api_key", ["", "sk-nonempty"])
def test_reports_extract_returns_503(
    client: TestClient, zero_llm_mode, db, monkeypatch, api_key
):
    monkeypatch.setattr(settings, "LLM_API_KEY", api_key)
    report = _seed_report(db)

    extracted = {"n": 0}

    async def fake_extract(*args, **kwargs):
        extracted["n"] += 1
        raise AssertionError("zero-LLM mode must not run LLM extraction")

    from app.services import extraction as extraction_module

    monkeypatch.setattr(extraction_module, "extract_structured_data", fake_extract)

    resp = client.post(f"/api/reports/{report.id}/extract")
    assert resp.status_code == 503
    assert resp.json() == ERROR_BODY
    assert extracted["n"] == 0


def test_admin_reset_llm_returns_503_before_pool_reset(
    client: TestClient, zero_llm_mode, monkeypatch
):
    reset_calls = {"n": 0}

    async def fake_reset():
        reset_calls["n"] += 1
        raise AssertionError("zero-LLM mode must not reset LLM clients")

    monkeypatch.setattr(llm_client_module, "reset_llm_clients", fake_reset)

    resp = client.post("/api/admin/llm/reset")
    assert resp.status_code == 503
    assert resp.json() == ERROR_BODY
    assert reset_calls["n"] == 0


# ---- issues 钩子与 memory_service 入口 ----


def test_issue_status_hook_skips_memory_llm(
    client: TestClient, zero_llm_mode, db, monkeypatch
):
    report = _seed_report(db)
    issue = seed_issue(db, report, status="已确认")

    triggered = {"n": 0}

    async def fake_propose(issue_id):
        triggered["n"] += 1

    monkeypatch.setattr(memory_service, "propose_from_issue", fake_propose)

    resp = client.patch(f"/api/issues/{issue.id}/status", json={"status": "已修订"})
    assert resp.status_code == 200
    # 再发一次请求，让事件循环有机会调度任何潜在后台任务
    client.get("/api/health")
    assert triggered["n"] == 0


async def test_propose_from_issue_returns_without_llm(zero_llm_mode, db, monkeypatch):
    report = _seed_report(db)
    issue = seed_issue(db, report, status="已修订")

    distilled = {"n": 0}

    async def fake_distill(*args, **kwargs):
        distilled["n"] += 1
        raise AssertionError("zero-LLM mode must not distill")

    monkeypatch.setattr(memory_service, "_distill", fake_distill)

    await memory_service.propose_from_issue(str(issue.id))
    assert distilled["n"] == 0


# ---- /api/health llm_mode ----


def test_health_reports_zero_llm_mode(client: TestClient, zero_llm_mode):
    resp = client.get("/api/health")
    assert resp.status_code == 200
    assert resp.json()["llm_mode"] == "zero_llm"


def test_health_reports_standard_mode(client: TestClient, monkeypatch):
    monkeypatch.setattr(settings, "SERVER_ZERO_LLM_MODE", False)
    resp = client.get("/api/health")
    assert resp.status_code == 200
    assert resp.json()["llm_mode"] == "standard"


# ---- LLM 客户端硬熔断（异常层级 + 工厂/方法入口） ----


def test_zero_llm_exception_is_runtime_error_not_llm_client_error(zero_llm_mode):
    from app.core.llm_client import (
        LLMClientError,
        ZeroLlmModeEnabled,
        assert_llm_mode_allowed,
    )

    assert issubclass(ZeroLlmModeEnabled, RuntimeError)
    assert not issubclass(ZeroLlmModeEnabled, LLMClientError)
    with pytest.raises(ZeroLlmModeEnabled):
        assert_llm_mode_allowed()


async def test_llm_client_factories_and_methods_raise_zero_llm(zero_llm_mode):
    from app.core.llm_client import (
        LLMClient,
        ZeroLlmModeEnabled,
        get_audit_client,
        get_chat_client,
        get_llm_client,
    )

    for factory in (get_audit_client, get_chat_client, get_llm_client):
        with pytest.raises(ZeroLlmModeEnabled):
            factory()

    client = LLMClient()
    with pytest.raises(ZeroLlmModeEnabled):
        await client.chat([{"role": "user", "content": "ping"}])
    stream = client.chat_stream([{"role": "user", "content": "ping"}])
    with pytest.raises(ZeroLlmModeEnabled):
        await anext(stream)
