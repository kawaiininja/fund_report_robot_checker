"""excel 工具：资产负债表拼接 / 公式求值 / 双模式打开。"""
import openpyxl
import pytest

from fund_extractor.account.excel_utils import (
    eval_excel_formula,
    merge_balance_sheet_rows,
    open_account_workbook,
)


class _FakeSheet:
    """duck-type xlrd sheet：ncols/nrows/cell_value。"""

    def __init__(self, rows):
        self._rows = rows
        self.ncols = max(len(r) for r in rows)
        self.nrows = len(rows)

    def cell_value(self, r, c):
        row = self._rows[r]
        return row[c] if c < len(row) else ""


class _FakeXlrdWb:
    def __init__(self, rows):
        self._sheet = _FakeSheet(rows)

    def sheet_by_index(self, i):
        return self._sheet


def _balance_rows():
    # 6 列布局：A/B/C 左栏，D/E/F 右栏；右栏从第 6 行（索引 5）开始拼到左栏下方
    rows = [["项目", "行次", "期末", "项目", "行次", "期末"]]  # row0 表头
    for i in range(1, 5):
        rows.append([f"左{i}", i, i * 10, "", "", ""])
    rows.append(["左5", 5, 50, "右5", 5, 55])
    rows.append(["左6", 6, 60, "右6", 6, 66])
    return rows


def test_merge_balance_sheet_rows_appends_right_column():
    merged = merge_balance_sheet_rows(_FakeXlrdWb(_balance_rows()))
    # 左栏 7 行 + 右栏非空 2 行（右5、右6）
    assert len(merged) == 9
    assert merged[0] == ["项目", "行次", "期末"]
    assert merged[5] == ["左5", 5, 50]
    assert merged[7] == ["右5", 5, 55]
    assert merged[8] == ["右6", 6, 66]
    # 右栏索引 1-4 为空，不追加
    assert all(r[0] != "" for r in merged)


def test_eval_excel_formula():
    wb = openpyxl.Workbook()
    ws = wb.active
    ws["C4"] = 10
    ws["C16"] = 4
    assert eval_excel_formula("=C4/C16*100", ws) == 250.0
    assert eval_excel_formula("=C4+C16", ws) == 14.0
    assert eval_excel_formula("=C4-C16", ws) == 6.0
    assert eval_excel_formula("=C4*C16", ws) == 40.0
    # 引用空单元格按 0 处理
    assert eval_excel_formula("=C4+Z99", ws) == 10.0
    # 无法解析返回 None
    assert eval_excel_formula("=SUM(C4:C16)", ws) is None


def test_open_account_workbook_xlsx(tmp_path):
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "数据"
    ws["A1"] = "项目"
    ws["B2"] = 42
    p = tmp_path / "513900 测试_资产负债表.xls"  # 后缀 .xls 但内容是 xlsx 不行——用真 xlsx
    p = tmp_path / "513900 测试.xlsx"
    wb.save(p)
    wb_val, wb_formula = open_account_workbook(str(p))
    assert "数据" in wb_val.sheetnames
    assert wb_val["数据"]["B2"].value == 42
    assert wb_formula is not None
    wb_val.close()
    wb_formula.close()
