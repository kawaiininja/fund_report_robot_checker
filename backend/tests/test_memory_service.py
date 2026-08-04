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
