"""compress_audit_one — 源 compress_one 审计分支（:1465-1674）语义回归。"""
from openpyxl import Workbook

from fund_extractor.audit.compress import compress_audit_one


def _wb(sheets: dict[str, list[list]]) -> Workbook:
    wb = Workbook()
    wb.remove(wb.active)
    for name, rows in sheets.items():
        ws = wb.create_sheet(title=name)
        for row in rows:
            ws.append(row)
    return wb


RULES_71 = {
    "keyword": "7.1 资产负债表", "col_count": 3, "project_col": "A",
    "data_start_col_idx": 2, "data_start_row": 2,
    "col_name_map": {2: "本年度", 3: "上年度"}, "split_col": None, "split_keyword": None,
}


def test_basic_compress_and_sort():
    src = _wb({
        "7.1 资产负债表": [
            ["项目", "本年度", "上年度"],
            ["基金主代码", "018456", "018456"],
            ["货币资金", "1,000", "900"],
        ],
    })
    out = compress_audit_one(src, [RULES_71], report_year="2024")
    assert out["report_type"] == "审计报告"
    assert out["fund_code"] == "018456"
    assert out["unmatched"] == []
    assert out["data"]["审计报告_7.1 资产负债表_货币资金_本年度"] == 1000
    assert out["data"]["审计报告_7.1 资产负债表_货币资金_上年度"] == 900
    assert out["data"]["审计报告_7.1 资产负债表_基金主代码_本年度"] == "018456"
    # 汇总 sheet 表头
    assert [c.value for c in out["wb"]["汇总"][1]] == ["项目定位", "数据"]


def test_unmatched_sheet_reported():
    src = _wb({"9.9 未知表": [["a", "b"]]})
    out = compress_audit_one(src, [RULES_71])
    assert out["unmatched"] == ["9.9 未知表(列数=2)"]
    assert out["data"] == {}


def test_split_table_year_suffix():
    rules = [{
        "keyword": "7.2 利润表", "col_count": 2, "project_col": "A",
        "data_start_col_idx": 2, "data_start_row": 2,
        "col_name_map": {2: "金额"}, "split_col": "A", "split_keyword": "上年度",
    }]
    src = _wb({
        "7.2 利润表": [
            ["项目", "金额"],
            ["收入", "100"],
            ["上年度", None],
            ["收入", "80"],
        ],
    })
    out = compress_audit_one(src, rules)
    assert out["data"]["审计报告_7.2 利润表_收入_金额本年度"] == 100
    assert out["data"]["审计报告_7.2 利润表_收入_金额上年度"] == 80


def test_73_current_prior_merge():
    rules = [{
        "keyword": "7.3 净资产变动表", "col_count": 2, "project_col": "A",
        "data_start_col_idx": 2, "data_start_row": 2,
        "col_name_map": {2: "金额"}, "split_col": "B", "split_keyword": "上年度",
    }]
    src = _wb({
        "7.3 净资产变动表-本期": [
            ["项目", "金额"],
            ["期初净资产", "1000"],
        ],
        "7.3 净资产变动表-上期": [
            ["项目", "金额"],
            ["期初净资产", "900"],
        ],
    })
    out = compress_audit_one(src, rules)
    assert out["data"]["审计报告_7.3 净资产变动表_期初净资产_金额本年度"] == 1000
    assert out["data"]["审计报告_7.3 净资产变动表_期初净资产_金额上年度"] == 900


def test_replace_year_in_keys():
    src = _wb({
        "7.1 资产负债表": [
            ["项目", "本年度"],
            ["2024年货币资金", "100"],
        ],
    })
    rules = [dict(RULES_71, col_count=2, col_name_map={2: "本年度"})]
    out = compress_audit_one(src, rules, report_year="2024")
    assert "审计报告_7.1 资产负债表_本年货币资金_本年度" in out["data"]
