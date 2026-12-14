"""Phase 1b Task 5：端点 #13 confirmed 记忆专用导出（FR-M8 直调负例同文件）。

导出契约：只读 `confirmed/*.md`（排除 MEMORY_INDEX.md），完整保留原始
frontmatter 文本并返回内容 sha256；同名 pending 文件绝不串读；symlink 指向
目录外时 fail-closed 返回空列表。
"""
import hashlib

import pytest

from app.core.config import Settings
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
    items = allowed.json()["result"]
    assert len(items) == 1
    assert items[0]["name"] == "ok.md"
    assert "confirmed corpus" in items[0]["content"]
    assert "pending secret" not in allowed.text
