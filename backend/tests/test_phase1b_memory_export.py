"""Phase 1b Task 5：端点 #13 confirmed 记忆专用导出（FR-M8 直调负例同文件）。

导出契约：只读 `confirmed/*.md`（排除 MEMORY_INDEX.md），完整保留原始
frontmatter 文本并返回内容 sha256；同名 pending 文件绝不串读；symlink 指向
目录外时 fail-closed 返回空列表。
"""
import hashlib
import json
import os
import time

import pytest

from app.core.config import Settings
from app.services.integration_service import integration_response_size, mcp_text_size
from app.services.memory_service import export_confirmed_memories


def test_export_reads_only_confirmed_file_when_pending_has_same_name(tmp_path, monkeypatch):
    root = tmp_path / "docs" / "knowledge_base" / "memory"
    (root / "pending").mkdir(parents=True)
    (root / "confirmed").mkdir(parents=True)
    (root / "pending" / "same.md").write_text("pending secret", encoding="utf-8")
    confirmed_bytes = "---\nname: same\n---\nconfirmed public corpus".encode()
    (root / "confirmed" / "same.md").write_bytes(confirmed_bytes)
    monkeypatch.setattr(Settings, "repo_root", property(lambda self: tmp_path))

    items = export_confirmed_memories()
    assert len(items) == 1
    assert items[0]["content"] == confirmed_bytes.decode()
    assert items[0]["content_sha256"] == hashlib.sha256(confirmed_bytes).hexdigest()
    assert "pending secret" not in items[0]["content"]


def test_export_refuses_symlink_escaping_confirmed_root(tmp_path, monkeypatch):
    root = tmp_path / "docs" / "knowledge_base" / "memory" / "confirmed"
    root.mkdir(parents=True)
    outside = tmp_path / "outside.md"
    outside.write_text("must not escape", encoding="utf-8")
    (root / "escape.md").symlink_to(outside)
    monkeypatch.setattr(Settings, "repo_root", property(lambda self: tmp_path))

    assert export_confirmed_memories() == []


@pytest.mark.asyncio
async def test_propose_from_chat_zero_llm_guard_precedes_lock_and_db(monkeypatch):
    from app.core.config import settings
    from app.core.llm_client import ZeroLlmModeEnabled
    from app.services import memory_service

    monkeypatch.setattr(settings, "SERVER_ZERO_LLM_MODE", True)
    monkeypatch.setattr(
        memory_service, "SessionLocal",
        lambda: (_ for _ in ()).throw(AssertionError("must not open DB")),
    )
    with pytest.raises(ZeroLlmModeEnabled):
        await memory_service.propose_from_chat("session-zero")
    assert "session-zero" not in memory_service._PROPOSE_IN_FLIGHT


def test_export_missing_confirmed_dir_returns_empty(tmp_path, monkeypatch):
    monkeypatch.setattr(Settings, "repo_root", property(lambda self: tmp_path))
    assert export_confirmed_memories() == []


def test_export_excludes_index_and_sorts_by_name(tmp_path, monkeypatch):
    confirmed = tmp_path / "docs" / "knowledge_base" / "memory" / "confirmed"
    confirmed.mkdir(parents=True)
    (confirmed / "MEMORY_INDEX.md").write_text("# 记忆索引", encoding="utf-8")
    (confirmed / "b.md").write_text("---\ntitle: 乙\n---\nB 内容", encoding="utf-8")
    (confirmed / "a.md").write_text("---\ntitle: 甲\n---\nA 内容", encoding="utf-8")
    monkeypatch.setattr(Settings, "repo_root", property(lambda self: tmp_path))

    items = export_confirmed_memories()
    assert [item["name"] for item in items] == ["a.md", "b.md"]
    assert items[0]["title"] == "甲"
    assert items[0]["metadata"] == {"title": "甲"}
    assert set(items[0]) == {
        "name", "title", "content", "metadata", "content_sha256", "updated_at",
    }


def test_memory_export_route_requires_level3_and_never_reads_pending(
    db, api_key_client, tmp_path, monkeypatch,
):
    root = tmp_path / "docs" / "knowledge_base" / "memory"
    (root / "pending").mkdir(parents=True)
    (root / "confirmed").mkdir(parents=True)
    (root / "pending" / "secret.md").write_text("pending secret", encoding="utf-8")
    (root / "confirmed" / "ok.md").write_text(
        "---\nname: ok\n---\nconfirmed corpus", encoding="utf-8"
    )
    monkeypatch.setattr(Settings, "repo_root", property(lambda self: tmp_path))

    # memory:read 仅 rule_admin+（level >= 3）：level 1 即使 Key 含 scope 也必须 403
    api_key_client.user.role = "fund_accountant"
    db.commit()
    denied = api_key_client.get("/api/v1/integration/memory/export")
    assert denied.status_code == 403
    assert denied.json()["code"] == "FORBIDDEN_SCOPE"

    api_key_client.user.role = "rule_admin"
    db.commit()
    allowed = api_key_client.get("/api/v1/integration/memory/export")
    assert allowed.status_code == 200
    result = allowed.json()["result"]
    assert result["total"] == 1
    assert result["next_cursor"] is None
    assert result["truncated"] is False
    items = result["items"]
    assert len(items) == 1
    assert items[0]["name"] == "ok.md"
    assert "confirmed corpus" in items[0]["content"]
    assert "pending secret" not in allowed.text


def _seed_memory_file(confirmed_dir, name: str, *, title: str, body: str, mtime: float) -> None:
    path = confirmed_dir / name
    text = f"---\ntitle: {title}\n---\n{body}"
    path.write_text(text, encoding="utf-8")
    os.utime(path, (mtime, mtime))


def test_memory_export_paginates_realistic_corpus_within_24k_http_and_mcp(
    db, api_key_client, tmp_path, monkeypatch,
):
    confirmed = tmp_path / "docs" / "knowledge_base" / "memory" / "confirmed"
    confirmed.mkdir(parents=True)
    base_ts = time.time() - 3600
    expected_names = [f"rule_{i:02d}.md" for i in range(5)]
    for idx, fname in enumerate(expected_names):
        _seed_memory_file(
            confirmed,
            fname,
            title=f"合规记忆-{idx}",
            body=("A" * 5150) + f"-marker-{idx}",
            mtime=base_ts + idx * 120,
        )
    monkeypatch.setattr(Settings, "repo_root", property(lambda self: tmp_path))

    # 全量 5 条实测超过 24,576 B，必须依赖分页＋包络守卫收敛
    all_raw = export_confirmed_memories()
    assert len(all_raw) == 5
    assert integration_response_size({"items": all_raw}) > 24_576
    assert mcp_text_size({"items": all_raw}) > 24_576

    api_key_client.user.role = "rule_admin"
    db.commit()

    http_collected: list[dict] = []
    mcp_collected: list[dict] = []
    cursor: str | None = None
    seen_pages = 0
    while True:
        params = {"limit": 20}
        mcp_args: dict = {"limit": 20}
        if cursor is not None:
            params["cursor"] = cursor
            mcp_args["cursor"] = cursor
        http_resp = api_key_client.get("/api/v1/integration/memory/export", params=params)
        mcp_resp = api_key_client.post(
            "/mcp",
            json={
                "jsonrpc": "2.0",
                "id": 100 + seen_pages,
                "method": "tools/call",
                "params": {"name": "export_confirmed_memory", "arguments": mcp_args},
            },
        )
        assert http_resp.status_code == 200
        assert len(http_resp.content) <= 24_576
        assert mcp_resp.status_code == 200
        mcp_res = mcp_resp.json()["result"]
        assert mcp_res.get("isError") is not True
        mcp_text = mcp_res["content"][0]["text"]
        assert len(mcp_text.encode("utf-8")) <= 24_576

        http_page = http_resp.json()["result"]
        mcp_page = json.loads(mcp_text)
        # HTTP 与 MCP 返回结构、顺序、页内条数与游标完全一致
        assert http_page == mcp_page
        assert integration_response_size(http_page) <= 24_576
        assert http_page["total"] == 5
        assert len(http_page["items"]) >= 1
        http_collected.extend(http_page["items"])
        mcp_collected.extend(mcp_page["items"])
        seen_pages += 1

        cursor = http_page["next_cursor"]
        if cursor is None:
            assert http_page["truncated"] is False
            break
        assert seen_pages < 10

    assert seen_pages >= 2
    assert [it["name"] for it in http_collected] == expected_names
    assert [it["name"] for it in mcp_collected] == expected_names
    assert len({it["name"] for it in http_collected}) == 5


def test_memory_export_same_minute_tiebreak_and_multibyte_chinese(
    db, api_key_client, tmp_path, monkeypatch,
):
    confirmed = tmp_path / "docs" / "knowledge_base" / "memory" / "confirmed"
    confirmed.mkdir(parents=True)
    # 同一分钟内刻意乱序写入，验证确定性 (updated_at, name) 复合全序 + 游标续页
    t0 = 1_760_000_040.0
    t1 = t0 + 120.0
    _seed_memory_file(confirmed, "c.md", title="丙", body="中" * 4000, mtime=t0)
    _seed_memory_file(confirmed, "a.md", title="甲", body="文" * 4000, mtime=t0)
    _seed_memory_file(confirmed, "b.md", title="乙", body="字" * 4000, mtime=t0)
    _seed_memory_file(confirmed, "d.md", title="丁", body="容" * 4000, mtime=t1)
    monkeypatch.setattr(Settings, "repo_root", property(lambda self: tmp_path))

    api_key_client.user.role = "rule_admin"
    db.commit()

    ordered_names: list[str] = []
    truncated_flags: list[bool] = []
    cursor: str | None = None
    while True:
        params = {"limit": 3}
        if cursor is not None:
            params["cursor"] = cursor
        resp = api_key_client.get("/api/v1/integration/memory/export", params=params)
        assert resp.status_code == 200
        assert len(resp.content) <= 24_576
        page = resp.json()["result"]
        assert page["total"] == 4
        truncated_flags.append(page["truncated"])
        ordered_names.extend(item["name"] for item in page["items"])
        cursor = page["next_cursor"]
        if cursor is None:
            break

    # 仅按字符数 <= 4000 看 3 条可放，但中文 3 字节/字 → 3*12KB > 24KB → 首页必须 truncated=True
    assert any(truncated_flags)
    assert ordered_names == ["a.md", "b.md", "c.md", "d.md"]


def test_memory_export_oversized_single_item_errors_without_truncating_content(
    db, api_key_client, tmp_path, monkeypatch,
):
    confirmed = tmp_path / "docs" / "knowledge_base" / "memory" / "confirmed"
    confirmed.mkdir(parents=True)
    oversized_body = "中" * 9_000
    _seed_memory_file(confirmed, "huge.md", title="超大", body=oversized_body, mtime=1_760_000_040.0)
    monkeypatch.setattr(Settings, "repo_root", property(lambda self: tmp_path))

    raw = export_confirmed_memories()
    assert len(raw) == 1
    assert oversized_body in raw[0]["content"]
    raw_bytes = (confirmed / "huge.md").read_bytes()
    assert raw[0]["content_sha256"] == hashlib.sha256(raw_bytes).hexdigest()

    api_key_client.user.role = "rule_admin"
    db.commit()

    http_resp = api_key_client.get("/api/v1/integration/memory/export")
    assert http_resp.status_code == 500
    assert http_resp.json()["code"] == "MEMORY_ITEM_TOO_LARGE"
    assert "huge.md" in http_resp.json()["error"]

    mcp_resp = api_key_client.post(
        "/mcp",
        json={
            "jsonrpc": "2.0",
            "id": 201,
            "method": "tools/call",
            "params": {"name": "export_confirmed_memory", "arguments": {}},
        },
    )
    assert mcp_resp.status_code == 200
    assert mcp_resp.json()["result"]["isError"] is True
    err_body = json.loads(mcp_resp.json()["result"]["content"][0]["text"])
    assert err_body["code"] == "MEMORY_ITEM_TOO_LARGE"
    assert "huge.md" in err_body["error"]


def test_memory_export_invalid_cursor_and_limit_bounds(
    db, api_key_client, tmp_path, monkeypatch,
):
    confirmed = tmp_path / "docs" / "knowledge_base" / "memory" / "confirmed"
    confirmed.mkdir(parents=True)
    _seed_memory_file(confirmed, "only.md", title="唯一", body="ok", mtime=1_760_000_040.0)
    monkeypatch.setattr(Settings, "repo_root", property(lambda self: tmp_path))

    api_key_client.user.role = "rule_admin"
    db.commit()

    bad_http = api_key_client.get("/api/v1/integration/memory/export", params={"cursor": "!!!not-cursor!!!"})
    assert bad_http.status_code == 422
    assert bad_http.json()["code"] == "INVALID_CURSOR"

    bad_mcp = api_key_client.post(
        "/mcp",
        json={
            "jsonrpc": "2.0",
            "id": 202,
            "method": "tools/call",
            "params": {"name": "export_confirmed_memory", "arguments": {"cursor": "!!!not-cursor!!!"}},
        },
    )
    assert bad_mcp.status_code == 200
    assert bad_mcp.json()["result"]["isError"] is True
    assert json.loads(bad_mcp.json()["result"]["content"][0]["text"])["code"] == "INVALID_CURSOR"

    too_big_http = api_key_client.get("/api/v1/integration/memory/export", params={"limit": 101})
    assert too_big_http.status_code == 422

    too_big_mcp = api_key_client.post(
        "/mcp",
        json={
            "jsonrpc": "2.0",
            "id": 203,
            "method": "tools/call",
            "params": {"name": "export_confirmed_memory", "arguments": {"limit": 101}},
        },
    )
    assert too_big_mcp.json()["error"]["code"] == -32602
    assert too_big_mcp.json()["error"]["data"]["code"] == "INVALID_PARAMS"
