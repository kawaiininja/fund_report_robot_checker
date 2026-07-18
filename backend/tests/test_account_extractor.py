"""账务数据提取器测试 — 合成工作簿，期望值由源 app_web_v4.py extract_account_data 语义推导。"""
import openpyxl
import pytest

from fund_extractor.account.extractor import (
    AccountExtractionResult,
    extract_account_data,
    strip_uuid_prefix,
)
from fund_extractor.account.rules import AccountRule


def _make_xlsx(path, sheet_name, header, rows):
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = sheet_name
    ws.append(header)
    for r in rows:
        ws.append(r)
    wb.save(path)


def _row_rule(**kw):
    base = dict(
        file_keyword="资产负债表",
        sheet_keyword="Sheet",
        table_name="资产负债表",
        header_rows=1,
        project_col="A",
        data_start_col="B",
        col_count="X",
        col_names=["期末数", "期初数"],
        fund_code_source="文件名",
        fund_code_regex=r"(\d{6})",
        extract_mode="逐行",
    )
    base.update(kw)
    return AccountRule(**base)


def test_strip_uuid_prefix():
    assert strip_uuid_prefix("ffb64536-1111-2222-3333-444444444444_513900 xx.xls") == "513900 xx.xls"
    assert strip_uuid_prefix("513900 xx.xlsx") == "513900 xx.xlsx"


def test_extract_row_mode_basic(tmp_path):
    p = tmp_path / "513900 测试基金_资产负债表.xlsx"
    _make_xlsx(p, "Sheet1", ["项目", "期末数", "期初数"], [
        ["资产总计", 100.5, 90],
        ["负债合计", 40, 35],
    ])
    result = extract_account_data([str(p)], [_row_rule()])
    assert result.errors == []
    assert "513900" in result.data
    assert result.data["513900"]["账务_资产负债表_资产总计_期末数"] == 100.5
    assert result.data["513900"]["账务_资产负债表_资产总计_期初数"] == 90
    assert result.data["513900"]["账务_资产负债表_负债合计_期末数"] == 40
    assert "资产负债表" in result.imported_tables


def test_extract_uuid_prefixed_filename(tmp_path):
    p = tmp_path / "ffb64536-1111-2222-3333-444444444444_513900 测试基金_资产负债表.xlsx"
    _make_xlsx(p, "Sheet1", ["项目", "期末数", "期初数"], [["资产总计", 1, 2]])
    result = extract_account_data([str(p)], [_row_rule()])
    assert "513900" in result.data


def test_extract_summary_mode_with_divisor(tmp_path):
    p = tmp_path / "513900 测试基金_资产负债表.xlsx"
    _make_xlsx(p, "Sheet1", ["项目", "期末数", "期初数"], [
        ["A", 10, 20],
        ["B", 30, 40],
        ["C", "文本", None],
    ])
    rule = _row_rule(extract_mode="汇总/2")
    result = extract_account_data([str(p)], [rule])
    assert result.data["513900"]["账务_资产负债表_合计_期末数"] == 20.0   # (10+30)/2
    assert result.data["513900"]["账务_资产负债表_合计_期初数"] == 30.0   # (20+40)/2


def test_extract_duplicate_keys_get_suffix(tmp_path):
    p = tmp_path / "513900 测试基金_资产负债表.xlsx"
    # 两个同名 sheet 拼接 → 同 key 第二次出现加序号 2
    wb = openpyxl.Workbook()
    ws1 = wb.active
    ws1.title = "Sheet-1"
    ws1.append(["项目", "期末数", "期初数"])
    ws1.append(["资产总计", 1, 2])
    ws2 = wb.create_sheet("Sheet-2")
    ws2.append(["项目", "期末数", "期初数"])
    ws2.append(["资产总计", 3, 4])
    p = tmp_path / "513900 测试基金_资产负债表.xlsx"
    wb.save(p)
    result = extract_account_data([str(p)], [_row_rule()])
    assert result.data["513900"]["账务_资产负债表_资产总计_期末数"] == 1
    assert result.data["513900"]["账务_资产负债表_资产总计2_期末数"] == 3


def test_extract_fund_code_from_cell_content(tmp_path):
    p = tmp_path / "报表_资产负债表.xlsx"  # 文件名无基金代码
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Sheet1"
    ws.append(["基金代码：513900 项目", "期末数", "期初数"])  # 前 5 行内容里找代码
    ws.append(["资产总计", 7, 8])
    p2 = tmp_path / "报表_资产负债表.xlsx"
    wb.save(p2)
    rule = _row_rule(fund_code_source="表格内容", header_rows=1)
    result = extract_account_data([str(p2)], [rule])
    assert "513900" in result.data
    assert result.data["513900"]["账务_资产负债表_资产总计_期末数"] == 7


def test_extract_no_matching_rule(tmp_path):
    p = tmp_path / "513900 利润表.xlsx"
    _make_xlsx(p, "Sheet1", ["项目", "数"], [["A", 1]])
    result = extract_account_data([str(p)], [_row_rule()])
    assert result.data == {}
    assert result.imported_tables == set()


def test_extract_keyword_priority_and_semicolon_and(tmp_path):
    p = tmp_path / "513900 资产负债表_合并.xlsx"
    _make_xlsx(p, "Sheet1", ["项目", "期末数", "期初数"], [["资产总计", 9, 9]])
    loose = _row_rule(file_keyword="资产负债表", table_name="宽松表")
    strict = _row_rule(file_keyword="资产负债表;合并", table_name="严格表")
    # 多关键词（AND）规则优先
    result = extract_account_data([str(p)], [loose, strict])
    assert "严格表" in result.imported_tables
    assert "宽松表" not in result.imported_tables
    assert result.data["513900"]["账务_严格表_资产总计_期末数"] == 9


def test_extract_formula_fallback(tmp_path):
    # data_only=True 时公式无缓存值 → 回退公式模式计算 =C2/C3*100
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Sheet1"
    ws.append(["项目", "期末数", "比率"])
    ws.append(["A", 10, None])
    ws.append(["B", 4, None])
    ws["C2"] = "=B2/B3*100"
    # 删除缓存值：openpyxl 写公式后无缓存值，data_only 读取得 None —— 正好模拟
    p = tmp_path / "513900 测试基金_资产负债表.xlsx"
    wb.save(p)
    rule = _row_rule(col_names=["期末数", "比率"])
    result = extract_account_data([str(p)], [rule])
    assert result.data["513900"]["账务_资产负债表_A_比率"] == 250.0
