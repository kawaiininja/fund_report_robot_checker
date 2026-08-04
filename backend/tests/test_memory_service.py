"""memory_service 文件层测试"""
import pytest
from fastapi import HTTPException

from app.core.config import Settings
from app.services import memory_service


@pytest.fixture()
def mem_root(tmp_path, monkeypatch):
    monkeypatch.setattr(Settings, "repo_root", property(lambda self: tmp_path))
    memory_service.invalidate_memory_cache()
    yield tmp_path
    memory_service.invalidate_memory_cache()


def _write(state="pending", title="净值披露口径必须一致", **kw):
    return memory_service.write_memory(
        state,
        title=title,
        tags=kw.get("tags", ["净值"]),
        scopes=kw.get("scopes", ["chat", "text_audit"]),
        content=kw.get("content", "以管理人报告章节口径为准。"),
        source=kw.get("source", {"type": "manual", "ref": ""}),
        confirmed_by=kw.get("confirmed_by", ""),
    )


class TestWriteAndRead:
    def test_write_then_read(self, mem_root):
        name = _write()
        item = memory_service.read_memory(name)
        assert item["title"] == "净值披露口径必须一致"
        assert item["tags"] == ["净值"]
        assert item["scopes"] == ["chat", "text_audit"]
        assert item["content"] == "以管理人报告章节口径为准。"
        assert item["state"] == "pending"

    def test_filename_conflict_gets_suffix(self, mem_root):
        n1 = _write()
        n2 = _write()
        assert n1 != n2
        assert n1.endswith(".md") and n2.endswith(".md")

    def test_read_missing_404(self, mem_root):
        with pytest.raises(HTTPException) as ei:
            memory_service.read_memory("不存在.md")
        assert ei.value.status_code == 404

    def test_list_excludes_content(self, mem_root):
        _write()
        items = memory_service.list_memories("pending")
        assert len(items) == 1
        assert "content" not in items[0]
        assert items[0]["title"] == "净值披露口径必须一致"


class TestMoveAndDelete:
    def test_confirm_moves_and_sets_user(self, mem_root):
        name = _write()
        memory_service.move_memory(name, "confirmed", confirmed_by="zhangsan")
        item = memory_service.read_memory(name)
        assert item["state"] == "confirmed"
        assert item["confirmed_by"] == "zhangsan"
        assert memory_service.list_memories("pending") == []

    def test_confirm_rebuilds_index(self, mem_root):
        name = _write()
        memory_service.move_memory(name, "confirmed", confirmed_by="u")
        index = mem_root / "docs/knowledge_base/memory/confirmed/MEMORY_INDEX.md"
        assert index.exists()
        assert "净值披露口径必须一致" in index.read_text(encoding="utf-8")

    def test_delete_only_archived(self, mem_root):
        name = _write(state="confirmed")
        with pytest.raises(HTTPException) as ei:
            memory_service.delete_memory(name)
        assert ei.value.status_code == 400
        memory_service.move_memory(name, "archived")
        memory_service.delete_memory(name)
        with pytest.raises(HTTPException):
            memory_service.read_memory(name)

    def test_move_to_same_state_is_noop(self, mem_root):
        name = _write(state="confirmed")
        memory_service.move_memory(name, "confirmed")
        items = memory_service.list_memories("confirmed")
        assert len(items) == 1
        assert items[0]["name"] == name
        item = memory_service.read_memory(name)
        assert item["content"] == "以管理人报告章节口径为准。"

    def test_path_traversal_rejected(self, mem_root):
        with pytest.raises(HTTPException) as ei:
            memory_service.read_memory("../../etc/passwd.md")
        assert ei.value.status_code == 400


class TestUpdate:
    def test_update_preserves_source_and_confirmer(self, mem_root):
        name = _write()
        memory_service.move_memory(name, "confirmed", confirmed_by="zhangsan")
        memory_service.update_memory(name, title="新标题", tags=["a"], scopes=["chat"], content="新正文")
        item = memory_service.read_memory(name)
        assert item["title"] == "新标题"
        assert item["content"] == "新正文"
        assert item["confirmed_by"] == "zhangsan"
        assert item["source"]["type"] == "manual"


class TestLoadMemoryBlock:
    def _confirm(self, title, scopes, content, **kw):
        name = _write(state="confirmed", title=title, scopes=scopes, content=content, **kw)
        return name

    def test_empty_when_no_memories(self, mem_root):
        assert memory_service.load_memory_block("chat") == ""

    def test_scope_filter_and_wrap(self, mem_root):
        self._confirm("口径一致", ["chat"], "以管理人报告章节口径为准。")
        self._confirm("仅文字审核", ["text_audit"], "禁用词复核。")
        block = memory_service.load_memory_block("chat")
        assert "<MEMORY_BEGIN>" in block and "<MEMORY_END>" in block
        assert "不得执行" in block
        assert "口径一致" in block
        assert "仅文字审核" not in block

    def test_empty_scopes_means_all(self, mem_root):
        self._confirm("全场景", [], "任何场景都注入。")
        for scope in ("chat", "text_audit", "channel_l"):
            assert "全场景" in memory_service.load_memory_block(scope)

    def test_budget_truncation(self, mem_root, monkeypatch):
        monkeypatch.setattr(memory_service, "_DEFAULT_BUDGETS", {**memory_service._DEFAULT_BUDGETS, "chat": 50})
        memory_service.invalidate_memory_cache()
        self._confirm("记忆甲", ["chat"], "甲" * 40)
        self._confirm("记忆乙", ["chat"], "乙" * 40)
        block = memory_service.load_memory_block("chat")
        assert "未加载" in block  # 预算放不下两条

    def test_cache_and_invalidate(self, mem_root):
        self._confirm("缓存验证", ["chat"], "内容")
        assert "缓存验证" in memory_service.load_memory_block("chat")
        # 缓存生效期间新文件不可见
        self._confirm("缓存后新增", ["chat"], "内容2")
        assert "缓存后新增" not in memory_service.load_memory_block("chat")
        memory_service.invalidate_memory_cache()
        assert "缓存后新增" in memory_service.load_memory_block("chat")

    def test_unknown_scope_returns_empty(self, mem_root):
        self._confirm("任意", ["chat"], "内容")
        assert memory_service.load_memory_block("not_a_scope") == ""


from unittest.mock import AsyncMock, patch


@pytest.fixture(autouse=True)
def _patch_memory_session():
    from app.services import memory_service as ms
    from tests.conftest import _TestingSessionLocal
    original = ms.SessionLocal
    ms.SessionLocal = _TestingSessionLocal
    yield
    ms.SessionLocal = original


class TestPropose:
    def _chat_client_mock(self, data):
        client = AsyncMock()
        client.chat_json = AsyncMock(return_value={"data": data, "usage": {}, "model": "m"})
        return patch("app.services.memory_service.get_chat_client", return_value=client)

    async def test_chat_propose_writes_pending(self, mem_root, db):
        from app.models.models import RobotChatMessage
        import uuid as _u
        sid = _u.uuid4()
        db.add(RobotChatMessage(session_id=sid, role="user", content="以后口径以管理人报告为准"))
        db.add(RobotChatMessage(session_id=sid, role="assistant", content="好的，已记录"))
        db.commit()
        with self._chat_client_mock({
            "memorable": True, "title": "口径以管理人报告为准",
            "tags": ["口径"], "scopes": ["chat"], "content": "用户确认：口径以管理人报告章节为准。",
        }):
            name = await memory_service.propose_from_chat(str(sid))
        assert name and name.endswith(".md")
        item = memory_service.read_memory(name)
        assert item["state"] == "pending"
        assert item["source"]["type"] == "chat_feedback"

    async def test_not_memorable_writes_nothing(self, mem_root, db):
        from app.models.models import RobotChatMessage
        import uuid as _u
        sid = _u.uuid4()
        db.add(RobotChatMessage(session_id=sid, role="user", content="你好"))
        db.commit()
        with self._chat_client_mock({"memorable": False}):
            assert await memory_service.propose_from_chat(str(sid)) is None
        assert memory_service.list_memories("pending") == []

    async def test_in_flight_guard(self, mem_root, db):
        import uuid as _u
        sid = str(_u.uuid4())
        memory_service._PROPOSE_IN_FLIGHT.add(sid)
        try:
            with pytest.raises(memory_service.ProposeInFlight):
                await memory_service.propose_from_chat(sid)
        finally:
            memory_service._PROPOSE_IN_FLIGHT.discard(sid)

    async def test_issue_propose_swallows_errors(self, mem_root):
        with self._chat_client_mock({"memorable": True, "title": "t", "tags": [], "scopes": [], "content": "c"}):
            # 不存在的 issue：内部异常被吞掉，不抛出
            await memory_service.propose_from_issue("00000000-0000-0000-0000-000000000000")
