"""Docx 读取封装。"""

from __future__ import annotations

from pathlib import Path

from .normalize import clean_cell


class DocxDocumentReader:
    def __init__(self, file_path: str | Path):
        self.file_path = Path(file_path)
        self._doc = None
        self._parsed: dict | None = None

    def load(self) -> dict:
        if self._parsed is not None:
            return self._parsed
        from app.services.docx_parser import parse_docx

        self._parsed = parse_docx(str(self.file_path))
        return self._parsed

    @property
    def paragraphs(self) -> list[dict]:
        return self.load().get("paragraphs") or []

    @property
    def tables(self) -> list[dict]:
        return self.load().get("tables") or []

    @property
    def raw_text(self) -> str:
        return self.load().get("raw_text") or ""

    @property
    def sections(self) -> list[dict]:
        return self.load().get("sections") or []

    def iter_tables(self):
        for t in self.tables:
            yield t

    def table_full_text(self, table: dict) -> str:
        parts = []
        headers = table.get("headers") or []
        if headers:
            parts.append(" ".join(clean_cell(c) for c in headers))
        for row in table.get("rows") or []:
            parts.append(" ".join(clean_cell(c) for c in row))
        return " ".join(parts)

    def table_rows_cells(self, table: dict) -> list[list[str]]:
        rows = []
        headers = table.get("headers") or []
        if headers:
            rows.append([clean_cell(c) for c in headers])
        for row in table.get("rows") or []:
            rows.append([clean_cell(c) for c in row])
        return rows

    def get_docx_tables_native(self):
        """返回 python-docx Table 列表（持有人等需按行遍历）。"""
        from docx import Document

        if self._doc is None:
            self._doc = Document(str(self.file_path))
        return list(self._doc.tables)
