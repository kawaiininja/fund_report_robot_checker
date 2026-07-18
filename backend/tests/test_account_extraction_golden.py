"""L3 黄金基准：目标提取器输出与源 app_web_v4.py 基准输出全量一致。

基准来源：2026-07-18 在源项目环境对相同样本实跑 extract_account_data 的输出。
"""
import os

import openpyxl
import pytest

from fund_extractor.account.extractor import extract_account_data
from fund_extractor.account.rules import AccountRule


def _build_xlsx(path, sheets, formulas=None):
    """sheets: {name: [rows]}; formulas: {name: {cell: formula}}"""
    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    for name, rows in sheets.items():
        ws = wb.create_sheet(title=name)
        for r in rows:
            ws.append(r)
        if formulas and name in formulas:
            for cell, formula in formulas[name].items():
                ws[cell] = formula
    wb.save(path)


def _rule(**kw):
    base = dict(
        file_keyword="资产负债表",
        sheet_keyword="Sheet",
        table_name="资产负债表",
        header_rows=1,
        project_col="A",
        data_start_col="B",
        col_count="X",
        col_names=["期末数", "期初数"],
        share_handling="无",
        fund_code_source="文件名",
        fund_code_regex=r"(\d{6})",
        extract_mode="逐行",
    )
    base.update(kw)
    return AccountRule(**base)


# 每个 case: (case_name, files, file_formulas, rules, expected_data, expected_tables)
GOLDEN_CASES = [
    (
        "case1_row_fullwidth_dup_multisheet",
        {
            "513900 测试基金_资产负债表.xlsx": {
                "Sheet-1": [
                    ["项目", "期末数", "期初数"],
                    ["1、银行存款", 100.5, 90],
                    ["2、 清算备付金", 40, 35],
                    ["资产总计", 1, 2],
                ],
                "Sheet-2": [
                    ["项目", "期末数", "期初数"],
                    ["资产总计", 3, 4],
                ],
            }
        },
        None,
        [_rule()],
        {
            "513900": {
                "账务_资产负债表_1.银行存款_期初数": 90.0,
                "账务_资产负债表_1.银行存款_期末数": 100.5,
                "账务_资产负债表_2.清算备付金_期初数": 35.0,
                "账务_资产负债表_2.清算备付金_期末数": 40.0,
                "账务_资产负债表_资产总计2_期初数": 4.0,
                "账务_资产负债表_资产总计2_期末数": 3.0,
                "账务_资产负债表_资产总计_期初数": 2.0,
                "账务_资产负债表_资产总计_期末数": 1.0,
            }
        },
        {"资产负债表"},
    ),
    (
        "case2_summary_divisor_skip_text",
        {
            "513900 测试基金_资产负债表.xlsx": {
                "Sheet1": [
                    ["项目", "期末数", "期初数"],
                    ["A", 10, 20],
                    ["B", 30, 40],
                    ["C", "文本", None],
                ],
            }
        },
        None,
        [_rule(extract_mode="汇总/2")],
        {
            "513900": {
                "账务_资产负债表_合计_期初数": 30.0,
                "账务_资产负债表_合计_期末数": 20.0,
            }
        },
        {"资产负债表"},
    ),
    (
        "case3_fund_code_from_cell_content",
        {
            "报表_资产负债表.xlsx": {
                "Sheet1": [
                    ["基金代码：513900 项目", "期末数", "期初数"],
                    ["资产总计", 7, 8],
                ],
            }
        },
        None,
        [_rule(fund_code_source="表格内容")],
        {
            "513900": {
                "账务_资产负债表_资产总计_期初数": 8.0,
                "账务_资产负债表_资产总计_期末数": 7.0,
            }
        },
        {"资产负债表"},
    ),
    (
        "case4_formula_fallback_c2_div_c3_times_100",
        {
            "513900 测试基金_资产负债表.xlsx": {
                "Sheet1": [
                    ["项目", "期末数", "比率"],
                    ["A", 10, None],
                    ["B", 4, None],
                ],
            }
        },
        {
            "513900 测试基金_资产负债表.xlsx": {
                "Sheet1": {"C2": "=B2/B3*100"}
            }
        },
        [_rule(col_names=["期末数", "比率"])],
        {
            "513900": {
                "账务_资产负债表_A_期末数": 10.0,
                "账务_资产负债表_A_比率": 250.0,
                "账务_资产负债表_B_期末数": 4.0,
                "账务_资产负债表_B_比率": 0,
            }
        },
        {"资产负债表"},
    ),
    (
        "case5_keyword_priority_semicolon_and",
        {
            "513900 资产负债表_合并.xlsx": {
                "Sheet1": [
                    ["项目", "期末数", "期初数"],
                    ["资产总计", 9, 9],
                ],
            }
        },
        None,
        [
            _rule(file_keyword="资产负债表", table_name="宽松表"),
            _rule(file_keyword="资产负债表;合并", table_name="严格表"),
        ],
        {
            "513900": {
                "账务_严格表_资产总计_期初数": 9.0,
                "账务_严格表_资产总计_期末数": 9.0,
            }
        },
        {"严格表"},
    ),
]


@pytest.mark.parametrize(
    "case_name, files, file_formulas, rules, expected_data, expected_tables",
    GOLDEN_CASES,
)
def test_account_extraction_golden(
    tmp_path,
    case_name,
    files,
    file_formulas,
    rules,
    expected_data,
    expected_tables,
):
    file_paths = []
    for fname, sheets in files.items():
        p = tmp_path / fname
        formulas = file_formulas.get(fname) if file_formulas else None
        _build_xlsx(str(p), sheets, formulas)
        file_paths.append(str(p))

    result = extract_account_data(file_paths, rules)

    assert result.errors == []
    assert result.data == expected_data
    assert result.imported_tables == expected_tables
