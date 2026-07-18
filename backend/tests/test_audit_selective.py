"""selective_audit_one — 源 :1017-1074 语义回归。"""
from openpyxl import Workbook

from fund_extractor.audit.selective import selective_audit_one


def _wb(sheets: dict[str, list[list]]) -> Workbook:
    wb = Workbook()
    wb.remove(wb.active)
    for name, rows in sheets.items():
        ws = wb.create_sheet(title=name)
        for row in rows:
            ws.append(row)
    return wb


def test_keyword_match_and_rename():
    src = _wb({
        "表格1": [["7.1 资产负债表"], ["货币资金", "100"]],
        "表格2": [["其他内容"]],
    })
    rules = [{"keyword": "资产负债表&货币资金", "names": ["7.1 资产负债表"]}]
    target, alerts = selective_audit_one(src, rules)
    assert alerts == []
    assert target.sheetnames == ["7.1 资产负债表"]
    assert [c.value for c in target["7.1 资产负债表"][2]] == ["货币资金", "100"]


def test_fullwidth_keyword_normalization():
    src = _wb({"表格1": [["利润表(本期)"]]})
    rules = [{"keyword": "利润表（本期）", "names": ["7.2 利润表"]}]
    target, alerts = selective_audit_one(src, rules)
    assert target.sheetnames == ["7.2 利润表"]


def test_ambiguous_alert_when_more_sheets_than_names():
    src = _wb({
        "表格1": [["资产负债表"]],
        "表格2": [["资产负债表"]],
        "表格3": [["资产负债表"]],
    })
    rules = [{"keyword": "资产负债表", "names": ["7.1 资产负债表"]}]
    target, alerts = selective_audit_one(src, rules)
    assert len(alerts) == 1 and "3 个表格" in alerts[0]
    assert target.sheetnames == ["7.1 资产负债表"]


def test_duplicate_final_name_alert():
    src = _wb({"表格1": [["利润表"]], "表格2": [["利润表"]]})
    rules = [
        {"keyword": "利润表", "names": ["7.2 利润表", "7.2 利润表"]},
    ]
    target, alerts = selective_audit_one(src, rules)
    assert any("重复" in a for a in alerts)
    assert target.sheetnames == ["7.2 利润表"]


def test_illegal_sheet_name_chars_replaced():
    src = _wb({"表格1": [["净值"]]})
    rules = [{"keyword": "净值", "names": ["3.2 净值/增长率"]}]
    target, _ = selective_audit_one(src, rules)
    assert target.sheetnames == ["3.2 净值_增长率"]
