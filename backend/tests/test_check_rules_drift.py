"""check_rules_drift 漂移校验测试。"""
from pathlib import Path

import openpyxl

from app.models.models import ReconCurrentRule
from app.routers.reconciliation_rules_excel import SHEET_CONFIGS as RECON_SHEETS
from scripts.check_rules_drift import (
    compare_sheet,
    normalize_cell,
    rows_from_db,
    rows_from_worksheet,
    run_check,
)


def _write_xlsx(path: Path, sheet: str, header: list[str], rows: list[tuple]) -> Path:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = sheet
    ws.append(header)
    for row in rows:
        ws.append(list(row))
    wb.save(path)
    return path


class TestNormalizeCell:
    def test_scalar_forms(self):
        assert normalize_cell(None) == ""
        assert normalize_cell(18.0) == "18"
        assert normalize_cell(2.5) == "2.5"
        assert normalize_cell("  资产总计  ") == "资产总计"
        assert normalize_cell(True) == "是"
        assert normalize_cell(False) == "否"


class TestRowsFromDb:
    def test_export_shape(self, db):
        db.add(ReconCurrentRule(rule_no="G-001", formula="[A] == [B]"))
        db.commit()
        header, rows = rows_from_db(db, RECON_SHEETS["当期勾稽"])
        assert "序号" in header and "勾稽公式" in header
        assert sum(rows.values()) == 1
        row = next(iter(rows))
        assert "G-001" in row and "[A] == [B]" in row


class TestCompareSheet:
    def test_clean_when_identical(self, db, tmp_path):
        db.add(ReconCurrentRule(rule_no="G-001", formula="[A] == [B]"))
        db.commit()
        header, rows = rows_from_db(db, RECON_SHEETS["当期勾稽"])
        xlsx = _write_xlsx(tmp_path / "rules.xlsx", "当期勾稽", header, list(rows.elements()))
        wb = openpyxl.load_workbook(xlsx)

        drift = compare_sheet(db, "rules.xlsx", "当期勾稽", RECON_SHEETS["当期勾稽"], wb)
        assert not drift.has_drift
        assert drift.xlsx_count == 1 and drift.db_count == 1

    def test_detects_row_only_in_xlsx(self, db, tmp_path):
        db.add(ReconCurrentRule(rule_no="G-001", formula="[A] == [B]"))
        db.commit()
        header, rows = rows_from_db(db, RECON_SHEETS["当期勾稽"])
        extra = tuple("仅xlsx" if h == "序号" else c for h, c in zip(header, next(iter(rows))))
        xlsx = _write_xlsx(tmp_path / "rules.xlsx", "当期勾稽", header, [*rows.elements(), extra])
        wb = openpyxl.load_workbook(xlsx)

        drift = compare_sheet(db, "rules.xlsx", "当期勾稽", RECON_SHEETS["当期勾稽"], wb)
        assert drift.has_drift
        assert len(drift.only_in_xlsx) == 1 and not drift.only_in_db

    def test_missing_sheet_is_drift(self, db, tmp_path):
        xlsx = _write_xlsx(tmp_path / "rules.xlsx", "别的sheet", ["序号"], [])
        wb = openpyxl.load_workbook(xlsx)
        drift = compare_sheet(db, "rules.xlsx", "当期勾稽", RECON_SHEETS["当期勾稽"], wb)
        assert drift.has_drift and "缺少 sheet" in drift.error


class TestRunCheck:
    def test_missing_xlsx_file_reported(self, db, tmp_path):
        results = run_check(db, tmp_path)
        assert results and all(r.has_drift for r in results)
        assert any("权威 xlsx 缺失" in r.error for r in results)
