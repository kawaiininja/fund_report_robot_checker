"""Phase 1b Task 6：无状态 Streamable HTTP MCP 与 Scope 裁剪协议一致性测试。

覆盖：`initialize` / `notifications/initialized`（202 空体）/ `ping` /
`tools/list` / `tools/call`；`-32700` Parse error（HTTP 200）/ `-32600` /
`-32601` / `FORBIDDEN_SCOPE` / `INVALID_PARAMS`；`tools/list` 与 `tools/call`
共用实时 `effective_scopes(user, api_key)` 交集；14 工具注册表与闭合 Schema；
业务异常脱敏为 `isError=true`；24,576 B 工具文本上限；handler 经模块属性
直调服务层（非 loopback HTTP），`trigger_audit` / `upload_and_audit` 直接在
事件循环执行。
"""

import asyncio
import base64
import inspect
import json
import uuid
from unittest.mock import AsyncMock

from app.core.llm_client import ZeroLlmModeEnabled
from app.models.models import AuditIssue, AuditLog, AuditSession
from app.schemas.integration import ExternalIssuesWriteRequest
from app.services import (
    audit_pipeline,
    integration_idempotency,
    integration_service,
    mcp_tools,
    memory_service,
)
from app.services.mcp_tools import TOOL_REGISTRY
from tests.conftest import seed_fund, seed_report

MCP_URL = "/mcp"

EXPECTED_TOOLS = {
    "get_integration_health": "metrics:read",
    "upload_and_audit": "reports:audit",
    "trigger_audit": "reports:audit",
    "get_audit_status": "reports:read",
    "list_reports": "reports:read",
    "get_report_summary": "reports:read",
    "get_sections_toc": "reports:read",
    "get_sections_text": "reports:read",
    "query_audit_issues": "reports:read",
    "get_ufa_summary": "reports:read",
    "get_evidence_pack": "evidence:read",
    "write_external_issues": "issues:write_external",
    "get_daily_brief": "metrics:read",
    "export_confirmed_memory": "memory:read",
}

REPORTS_READ_TOOLS = {
    "get_audit_status",
    "list_reports",
    "get_report_summary",
    "get_sections_toc",
    "get_sections_text",
    "query_audit_issues",
    "get_ufa_summary",
}

SECTION_TEXT = "本基金力争为投资者实现稳健收溢的目标，过往业绩不预示未来表现。"
QUOTE = "本基金力争为投资者实现稳健收溢的目标"


def rpc(client, raw_key, method, params=None, request_id=1):
    return client.post("/mcp", headers={"Authorization": f"Bearer {raw_key}"}, json={
        "jsonrpc": "2.0", "id": request_id, "method": method, "params": params or {},
    })


def _parse_tool_text(response):
    """tools/call 成功/业务错误结果的 content[0].text 紧凑 JSON。"""
    result = response.json()["result"]
    assert result["content"][0]["type"] == "text"
    return json.loads(result["content"][0]["text"])


def test_initialize_list_and_scope_rejection(api_key_client, read_only_key, monkeypatch):
    initialized = rpc(api_key_client, read_only_key, "initialize", {"protocolVersion": "2024-11-05"})
    assert initialized.status_code == 200
    assert initialized.json()["result"]["protocolVersion"] == "2024-11-05"
    assert initialized.json()["result"]["capabilities"] == {"tools": {}}

    tools = rpc(api_key_client, read_only_key, "tools/list").json()["result"]["tools"]
    names = {tool["name"] for tool in tools}
    assert "get_report_summary" in names
    assert "write_external_issues" not in names
    denied = rpc(api_key_client, read_only_key, "tools/call", {
        "name": "write_external_issues", "arguments": {"report_id": "r1", "issues": []},
    })
    assert denied.json()["error"]["code"] == -32602
    assert denied.json()["error"]["data"]["code"] == "FORBIDDEN_SCOPE"

    notification = api_key_client.post("/mcp", headers={"Authorization": f"Bearer {read_only_key}"}, json={
        "jsonrpc": "2.0", "method": "notifications/initialized",
    })
    assert notification.status_code == 202
    assert notification.content == b""


def test_tools_list_and_call_both_use_effective_scopes(db, api_key_client):
    api_key_client.user.role = "fund_accountant"  # level 1；Key JSON 仍有 memory:read
    db.commit()
    tools = rpc(api_key_client, api_key_client.raw_key, "tools/list").json()["result"]["tools"]
    assert "export_confirmed_memory" not in {tool["name"] for tool in tools}

    denied = rpc(api_key_client, api_key_client.raw_key, "tools/call", {
        "name": "export_confirmed_memory", "arguments": {},
    })
    assert denied.json()["error"]["code"] == -32602
    assert denied.json()["error"]["data"]["code"] == "FORBIDDEN_SCOPE"


def test_tool_schemas_require_report_id_and_toc_reaches_handler(
    api_key_client, monkeypatch,
):
    for name in ("write_external_issues", "trigger_audit", "get_sections_toc"):
        assert "report_id" in TOOL_REGISTRY[name].input_schema["required"]

    spy = AsyncMock(return_value={"items": [], "total": 0, "next_cursor": None, "truncated": False})
    monkeypatch.setattr(integration_service, "get_sections", spy)
    called = rpc(api_key_client, api_key_client.raw_key, "tools/call", {
        "name": "get_sections_toc", "arguments": {"report_id": str(uuid.uuid4())},
    })
    assert "error" not in called.json()
    spy.assert_awaited_once()

    missing = rpc(api_key_client, api_key_client.raw_key, "tools/call", {
        "name": "get_sections_toc", "arguments": {},
    })
    assert missing.json()["error"]["code"] == -32602
    assert spy.await_count == 1


# ---------------------------------------------------------------------------
# 协议握手、通知与 JSON-RPC 错误码
# ---------------------------------------------------------------------------


def test_initialize_returns_server_info(api_key_client):
    initialized = rpc(api_key_client, api_key_client.raw_key, "initialize", {
        "protocolVersion": "2024-11-05", "capabilities": {}, "clientInfo": {"name": "t", "version": "1"},
    })
    assert initialized.status_code == 200
    assert initialized.json() == {
        "jsonrpc": "2.0",
        "id": 1,
        "result": {
            "protocolVersion": "2024-11-05",
            "capabilities": {"tools": {}},
            "serverInfo": {"name": "fund-report-integration", "version": "1.0.0"},
        },
    }


def test_ping_returns_empty_result(api_key_client):
    resp = rpc(api_key_client, api_key_client.raw_key, "ping", request_id=7)
    assert resp.status_code == 200
    assert resp.json() == {"jsonrpc": "2.0", "id": 7, "result": {}}


def test_malformed_json_returns_parse_error_with_http_200(api_key_client):
    resp = api_key_client.post(
        MCP_URL, content=b"{not-valid-json",
        headers={"Content-Type": "application/json"},
    )
    assert resp.status_code == 200
    assert resp.json() == {
        "jsonrpc": "2.0",
        "id": None,
        "error": {"code": -32700, "message": "Parse error"},
    }

    empty = api_key_client.post(MCP_URL, content=b"", headers={"Content-Type": "application/json"})
    assert empty.status_code == 200
    assert empty.json()["error"]["code"] == -32700


def test_batch_array_and_missing_method_return_invalid_request(api_key_client):
    batch = api_key_client.post(MCP_URL, json=[{"jsonrpc": "2.0", "id": 1, "method": "ping"}])
    assert batch.status_code == 200
    assert batch.json()["error"]["code"] == -32600
    assert batch.json()["id"] is None

    missing = api_key_client.post(MCP_URL, json={"jsonrpc": "2.0", "id": 2})
    assert missing.status_code == 200
    assert missing.json()["error"]["code"] == -32600
    assert missing.json()["id"] == 2

    bad_type = api_key_client.post(MCP_URL, json={"jsonrpc": "2.0", "id": 3, "method": 42})
    assert bad_type.json()["error"]["code"] == -32600

    wrong_version = api_key_client.post(MCP_URL, json={"jsonrpc": "1.0", "id": 4, "method": "ping"})
    assert wrong_version.json()["error"]["code"] == -32600


def test_unknown_method_and_resources_list_return_method_not_found(api_key_client):
    unknown = rpc(api_key_client, api_key_client.raw_key, "bogus/method")
    assert unknown.status_code == 200
    assert unknown.json()["error"]["code"] == -32601

    resources = rpc(api_key_client, api_key_client.raw_key, "resources/list")
    assert resources.status_code == 200
    assert resources.json()["error"]["code"] == -32601

    prompts = rpc(api_key_client, api_key_client.raw_key, "prompts/list")
    assert prompts.json()["error"]["code"] == -32601


def test_mcp_is_mounted_only_at_root_with_integration_auth_envelope(
    db, unauthenticated_client,
):
    unauthenticated = unauthenticated_client.post(
        MCP_URL, json={"jsonrpc": "2.0", "id": 1, "method": "ping"},
    )
    assert unauthenticated.status_code == 401
    assert unauthenticated.json() == {
        "ok": False, "code": "NOT_AUTHENTICATED", "error": "缺少认证凭据",
    }
    assert unauthenticated.headers.get("www-authenticate") == "Bearer"

    invalid_key = unauthenticated_client.post(
        MCP_URL,
        headers={"Authorization": "Bearer haw_ak_not-a-real-key"},
        json={"jsonrpc": "2.0", "id": 1, "method": "ping"},
    )
    assert invalid_key.status_code == 401
    assert invalid_key.json()["ok"] is False
    assert invalid_key.json()["code"] == "INVALID_API_KEY"

    api_prefixed = unauthenticated_client.post(
        "/api/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "ping"},
    )
    assert api_prefixed.status_code == 404


def test_mcp_inactive_user_and_rate_limit_use_integration_envelope(
    db, unauthenticated_client, monkeypatch,
):
    from datetime import datetime, timedelta, timezone

    from app.models.models import IntegrationApiKey
    from app.services import api_key_service
    from app.services.api_key_service import generate_api_key
    from tests.conftest import seed_user
    from tests.test_phase1a_api_keys import FakeRedis

    user = seed_user(db, username="mcp-auth-envelope", role="reviewer")
    raw_key, prefix, digest = generate_api_key()
    key = IntegrationApiKey(
        user_id=user.id,
        name="MCP 鉴权包络",
        key_prefix=prefix,
        key_hash=digest,
        scopes=["reports:read"],
        expires_at=datetime.now(timezone.utc) + timedelta(days=30),
        created_by=user.id,
    )
    db.add(key)
    db.commit()
    headers = {"Authorization": f"Bearer {raw_key}"}
    ping_body = {"jsonrpc": "2.0", "id": 1, "method": "ping"}

    user.is_active = False
    db.commit()
    inactive = unauthenticated_client.post(MCP_URL, headers=headers, json=ping_body)
    assert inactive.status_code == 403
    assert inactive.json() == {"ok": False, "code": "USER_INACTIVE", "error": "账号已停用"}

    user.is_active = True
    db.commit()
    fake_redis = FakeRedis()
    monkeypatch.setattr("app.core.redis_client.get_redis", lambda: fake_redis)
    monkeypatch.setattr(api_key_service, "INTEGRATION_RATE_LIMIT_MAX", 1)
    first = unauthenticated_client.post(MCP_URL, headers=headers, json=ping_body)
    assert first.status_code == 200
    assert first.json()["result"] == {}
    limited = unauthenticated_client.post(MCP_URL, headers=headers, json=ping_body)
    assert limited.status_code == 429
    body = limited.json()
    assert body["ok"] is False
    assert body["code"] == "RATE_LIMITED"
    assert body["error"].startswith("请求过于频繁")
    assert limited.headers.get("retry-after")


# ---------------------------------------------------------------------------
# 工具注册表、Schema 与 Scope 裁剪
# ---------------------------------------------------------------------------


def test_registry_has_exactly_fourteen_tools_with_closed_schemas(api_key_client):
    assert set(TOOL_REGISTRY) == set(EXPECTED_TOOLS)
    assert len(TOOL_REGISTRY) == 14
    assert {name: spec.required_scope for name, spec in TOOL_REGISTRY.items()} == EXPECTED_TOOLS
    for spec in TOOL_REGISTRY.values():
        schema = spec.input_schema
        assert schema["type"] == "object"
        assert schema["additionalProperties"] is False
        assert isinstance(schema["properties"], dict)
        assert spec.description
        assert isinstance(spec.handler, type(spec.handler)) and callable(spec.handler)

    for name in (
        "get_integration_health", "trigger_audit", "upload_and_audit",
        "get_sections_toc", "get_sections_text", "export_confirmed_memory",
    ):
        assert inspect.iscoroutinefunction(TOOL_REGISTRY[name].handler), name

    tools = rpc(api_key_client, api_key_client.raw_key, "tools/list").json()["result"]["tools"]
    assert [tool["name"] for tool in tools] == list(TOOL_REGISTRY)
    for tool in tools:
        spec = TOOL_REGISTRY[tool["name"]]
        assert tool["description"] == spec.description
        assert tool["inputSchema"] == spec.input_schema


def test_write_external_issues_and_transfer_schemas_match_http_contract():
    write_schema = TOOL_REGISTRY["write_external_issues"].input_schema
    assert set(write_schema["properties"]) >= {
        "report_id", "issue_source", "sync_mode",
        "scanned_section_ids", "agent_run_ref", "issues",
    }
    assert set(write_schema["required"]) == {"report_id", "issue_source"}

    trigger_schema = TOOL_REGISTRY["trigger_audit"].input_schema
    assert set(trigger_schema["properties"]) == {"report_id", "force_rerun"}
    assert trigger_schema["required"] == ["report_id"]

    upload_schema = TOOL_REGISTRY["upload_and_audit"].input_schema
    assert set(upload_schema["properties"]) == {
        "filename", "content_base64", "fund_code",
        "report_type", "period_end", "idempotency_key",
    }
    assert set(upload_schema["required"]) == {"filename", "content_base64"}
    assert "file_path" not in upload_schema["properties"]

    text_schema = TOOL_REGISTRY["get_sections_text"].input_schema
    assert "report_id" in text_schema["required"]
    assert text_schema["properties"]["section_ids"]["minItems"] == 1
    assert "next_offset" in TOOL_REGISTRY["get_sections_text"].description


def test_read_only_key_lists_only_reports_read_tools(api_key_client, read_only_key):
    tools = rpc(api_key_client, read_only_key, "tools/list").json()["result"]["tools"]
    assert {tool["name"] for tool in tools} == REPORTS_READ_TOOLS


def test_tools_call_schema_validation_errors_are_invalid_params(api_key_client, monkeypatch):
    spy = AsyncMock(return_value={})
    monkeypatch.setattr(integration_service, "get_sections", spy)

    unknown = rpc(api_key_client, api_key_client.raw_key, "tools/call", {
        "name": "not_a_tool", "arguments": {},
    })
    assert unknown.json()["error"]["code"] == -32602

    extra = rpc(api_key_client, api_key_client.raw_key, "tools/call", {
        "name": "get_sections_toc", "arguments": {"report_id": "r1", "bogus": 1},
    })
    assert extra.json()["error"]["code"] == -32602
    assert extra.json()["error"]["data"]["code"] == "INVALID_PARAMS"

    missing_args_name = rpc(api_key_client, api_key_client.raw_key, "tools/call", {})
    assert missing_args_name.json()["error"]["data"]["code"] == "INVALID_PARAMS"

    non_dict_arguments = rpc(api_key_client, api_key_client.raw_key, "tools/call", {
        "name": "get_sections_toc", "arguments": ["r1"],
    })
    assert non_dict_arguments.json()["error"]["data"]["code"] == "INVALID_PARAMS"

    missing_source = rpc(api_key_client, api_key_client.raw_key, "tools/call", {
        "name": "write_external_issues", "arguments": {"report_id": "r1"},
    })
    assert missing_source.json()["error"]["data"]["code"] == "INVALID_PARAMS"

    assert spy.await_count == 0


def test_sections_text_passes_section_ids_and_offset_through(
    api_key_client, monkeypatch,
):
    spy = AsyncMock(return_value={
        "mode": "content",
        "offset_encoding": "unicode_codepoint",
        "items": [],
        "next_offset": None,
        "truncated": False,
    })
    monkeypatch.setattr(integration_service, "get_sections", spy)
    report_id = str(uuid.uuid4())

    called = rpc(api_key_client, api_key_client.raw_key, "tools/call", {
        "name": "get_sections_text",
        "arguments": {"report_id": report_id, "section_ids": ["sec_1"], "offset": 120},
    })
    body = called.json()
    assert "error" not in body
    assert body["result"].get("isError") is not True
    spy.assert_awaited_once()
    args, kwargs = spy.call_args
    assert args[2] == report_id
    assert kwargs == {"mode": "content", "section_ids": ["sec_1"], "offset": 120}

    empty_ids = rpc(api_key_client, api_key_client.raw_key, "tools/call", {
        "name": "get_sections_text",
        "arguments": {"report_id": report_id, "section_ids": []},
    })
    assert empty_ids.json()["error"]["code"] == -32602
    assert empty_ids.json()["error"]["data"]["code"] == "INVALID_PARAMS"

    negative_offset = rpc(api_key_client, api_key_client.raw_key, "tools/call", {
        "name": "get_sections_text",
        "arguments": {"report_id": report_id, "offset": -1},
    })
    assert negative_offset.json()["error"]["data"]["code"] == "INVALID_PARAMS"

    bad_item = rpc(api_key_client, api_key_client.raw_key, "tools/call", {
        "name": "get_sections_text",
        "arguments": {"report_id": report_id, "section_ids": [1]},
    })
    assert bad_item.json()["error"]["data"]["code"] == "INVALID_PARAMS"
    assert spy.await_count == 1


# ---------------------------------------------------------------------------
# 实际 handler 经服务层执行（非 loopback HTTP）与正文分页
# ---------------------------------------------------------------------------


def test_get_sections_toc_runs_in_process_without_loopback_http(
    db, api_key_client, monkeypatch,
):
    import httpx

    async def _forbid_send(self, *args, **kwargs):
        raise AssertionError("MCP 工具不得经 loopback HTTP 调用")

    monkeypatch.setattr(httpx.AsyncClient, "send", _forbid_send)
    fund = seed_fund(db, code="040008")
    report = seed_report(db, fund, report_type="年报")
    report.parsed_structure = {"sections": [{
        "id": "sec_1", "title": "管理人报告", "level": 1, "full_text": SECTION_TEXT,
    }]}
    db.commit()

    called = rpc(api_key_client, api_key_client.raw_key, "tools/call", {
        "name": "get_sections_toc", "arguments": {"report_id": str(report.id)},
    })
    assert called.status_code == 200
    result = called.json()["result"]
    assert set(result) == {"content"}
    payload = _parse_tool_text(called)
    assert [item["section_id"] for item in payload["items"]] == ["sec_1"]
    assert payload["items"][0]["content_hint"] == "text"


def test_get_sections_text_paginates_with_next_offset_through_mcp(db, api_key_client):
    fund = seed_fund(db, code="040008")
    report = seed_report(db, fund, report_type="年报")
    full_text = "本基金力争稳健收益。" * 4000
    report.parsed_structure = {"sections": [{
        "id": "sec_1", "title": "管理人报告", "level": 1, "full_text": full_text,
    }]}
    db.commit()

    collected: list[str] = []
    offset = 0
    for _ in range(32):
        called = rpc(api_key_client, api_key_client.raw_key, "tools/call", {
            "name": "get_sections_text",
            "arguments": {"report_id": str(report.id), "offset": offset},
        })
        assert called.status_code == 200
        result = called.json()["result"]
        assert result.get("isError") is not True
        text = result["content"][0]["text"]
        assert len(text.encode("utf-8")) <= 24_576
        page = json.loads(text)
        assert page["offset_encoding"] == "unicode_codepoint"
        collected.extend(item["text"] for item in page["items"])
        if page["next_offset"] is None:
            break
        assert page["next_offset"] > offset
        offset = page["next_offset"]
    else:
        raise AssertionError("正文分页未在 32 页内读完")
    assert "".join(collected) == full_text


def test_get_integration_health_and_list_reports_through_mcp(db, api_key_client):
    fund = seed_fund(db, code="040008")
    report = seed_report(db, fund, report_type="年报")
    db.commit()

    health = rpc(api_key_client, api_key_client.raw_key, "tools/call", {
        "name": "get_integration_health", "arguments": {},
    })
    health_payload = _parse_tool_text(health)
    assert "llm_mode" in health_payload
    assert "ufa_rules_count" in health_payload

    listed = rpc(api_key_client, api_key_client.raw_key, "tools/call", {
        "name": "list_reports", "arguments": {"fund_code": "040008", "limit": 5},
    })
    listed_payload = _parse_tool_text(listed)
    assert [item["report_id"] for item in listed_payload["items"]] == [str(report.id)]
    assert listed_payload["total"] == 1


# ---------------------------------------------------------------------------
# 业务异常脱敏为 isError=true（绝不逃逸成 HTTP 4xx/5xx）
# ---------------------------------------------------------------------------


def test_tool_business_errors_become_iserror_results(db, api_key_client):
    fund = seed_fund(db, code="040008")
    report = seed_report(db, fund)

    not_found = rpc(api_key_client, api_key_client.raw_key, "tools/call", {
        "name": "get_report_summary", "arguments": {"report_id": str(uuid.uuid4())},
    })
    assert not_found.status_code == 200
    assert "error" not in not_found.json()
    assert not_found.json()["result"]["isError"] is True
    assert _parse_tool_text(not_found) == {
        "ok": False, "code": "REPORT_NOT_FOUND", "error": "报告不存在",
    }

    api_key_client.user.role = "fund_accountant"
    api_key_client.user.allowed_fund_codes = ["999999"]
    db.commit()
    forbidden = rpc(api_key_client, api_key_client.raw_key, "tools/call", {
        "name": "get_report_summary", "arguments": {"report_id": str(report.id)},
    })
    assert forbidden.status_code == 200
    assert "error" not in forbidden.json()
    assert forbidden.json()["result"]["isError"] is True
    assert _parse_tool_text(forbidden)["code"] == "FORBIDDEN_FUND"
    assert "full_text" not in forbidden.text


def test_trigger_audit_business_conflicts_are_iserror(db, api_key_client, monkeypatch):
    scheduled = []
    monkeypatch.setattr(
        audit_pipeline, "schedule_audit_pipeline",
        lambda **kwargs: scheduled.append(kwargs),
    )
    fund = seed_fund(db, code="040008")
    report = seed_report(db, fund, status="审核中")

    conflict = rpc(api_key_client, api_key_client.raw_key, "tools/call", {
        "name": "trigger_audit", "arguments": {"report_id": str(report.id)},
    })
    assert conflict.status_code == 200
    assert "error" not in conflict.json()
    assert conflict.json()["result"]["isError"] is True
    assert _parse_tool_text(conflict) == {
        "ok": False, "code": "AUDIT_IN_PROGRESS", "error": "审核正在进行中",
    }
    assert scheduled == []

    api_key_client.user.role = "reviewer"
    report.status = "待审核"
    db.commit()
    force = rpc(api_key_client, api_key_client.raw_key, "tools/call", {
        "name": "trigger_audit",
        "arguments": {"report_id": str(report.id), "force_rerun": True},
    })
    assert force.status_code == 200
    assert force.json()["result"]["isError"] is True
    assert _parse_tool_text(force)["code"] == "FORCE_RERUN_FORBIDDEN"
    assert scheduled == []


def test_write_external_issues_conflict_is_iserror(db, api_key_client, monkeypatch):
    fake = type("FakeRedis", (), {"set": lambda *args, **kwargs: None})()
    monkeypatch.setattr("app.services.external_issue_writer.get_redis", lambda: fake)
    fund = seed_fund(db, code="040008")
    report = seed_report(db, fund, report_type="年报")
    report.parsed_structure = {"sections": [{
        "id": "sec_1", "title": "管理人报告", "level": 1, "full_text": SECTION_TEXT,
    }]}
    db.commit()

    resp = rpc(api_key_client, api_key_client.raw_key, "tools/call", {
        "name": "write_external_issues",
        "arguments": {
            "report_id": str(report.id),
            "issue_source": "huaanwork_compliance",
            "issues": [],
        },
    })
    assert resp.status_code == 200
    assert "error" not in resp.json()
    assert resp.json()["result"]["isError"] is True
    assert _parse_tool_text(resp) == {
        "ok": False, "code": "CONCURRENT_WRITE", "error": "相同报告与来源正在回写，请稍后重试",
    }


def test_service_exceptions_are_sanitized_to_iserror(api_key_client, monkeypatch):
    def _zero_llm(*args, **kwargs):
        raise ZeroLlmModeEnabled("secret-token-leak / SELECT * FROM integration_api_keys")

    monkeypatch.setattr(integration_service, "get_ufa_summary", _zero_llm)
    zero = rpc(api_key_client, api_key_client.raw_key, "tools/call", {
        "name": "get_ufa_summary", "arguments": {"report_id": str(uuid.uuid4())},
    })
    assert zero.status_code == 200
    assert zero.json()["result"]["isError"] is True
    assert _parse_tool_text(zero) == {
        "ok": False,
        "code": "ZERO_LLM_MODE_ENABLED",
        "error": "服务端已切换为纯规则模式，文字与智能对话审核请通过 HuaAnWork 平台执行",
    }
    assert "secret-token-leak" not in zero.text
    assert "SELECT" not in zero.text

    def _validation_error(*args, **kwargs):
        ExternalIssuesWriteRequest(issue_source="bogus-secret-source")

    monkeypatch.setattr(integration_service, "get_daily_brief", _validation_error)
    invalid = rpc(api_key_client, api_key_client.raw_key, "tools/call", {
        "name": "get_daily_brief", "arguments": {},
    })
    assert invalid.status_code == 200
    assert invalid.json()["result"]["isError"] is True
    assert _parse_tool_text(invalid) == {
        "ok": False, "code": "INVALID_PARAMS", "error": "参数校验失败",
    }
    assert "bogus-secret-source" not in invalid.text

    cursor = rpc(api_key_client, api_key_client.raw_key, "tools/call", {
        "name": "list_reports", "arguments": {"cursor": "not-a-cursor"},
    })
    assert cursor.status_code == 200
    assert cursor.json()["result"]["isError"] is True
    assert _parse_tool_text(cursor) == {
        "ok": False, "code": "INVALID_CURSOR", "error": "分页游标无效",
    }


def test_tool_text_is_gated_at_24576_bytes(api_key_client, monkeypatch):
    at_limit = {
        "items": [{"text": "a" * 24_000}],
        "total": 1,
        "next_cursor": None,
        "truncated": False,
    }
    assert integration_service.mcp_text_size(at_limit) <= 24_576
    monkeypatch.setattr(
        integration_service, "get_sections", AsyncMock(return_value=at_limit),
    )
    ok = rpc(api_key_client, api_key_client.raw_key, "tools/call", {
        "name": "get_sections_toc", "arguments": {"report_id": str(uuid.uuid4())},
    })
    result = ok.json()["result"]
    assert result.get("isError") is not True
    text = result["content"][0]["text"]
    assert len(text.encode("utf-8")) <= 24_576
    assert json.loads(text) == at_limit

    over = {
        "items": [{"text": "汉" * 9_000}],
        "total": 1,
        "next_cursor": None,
        "truncated": False,
    }
    assert integration_service.mcp_text_size(over) > 24_576
    monkeypatch.setattr(
        integration_service, "get_sections", AsyncMock(return_value=over),
    )
    too_big = rpc(api_key_client, api_key_client.raw_key, "tools/call", {
        "name": "get_sections_toc", "arguments": {"report_id": str(uuid.uuid4())},
    })
    assert too_big.status_code == 200
    assert too_big.json()["result"]["isError"] is True
    assert _parse_tool_text(too_big) == {
        "ok": False, "code": "RESPONSE_TOO_LARGE", "error": "工具结果超过 24,576 字节上限",
    }
    assert "汉" * 100 not in too_big.text


# ---------------------------------------------------------------------------
# 上传、重跑、回写与记忆导出 handler
# ---------------------------------------------------------------------------


def test_upload_and_audit_tool_decodes_base64_and_delegates_stream(
    api_key_client, monkeypatch,
):
    spy = AsyncMock(return_value={
        "report_id": "r1", "task_id": "t1", "state": "待提取",
        "workbench_url": None, "idempotency_persisted": False,
    })
    monkeypatch.setattr(integration_service, "upload_and_audit_stream", spy)
    content = b"%PDF-1.4 test report body"

    called = rpc(api_key_client, api_key_client.raw_key, "tools/call", {
        "name": "upload_and_audit",
        "arguments": {
            "filename": "report.pdf",
            "content_base64": base64.b64encode(content).decode("ascii"),
            "fund_code": "040008",
            "report_type": "年报",
            "period_end": "2026-12-31",
            "idempotency_key": "idem-1",
        },
    })
    assert "error" not in called.json()
    result = called.json()["result"]
    assert result.get("isError") is not True
    assert _parse_tool_text(called)["report_id"] == "r1"

    spy.assert_awaited_once()
    assert spy.call_args.args[1].id == api_key_client.user.id
    kwargs = spy.call_args.kwargs
    upload = kwargs["upload"]
    assert upload.filename == "report.pdf"
    assert upload.file.read() == content
    assert kwargs == {
        "upload": upload,
        "idempotency_key": "idem-1",
        "fund_code": "040008",
        "report_type": "年报",
        "period_end": "2026-12-31",
    }


def test_upload_and_audit_rejects_invalid_base64_and_oversized(
    api_key_client, monkeypatch,
):
    spy = AsyncMock(return_value={})
    monkeypatch.setattr(integration_service, "upload_and_audit_stream", spy)
    assert mcp_tools._UPLOAD_BASE64_MAX_CHARS == ((50 * 1024 * 1024 + 2) // 3) * 4

    invalid = rpc(api_key_client, api_key_client.raw_key, "tools/call", {
        "name": "upload_and_audit",
        "arguments": {"filename": "report.pdf", "content_base64": "!!!not-base64!!!"},
    })
    assert invalid.status_code == 200
    assert invalid.json()["result"]["isError"] is True
    assert _parse_tool_text(invalid)["code"] == "INVALID_CONTENT_BASE64"

    local_path = rpc(api_key_client, api_key_client.raw_key, "tools/call", {
        "name": "upload_and_audit",
        "arguments": {"filename": "report.pdf", "file_path": "/etc/passwd"},
    })
    assert local_path.json()["error"]["code"] == -32602
    assert local_path.json()["error"]["data"]["code"] == "INVALID_PARAMS"

    # 文本长度预检先于 b64decode：超上限的非法字符也返回 FILE_TOO_LARGE
    monkeypatch.setattr(mcp_tools, "_UPLOAD_BASE64_MAX_CHARS", 16)
    precheck = rpc(api_key_client, api_key_client.raw_key, "tools/call", {
        "name": "upload_and_audit",
        "arguments": {"filename": "report.pdf", "content_base64": "!" * 17},
    })
    assert precheck.status_code == 200
    assert precheck.json()["result"]["isError"] is True
    assert _parse_tool_text(precheck)["code"] == "FILE_TOO_LARGE"

    # 解码后字节数上限（≤ 50 MiB）
    monkeypatch.setattr(mcp_tools, "_UPLOAD_BASE64_MAX_CHARS", 64)
    monkeypatch.setattr(mcp_tools, "_UPLOAD_MAX_BYTES", 4)
    decoded = rpc(api_key_client, api_key_client.raw_key, "tools/call", {
        "name": "upload_and_audit",
        "arguments": {
            "filename": "report.pdf",
            "content_base64": base64.b64encode(b"12345").decode("ascii"),
        },
    })
    assert decoded.status_code == 200
    assert decoded.json()["result"]["isError"] is True
    assert _parse_tool_text(decoded)["code"] == "FILE_TOO_LARGE"
    assert spy.await_count == 0


def test_mcp_upload_limit_honors_max_upload_size_mb_and_413_code(
    db, api_key_client, monkeypatch,
):
    from fastapi import HTTPException
    from app.core.config import settings
    from tests.conftest import seed_fund

    seed_fund(db, code="000001")
    monkeypatch.setattr(settings, "MAX_UPLOAD_SIZE_MB", 1)

    over_1mb = base64.b64encode(b"%PDF-" + b"0" * (1 * 1024 * 1024 + 128)).decode("ascii")
    resp = rpc(api_key_client, api_key_client.raw_key, "tools/call", {
        "name": "upload_and_audit",
        "arguments": {
            "filename": "000001_annual_2026.pdf",
            "content_base64": over_1mb,
            "fund_code": "000001",
            "report_type": "annual",
            "period_end": "2026-12-31",
        },
    })
    assert resp.status_code == 200
    assert resp.json()["result"]["isError"] is True
    parsed = _parse_tool_text(resp)
    assert parsed["code"] == "FILE_TOO_LARGE"
    assert "50 MB" not in parsed["error"]

    code, _ = mcp_tools._sanitize_http_exception(HTTPException(status_code=413, detail="too large"))
    assert code == "FILE_TOO_LARGE"

    assert mcp_tools._effective_upload_limits()[0] == 1 * 1024 * 1024
    monkeypatch.setattr(settings, "MAX_UPLOAD_SIZE_MB", 100)
    assert mcp_tools._effective_upload_limits()[0] == 100 * 1024 * 1024


def test_trigger_audit_tool_runs_on_event_loop_and_shares_service(
    db, api_key_client, monkeypatch,
):
    from app.routers import tasks as router_tasks

    scheduled = []
    loops = []

    def fake_schedule(**kwargs):
        loops.append(asyncio.get_running_loop())
        scheduled.append(kwargs)
        return None

    monkeypatch.setattr(audit_pipeline, "schedule_audit_pipeline", fake_schedule)
    inited = []
    monkeypatch.setattr(
        router_tasks, "init_task",
        lambda task_id, **kwargs: inited.append((task_id, kwargs)),
    )
    fund = seed_fund(db, code="040008")
    report = seed_report(db, fund, status="待审核")

    called = api_key_client.post(
        MCP_URL,
        headers={"User-Agent": "mcp-test-agent"},
        json={
            "jsonrpc": "2.0", "id": 1, "method": "tools/call",
            "params": {
                "name": "trigger_audit",
                "arguments": {"report_id": str(report.id)},
            },
        },
    )
    assert called.status_code == 200
    result = called.json()["result"]
    assert result.get("isError") is not True
    session = db.query(AuditSession).one()
    assert _parse_tool_text(called) == {
        "report_id": str(report.id),
        "task_id": str(session.id),
        "state": "审核中",
    }
    assert len(scheduled) == 1
    handed = dict(scheduled[0])
    lease = handed.pop("lease")
    assert handed == {
        "task_id": str(session.id),
        "report_id": str(report.id),
        "session_id": str(session.id),
        "force_rerun": False,
    }
    # BE-1：请求路径取得的报告级租约必须移交给后台协程释放。
    assert isinstance(lease, integration_idempotency.ReportLease)
    assert lease.report_id == str(report.id)
    assert loops, "调度必须运行在事件循环上（asyncio.get_running_loop）"
    assert inited == [(str(session.id), {"report_id": str(report.id)})]
    db.refresh(report)
    assert report.status == "审核中"
    log = db.query(AuditLog).filter_by(action="trigger_audit").one()
    assert log.target_id == str(report.id)
    assert log.new_value == {
        "key_prefix": api_key_client.api_key.key_prefix, "force_rerun": False,
    }
    assert log.user_agent == "mcp-test-agent"


def test_write_external_issues_tool_writes_and_audits_prefix(
    db, api_key_client, monkeypatch,
):
    fake = type("FakeRedis", (), {
        "set": lambda *args, **kwargs: "OK",
        "eval": lambda *args, **kwargs: 1,
    })()
    monkeypatch.setattr("app.services.external_issue_writer.get_redis", lambda: fake)
    fund = seed_fund(db, code="040008")
    report = seed_report(db, fund, report_type="年报")
    report.parsed_structure = {"sections": [{
        "id": "sec_1", "title": "管理人报告", "level": 1, "full_text": SECTION_TEXT,
    }]}
    db.commit()

    called = api_key_client.post(
        MCP_URL,
        headers={"User-Agent": "mcp-write-agent"},
        json={
            "jsonrpc": "2.0", "id": 1, "method": "tools/call",
            "params": {
                "name": "write_external_issues",
                "arguments": {
                    "report_id": str(report.id),
                    "issue_source": "huaanwork_typo",
                    "sync_mode": "diff",
                    "scanned_section_ids": ["sec_1"],
                    "agent_run_ref": "mcp-test",
                    "issues": [{
                        "external_key": "typo-sec1-001",
                        "section_id": "sec_1",
                        "severity": "warning",
                        "category": "错别字",
                        "title": "稳健收溢",
                        "quote": QUOTE,
                        "original": "收溢",
                        "suggestion": "将收溢改为收益",
                        "description": "收益误写为收溢",
                        "confidence": 0.98,
                    }],
                },
            },
        },
    )
    assert called.status_code == 200
    result = called.json()["result"]
    assert result.get("isError") is not True
    payload = _parse_tool_text(called)
    assert payload["created"] == 1
    assert payload["rejected"] == []

    row = db.query(AuditIssue).filter_by(report_id=report.id).one()
    assert payload["issues"][0]["issue_id"] == str(row.id)
    log = db.query(AuditLog).filter_by(action="write_external_issues").one()
    assert log.new_value["key_prefix"] == api_key_client.api_key.key_prefix
    assert api_key_client.raw_key not in json.dumps(log.new_value, ensure_ascii=False)
    assert log.user_agent == "mcp-write-agent"
    assert log.ip_address


def test_export_confirmed_memory_tool_returns_items(api_key_client, monkeypatch):
    item = {
        "name": "a.md",
        "title": "甲",
        "content": "---\ntitle: 甲\n---\nA 内容",
        "metadata": {"title": "甲"},
        "content_sha256": "0" * 64,
        "updated_at": "2026-12-14T00:00:00",
    }
    monkeypatch.setattr(memory_service, "export_confirmed_memories", lambda: [item])

    called = rpc(api_key_client, api_key_client.raw_key, "tools/call", {
        "name": "export_confirmed_memory", "arguments": {},
    })
    assert "error" not in called.json()
    assert called.json()["result"].get("isError") is not True
    assert _parse_tool_text(called) == {
        "items": [item],
        "total": 1,
        "next_cursor": None,
        "truncated": False,
    }


def test_write_external_issues_http_and_mcp_stay_under_24kib_with_large_batch_and_huge_key(
    db, api_key_client, monkeypatch,
):
    fake = type("FakeRedis", (), {
        "set": lambda *args, **kwargs: "OK",
        "eval": lambda *args, **kwargs: 1,
    })()
    monkeypatch.setattr("app.services.external_issue_writer.get_redis", lambda: fake)
    fund = seed_fund(db, code="040009")
    report = seed_report(db, fund, report_type="年报")
    report.parsed_structure = {"sections": [{
        "id": "sec_1", "title": "管理人报告", "level": 1, "full_text": SECTION_TEXT,
    }]}
    db.commit()

    # 1) 超长 external_key 拒单回显截断，不击穿 24 KiB 且 MCP 不报 isError
    huge_key_item = {
        "external_key": "k" * 30_000,
        "section_id": "sec_1",
        "severity": "warning",
        "title": "稳健收溢",
        "quote": QUOTE,
        "original": "收溢",
        "description": "收益误写为收溢",
    }
    http_huge = api_key_client.post(
        f"/api/v1/integration/reports/{report.id}/external-issues",
        json={
            "issue_source": "huaanwork_typo",
            "sync_mode": "diff",
            "scanned_section_ids": ["sec_1"],
            "issues": [huge_key_item],
        },
    )
    assert http_huge.status_code == 200
    assert len(http_huge.content) <= 24_576
    assert len(http_huge.json()["result"]["rejected"][0]["external_key"]) == 128

    mcp_huge = rpc(api_key_client, api_key_client.raw_key, "tools/call", {
        "name": "write_external_issues",
        "arguments": {
            "report_id": str(report.id),
            "issue_source": "huaanwork_typo",
            "sync_mode": "diff",
            "scanned_section_ids": ["sec_1"],
            "issues": [huge_key_item],
        },
    })
    assert mcp_huge.status_code == 200
    assert mcp_huge.json()["result"].get("isError") is not True
    assert len(mcp_huge.json()["result"]["content"][0]["text"].encode("utf-8")) <= 24_576
    assert len(json.loads(mcp_huge.json()["result"]["content"][0]["text"])["rejected"][0]["external_key"]) == 128

    # 2) 150 条合法问题在 MCP 与 HTTP 下均成功落库，不因包络超限返回 isError
    batch_issues = [
        {
            "external_key": f"mcp-batch-{idx:04d}",
            "section_id": "sec_1",
            "severity": "warning",
            "title": f"稳健收溢-{idx}",
            "quote": QUOTE,
            "original": "收溢",
            "description": "收益误写为收溢",
        }
        for idx in range(150)
    ]
    mcp_batch = rpc(api_key_client, api_key_client.raw_key, "tools/call", {
        "name": "write_external_issues",
        "arguments": {
            "report_id": str(report.id),
            "issue_source": "huaanwork_typo",
            "sync_mode": "diff",
            "scanned_section_ids": ["sec_1"],
            "issues": batch_issues,
        },
    })
    assert mcp_batch.status_code == 200
    assert mcp_batch.json()["result"].get("isError") is not True
    mcp_text = mcp_batch.json()["result"]["content"][0]["text"]
    assert len(mcp_text.encode("utf-8")) <= 24_576
    mcp_payload = json.loads(mcp_text)
    assert mcp_payload["created"] == 150
    assert mcp_payload["truncated"] is True
    assert db.query(AuditIssue).filter_by(report_id=report.id).count() == 150

    http_batch = api_key_client.post(
        f"/api/v1/integration/reports/{report.id}/external-issues",
        json={
            "issue_source": "huaanwork_typo",
            "sync_mode": "diff",
            "scanned_section_ids": ["sec_1"],
            "issues": batch_issues,
        },
    )
    assert http_batch.status_code == 200
    assert len(http_batch.content) <= 24_576
    assert http_batch.json()["result"]["updated"] == 150
    assert http_batch.json()["result"]["truncated"] is True


def test_mcp_unexpected_exception_returns_internal_error_and_invalid_id_rejected(
    api_key_client, monkeypatch
):
    monkeypatch.setattr(
        integration_service,
        "get_daily_brief",
        lambda *a, **kw: (_ for _ in ()).throw(RuntimeError("unexpected secret traceback")),
    )
    err_resp = rpc(api_key_client, api_key_client.raw_key, "tools/call", {
        "name": "get_daily_brief", "arguments": {},
    })
    assert err_resp.status_code == 200
    assert err_resp.json()["error"]["code"] == -32603
    assert err_resp.json()["error"]["message"] == "Internal error"
    assert "unexpected secret traceback" not in err_resp.text

    for bad_id in (True, False, [1], {"a": 1}):
        bad = api_key_client.post(MCP_URL, json={
            "jsonrpc": "2.0", "id": bad_id, "method": "ping",
        })
        assert bad.status_code == 200
        assert bad.json()["error"]["code"] == -32600
        assert bad.json()["id"] is None
