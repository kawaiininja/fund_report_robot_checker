"""extraction_pipeline.py 核心纯函数测试"""

import pytest
from types import SimpleNamespace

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
