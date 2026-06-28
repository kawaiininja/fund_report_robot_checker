import sqlite3
from pathlib import Path

from fund_extraction.exporters import save_to_excel, save_to_sqlite
from fund_extraction.models import BasicInfo, DocumentExtractionResult, FundExpenseRow

import pytest


@pytest.fixture
def sample_doc():
    return DocumentExtractionResult(
        file_path="/tmp/t.docx",
        source="merged",
        basic_info=BasicInfo(
            file_path="/tmp/t.docx",
            file_name="t.docx",
            fund_code="040001",
            fund_name="测试",
            report_date="2024-12-31",
            fund_type="主动权益类",
            report_type="年度报告",
        ),
        fund_expenses=[
            FundExpenseRow(
                fund_code="040001",
                expense_type="管理费",
                amount="100.00",
                amount_prev="90.00",
            )
        ],
    )


def test_sqlite_export(tmp_path, sample_doc):
    db = save_to_sqlite([sample_doc], tmp_path / "fund_data_v2.db")
    conn = sqlite3.connect(str(db))
    cur = conn.execute("SELECT COUNT(*) FROM basic_info")
    assert cur.fetchone()[0] == 1
    cur = conn.execute("SELECT COUNT(*) FROM fund_expenses")
    assert cur.fetchone()[0] == 1
    conn.close()


def test_excel_export(tmp_path, sample_doc):
    path = save_to_excel([sample_doc], tmp_path / "fund_data_v2.xlsx")
    assert path.exists()
    assert path.stat().st_size > 0
