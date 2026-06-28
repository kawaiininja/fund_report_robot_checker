"""Shared fixtures for fund_extraction tests."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parents[2]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))


class MockReader:
    """Minimal reader stub backed by table dicts."""

    def __init__(self, tables: list[dict], paragraphs: list[dict] | None = None):
        self.file_path = Path("/tmp/mock_040001_annual.docx")
        self._tables = tables
        self._paragraphs = paragraphs or [
            {"text": "华安策略优选混合型证券投资基金2024年年度报告", "style": "", "level": 0}
        ]

    @property
    def paragraphs(self):
        return self._paragraphs

    @property
    def tables(self):
        return self._tables

    def iter_tables(self):
        yield from self._tables

    def table_full_text(self, table):
        from fund_extraction.normalize import clean_cell

        parts = []
        for row in table.get("rows") or []:
            parts.append(" ".join(clean_cell(c) for c in row))
        headers = table.get("headers") or []
        if headers:
            parts.insert(0, " ".join(clean_cell(c) for c in headers))
        return " ".join(parts)

    def table_rows_cells(self, table):
        from fund_extraction.normalize import clean_cell

        rows = []
        headers = table.get("headers") or []
        if headers:
            rows.append([clean_cell(c) for c in headers])
        for row in table.get("rows") or []:
            rows.append([clean_cell(c) for c in row])
        return rows

    def get_docx_tables_native(self):
        return []


@pytest.fixture
def meta_annual():
    return {
        "file_path": "/tmp/mock.docx",
        "file_name": "040001_annual_report.docx",
        "fund_code": "040001",
        "fund_name": "华安策略优选混合",
        "report_date": "2024-12-31",
        "fund_type": "主动权益类",
        "share_class": "A",
        "report_type": "年度报告",
    }


@pytest.fixture
def meta_q1():
    return {
        "file_path": "/tmp/mock.docx",
        "file_name": "040001_q1.docx",
        "fund_code": "040001",
        "fund_name": "华安策略优选混合",
        "report_date": "2024-03-31",
        "fund_type": "主动权益类",
        "share_class": "A",
        "report_type": "第1季度报告",
    }
