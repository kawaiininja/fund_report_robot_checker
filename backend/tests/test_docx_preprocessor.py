"""
Tests for DOCX preprocessor front-matter preservation and TOC numbering enrichment.
"""

import tempfile
import pytest

from app.services.docx_preprocessor import (
    preprocess_docx,
    _extract_toc_title_map,
)


def _build_test_docx(path: str) -> None:
    """Create a minimal fund-report-style DOCX for testing."""
    from docx import Document
    from docx.enum.style import WD_STYLE_TYPE

    doc = Document()

    # Register custom numeric styles that mimic XBRL report TOC style IDs (e.g. "12", "22")
    toc_level1 = doc.styles.add_style("12", WD_STYLE_TYPE.PARAGRAPH)
    toc_level2 = doc.styles.add_style("22", WD_STYLE_TYPE.PARAGRAPH)

    # Cover / front matter paragraphs (before any heading)
    doc.add_paragraph("华安测试基金2025年年度报告")
    doc.add_paragraph("2025年12月31日")
    doc.add_paragraph("基金管理人：测试基金管理有限公司")

    # Section 1 heading (no number in the heading itself)
    doc.add_heading("重要提示及目录", level=1)

    h1_1 = doc.add_heading("重要提示", level=2)
    h1_1.style = doc.styles["Heading 2"]
    doc.add_paragraph("基金管理人承诺以诚实信用、勤勉尽责的原则管理和运用基金资产。")

    doc.add_heading("目录", level=2)

    # TOC entries with numeric style IDs and tab-separated page numbers
    toc_entries = [
        (toc_level1, "§1 重要提示及目录\t2"),
        (toc_level2, "1.1 重要提示\t2"),
        (toc_level2, "1.2 目录\t3"),
        (toc_level1, "§2 基金简介\t5"),
        (toc_level2, "2.1 基金基本情况\t5"),
    ]
    for style, text in toc_entries:
        p = doc.add_paragraph(text)
        p.style = style

    # Section 2 heading (no number)
    doc.add_heading("基金简介", level=1)

    h2_1 = doc.add_heading("基金基本情况", level=2)
    h2_1.style = doc.styles["Heading 2"]
    doc.add_paragraph("本基金为混合型证券投资基金。")

    doc.save(path)


@pytest.fixture
def sample_docx_path() -> str:
    with tempfile.NamedTemporaryFile(suffix=".docx", delete=False) as tmp:
        path = tmp.name
    _build_test_docx(path)
    return path


class TestDocxPreprocessor:
    def test_front_matter_preserved(self, sample_docx_path: str) -> None:
        result = preprocess_docx(sample_docx_path, report_id="r1")

        titles = [s.title for s in result.sections]
        assert "封面" in titles

        front_section = result.sections[0]
        assert front_section.title == "封面"
        assert "华安测试基金2025年年度报告" in front_section.full_text
        assert "基金管理人：测试基金管理有限公司" in front_section.full_text

    def test_toc_numbering_enrichment(self, sample_docx_path: str) -> None:
        result = preprocess_docx(sample_docx_path, report_id="r1")

        titles = {s.title for s in result.sections}
        assert "§1 重要提示及目录" in titles
        assert "1.1 重要提示" in titles
        assert "1.2 目录" in titles
        assert "§2 基金简介" in titles
        assert "2.1 基金基本情况" in titles

    def test_section_body_assignment(self, sample_docx_path: str) -> None:
        result = preprocess_docx(sample_docx_path, report_id="r1")

        sec_map = {s.title: s for s in result.sections}
        assert "基金管理人承诺" in sec_map["1.1 重要提示"].full_text
        assert "本基金为混合型证券投资基金" in sec_map["2.1 基金基本情况"].full_text

    def test_extract_toc_title_map_no_toc(self) -> None:
        parse_result = {
            "paragraphs": [
                {"text": "重要提示", "style": "Heading 1"},
                {"text": "基金简介", "style": "Heading 1"},
            ]
        }
        sections = [
            type("S", (), {"id": "sec1", "title": "重要提示", "level": 1})(),
            type("S", (), {"id": "sec2", "title": "基金简介", "level": 1})(),
        ]
        assert _extract_toc_title_map(parse_result, sections) == {}

    def test_extract_toc_title_map_with_toc(self) -> None:
        parse_result = {
            "paragraphs": [
                {"text": "§1 重要提示及目录\t2", "style": "TOC 1"},
                {"text": "1.1 重要提示\t2", "style": "TOC 2"},
                {"text": "重要提示及目录", "style": "Heading 1"},
                {"text": "重要提示", "style": "Heading 2"},
            ]
        }
        sections = [
            type("S", (), {"id": "sec1", "title": "重要提示及目录", "level": 1})(),
            type("S", (), {"id": "sec2", "title": "重要提示", "level": 2})(),
        ]
        mapping = _extract_toc_title_map(parse_result, sections)
        assert mapping["sec1"] == "§1 重要提示及目录"
        assert mapping["sec2"] == "1.1 重要提示"



class TestChineseTocEnrichment:
    """季报常见的中文序号目录与空格页码场景。"""

    def test_chinese_number_toc(self) -> None:
        parse_result = {
            "paragraphs": [
                {"text": "一、重要提示  2", "style": "TOC 1"},
                {"text": "（一）主要财务指标  3", "style": "TOC 2"},
                {"text": "重要提示", "style": "Heading 1"},
                {"text": "主要财务指标", "style": "Heading 2"},
            ]
        }
        sections = [
            type("S", (), {"id": "sec1", "title": "重要提示", "level": 1})(),
            type("S", (), {"id": "sec2", "title": "主要财务指标", "level": 2})(),
        ]
        mapping = _extract_toc_title_map(parse_result, sections)
        assert mapping["sec1"] == "一、重要提示"
        assert mapping["sec2"] == "（一）主要财务指标"

    def test_level_tolerance_for_quarterly(self) -> None:
        """季报可能层级较浅，目录条目 level 与 section level 允许浮动一级。"""
        parse_result = {
            "paragraphs": [
                {"text": "一、重要提示  2", "style": "TOC 1"},
                {"text": "1. 主要会计数据  3", "style": "TOC 2"},
                {"text": "重要提示", "style": "Heading 1"},
                {"text": "主要会计数据", "style": "Heading 2"},
            ]
        }
        sections = [
            type("S", (), {"id": "sec1", "title": "重要提示", "level": 1})(),
            # 季报中某些小节在正文被识别为 level 1（样式不足），目录条目为 level 2
            type("S", (), {"id": "sec2", "title": "主要会计数据", "level": 1})(),
        ]
        mapping = _extract_toc_title_map(parse_result, sections)
        assert mapping["sec2"] == "1. 主要会计数据"

    def test_fallback_section_pattern_chinese(self) -> None:
        """当 Word 样式未识别章节时，回退正则应识别中文序号。"""
        from app.services.docx_preprocessor import _build_sections_from_docx
        from app.services.preprocessor import LogicalParagraph

        paragraphs = [
            LogicalParagraph(id="p1", text="一、重要提示", source_lines=[0], page_number=1, start_offset=0, end_offset=8),
            LogicalParagraph(id="p2", text="（一）主要会计数据", source_lines=[1], page_number=1, start_offset=9, end_offset=20),
            LogicalParagraph(id="p3", text="正文内容", source_lines=[2], page_number=1, start_offset=21, end_offset=25),
        ]
        parse_result = {"paragraphs": [], "sections": []}
        sections = _build_sections_from_docx(parse_result, paragraphs)
        titles = [s.title for s in sections]
        assert "一、重要提示" in titles
        assert "（一）主要会计数据" in titles

    def test_auto_numbering_without_toc(self) -> None:
        """无目录编号时，应按层级自动生成中文/阿拉伯编号。"""
        from app.services.docx_preprocessor import _auto_number_sections

        class Sec:
            def __init__(self, sid, title, level, parent_id=None):
                self.id = sid
                self.title = title
                self.level = level
                self.parent_id = parent_id

        sections = [
            Sec("sec1", "重要提示", 1),
            Sec("sec2", "基金产品概况", 1),
            Sec("sec3", "主要财务指标", 2, "sec2"),
            Sec("sec4", "基金净值表现", 2, "sec2"),
            Sec("sec5", "份额净值增长率", 3, "sec4"),
        ]
        mapping = _auto_number_sections(sections)
        assert mapping["sec1"] == "一、重要提示"
        assert mapping["sec2"] == "二、基金产品概况"
        assert mapping["sec3"] == "（一）主要财务指标"
        assert mapping["sec4"] == "（二）基金净值表现"
        assert mapping["sec5"] == "1. 份额净值增长率"

    def test_auto_numbering_respects_existing_prefix(self) -> None:
        """标题已有编号时不应重复生成。"""
        from app.services.docx_preprocessor import _auto_number_sections

        class Sec:
            def __init__(self, sid, title, level, parent_id=None):
                self.id = sid
                self.title = title
                self.level = level
                self.parent_id = parent_id

        sections = [
            Sec("sec1", "§1 重要提示", 1),
            Sec("sec2", "重要提示", 1),
        ]
        mapping = _auto_number_sections(sections)
        assert mapping["sec1"] == "§1 重要提示"
        assert mapping["sec2"] == "一、重要提示"
