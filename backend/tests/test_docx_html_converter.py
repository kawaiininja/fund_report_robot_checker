"""
Tests for DOCX -> HTML high-fidelity converter.
"""

import re
import tempfile

import pytest

from app.services.docx_html_converter import DocxHtmlConverter, convert_docx_to_html


def _build_simple_docx(path: str) -> None:
    """Create a simple DOCX with formatting, table and headings."""
    from docx import Document

    doc = Document()
    doc.add_heading("年度报告", level=1)
    p = doc.add_paragraph()
    p.add_run("普通文本 ")
    run_b = p.add_run("加粗")
    run_b.bold = True
    p.add_run(" ")
    run_i = p.add_run("斜体")
    run_i.italic = True
    p.add_run(" ")
    run_u = p.add_run("下划线")
    run_u.underline = True

    table = doc.add_table(rows=2, cols=2)
    table.rows[0].cells[0].text = "表头1"
    table.rows[0].cells[1].text = "表头2"
    table.rows[1].cells[0].text = "数据1"
    table.rows[1].cells[1].text = "数据2"

    doc.save(path)


def _build_merged_cell_docx(path: str) -> None:
    """Create a DOCX with merged table cells."""
    from docx import Document

    doc = Document()
    table = doc.add_table(rows=3, cols=3)
    table.rows[0].cells[0].text = "A"
    table.rows[0].cells[1].text = "B"
    table.rows[0].cells[2].text = "C"
    table.rows[1].cells[0].text = "D"
    table.rows[1].cells[1].text = "E"
    table.rows[1].cells[2].text = "F"
    table.rows[2].cells[0].text = "G"
    table.rows[2].cells[1].text = "H"
    table.rows[2].cells[2].text = "I"

    # Merge first row cells 0 and 1 (colspan)
    table.rows[0].cells[0].merge(table.rows[0].cells[1])

    # Merge cells vertically in column 2 (rowspan)
    table.rows[0].cells[2].merge(table.rows[1].cells[2])

    doc.save(path)


def _build_multi_table_docx(path: str) -> None:
    """Create a DOCX with two physical tables."""
    from docx import Document

    doc = Document()
    first = doc.add_table(rows=1, cols=1)
    first.rows[0].cells[0].text = "第一张表"
    doc.add_paragraph("中间段落")
    second = doc.add_table(rows=1, cols=1)
    second.rows[0].cells[0].text = "第二张表"
    doc.save(path)


@pytest.fixture
def simple_docx_path() -> str:
    with tempfile.NamedTemporaryFile(suffix=".docx", delete=False) as tmp:
        path = tmp.name
    _build_simple_docx(path)
    return path


@pytest.fixture
def merged_docx_path() -> str:
    with tempfile.NamedTemporaryFile(suffix=".docx", delete=False) as tmp:
        path = tmp.name
    _build_merged_cell_docx(path)
    return path


@pytest.fixture
def multi_table_docx_path() -> str:
    with tempfile.NamedTemporaryFile(suffix=".docx", delete=False) as tmp:
        path = tmp.name
    _build_multi_table_docx(path)
    return path


class TestDocxHtmlConverter:
    def test_basic_conversion(self, simple_docx_path: str) -> None:
        html = convert_docx_to_html(simple_docx_path)
        assert "<h1" in html
        assert "年度报告" in html
        assert "<strong>加粗</strong>" in html
        assert "<em>斜体</em>" in html
        assert "<u>下划线</u>" in html
        assert "<table" in html
        assert 'data-node-id="table_0"' in html
        assert "表头1" in html
        assert "数据2" in html

    def test_section_anchor_injection(self, simple_docx_path: str) -> None:
        sections = [
            type("S", (), {"id": "sec1", "title": "年度报告", "level": 1})(),
        ]
        html = convert_docx_to_html(simple_docx_path, sections)
        assert 'data-node-id="sec1"' in html

    def test_section_anchor_skips_front_matter(self, simple_docx_path: str) -> None:
        """合成的封面章节若未在正文标题中出现，应被跳过并继续匹配后续章节。"""
        sections = [
            type("S", (), {"id": "sec_front_matter", "title": "封面", "level": 1})(),
            type("S", (), {"id": "sec1", "title": "年度报告", "level": 1})(),
        ]
        html = convert_docx_to_html(simple_docx_path, sections)
        assert 'data-node-id="sec1"' in html
        assert 'data-node-id="sec_front_matter"' not in html

    def test_table_colspan_rowspan(self, merged_docx_path: str) -> None:
        html = convert_docx_to_html(merged_docx_path)
        assert 'colspan="2"' in html
        assert 'rowspan="2"' in html

    def test_table_anchor_uses_physical_order(self, multi_table_docx_path: str) -> None:
        html = convert_docx_to_html(multi_table_docx_path)
        first_idx = html.index('data-node-id="table_0"')
        second_idx = html.index('data-node-id="table_1"')
        assert first_idx < second_idx
        assert "第一张表" in html
        assert "第二张表" in html

    def test_no_crash_on_empty_input(self) -> None:
        with tempfile.NamedTemporaryFile(suffix=".docx", delete=False) as tmp:
            path = tmp.name
        from docx import Document
        Document().save(path)
        html = convert_docx_to_html(path)
        assert html.strip() == ""

    def test_section_number_prefix_from_section_title(self, simple_docx_path: str) -> None:
        """传入带编号前缀的章节标题时，原文 HTML 标题应同步显示编号。"""
        sections = [
            type("S", (), {"id": "sec1", "title": "§1 年度报告", "level": 1})(),
        ]
        html = convert_docx_to_html(simple_docx_path, sections)
        assert 'data-node-id="sec1"' in html
        assert '<span class="docx-list-number">§1</span>' in html
        assert "年度报告" in html
