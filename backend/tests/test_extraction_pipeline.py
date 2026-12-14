"""extraction_pipeline.py 核心纯函数测试"""

import pytest
from types import SimpleNamespace

from app.services import extraction_pipeline
from app.services.extraction_pipeline import _structured_from_sections


class TestStructuredFromSections:
    """_structured_from_sections 将 dict 列表转为 SimpleNamespace 树"""

    def test_empty_list(self):
        result = _structured_from_sections([])
        assert result.sections == []

    def test_single_section(self):
        data = [{"id": "sec1", "title": "重要提示", "full_text": "内容", "paragraphs": [{"text": "段落1"}]}]
        result = _structured_from_sections(data)
        assert len(result.sections) == 1
        assert result.sections[0].id == "sec1"
        assert result.sections[0].title == "重要提示"
        assert result.sections[0].full_text == "内容"
        assert len(result.sections[0].paragraphs) == 1
        assert result.sections[0].paragraphs[0].text == "段落1"

    def test_multiple_sections(self):
        data = [
            {"id": "sec1", "title": "章节一", "full_text": "A", "paragraphs": []},
            {"id": "sec2", "title": "章节二", "full_text": "B", "paragraphs": [{"text": "p1"}, {"text": "p2"}]},
        ]
        result = _structured_from_sections(data)
        assert len(result.sections) == 2
        assert result.sections[0].id == "sec1"
        assert result.sections[1].id == "sec2"
        assert len(result.sections[1].paragraphs) == 2

    def test_missing_fields_default(self):
        """缺少字段时使用默认值"""
        data = [{"id": "sec1"}]
        result = _structured_from_sections(data)
        assert result.sections[0].title is None
        assert result.sections[0].full_text == ""
        assert result.sections[0].paragraphs == []

    def test_section_is_simple_namespace(self):
        data = [{"id": "s1", "title": "T", "full_text": "F", "paragraphs": []}]
        result = _structured_from_sections(data)
        assert isinstance(result, SimpleNamespace)
        assert isinstance(result.sections[0], SimpleNamespace)


# ---------------------------------------------------------------------------
# Phase 1b Task 2：run_extraction_pipeline 幂等身份透传与旧 2 参 body 兼容
# ---------------------------------------------------------------------------


async def test_run_extraction_pipeline_keeps_two_arg_body_compat(monkeypatch):
    """无 session/operator 时必须仍以 2 个位置参数调用旧 body（既有 monkeypatch 契约）。"""
    captured = {}

    async def fake_body(task_id, report_id):
        captured["call"] = (task_id, report_id)
        return None

    monkeypatch.setattr(extraction_pipeline, "_run_extraction_pipeline_body", fake_body)

    await extraction_pipeline.run_extraction_pipeline("task-1", "report-1")

    assert captured["call"] == ("task-1", "report-1")


async def test_run_extraction_pipeline_forwards_singleflight_identity(monkeypatch):
    """携带幂等身份时，body 收到 session_id/operator_id，审核复用同一会话。"""
    captured = {}

    async def fake_body(task_id, report_id, *, session_id=None, operator_id=None):
        captured["body"] = {
            "task_id": task_id, "report_id": report_id,
            "session_id": session_id, "operator_id": operator_id,
        }
        return "session-1"

    async def fake_audit(task_id, report_id, session_id, **kwargs):
        captured["audit"] = {
            "task_id": task_id, "report_id": report_id, "session_id": session_id,
            "kwargs": kwargs,
        }

    monkeypatch.setattr(extraction_pipeline, "_run_extraction_pipeline_body", fake_body)
    monkeypatch.setattr(extraction_pipeline, "run_audit_pipeline", fake_audit)

    await extraction_pipeline.run_extraction_pipeline(
        "task-1", "report-1", session_id="session-1", operator_id="operator-1"
    )

    assert captured["body"] == {
        "task_id": "task-1", "report_id": "report-1",
        "session_id": "session-1", "operator_id": "operator-1",
    }
    assert captured["audit"] == {
        "task_id": "task-1", "report_id": "report-1", "session_id": "session-1",
        "kwargs": {"audit_only": True},
    }
