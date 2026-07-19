"""审计报告提取 L3 黄金基准 — 合成 docx 端到端（extract→selective→compress）。"""
import pytest
from docx import Document

from fund_extractor.audit import compress_audit_one, extract_audit_one, selective_audit_one


def _build_docx(path, paragraphs, tables):
    """构造合成 docx：paragraphs 为段落文本列表，tables 为二维列表。"""
    doc = Document()
    for p in paragraphs:
        doc.add_paragraph(p)
    for table_rows in tables:
        t = doc.add_table(rows=len(table_rows), cols=len(table_rows[0]))
        for r, row in enumerate(table_rows):
            for c, val in enumerate(row):
                t.cell(r, c).text = val
    doc.save(str(path))
    return str(path)


def _run_pipeline(path, case):
    """运行 extract→selective→compress 完整流水线。"""
    raw_wb, fund_full_name = extract_audit_one(path)
    assert raw_wb is not None
    selective_wb, alerts = selective_audit_one(raw_wb, case["naming_rules"])
    out = compress_audit_one(
        selective_wb, case["element_rules"], report_year=case.get("report_year", "2024")
    )
    return fund_full_name, alerts, out


NAMING_71 = [{"keyword": "资产负债表&货币资金", "names": ["7.1 资产负债表"]}]
ELEMENT_71 = [{
    "keyword": "7.1 资产负债表", "col_count": 3, "project_col": "A",
    "data_start_col_idx": 2, "data_start_row": 2,
    "col_name_map": {2: "本年度", 3: "上年度"}, "split_col": None, "split_keyword": None,
}]

NAMING_72 = [{"keyword": "利润表&收入", "names": ["7.2 利润表"]}]
ELEMENT_72 = [{
    "keyword": "7.2 利润表", "col_count": 2, "project_col": "A",
    "data_start_col_idx": 2, "data_start_row": 2,
    "col_name_map": {2: "金额"}, "split_col": "A", "split_keyword": "上年度",
}]

NAMING_73 = [{"keyword": "净资产变动表", "names": ["7.3 净资产变动表-本期", "7.3 净资产变动表-上期"]}]
ELEMENT_73 = [{
    "keyword": "7.3 净资产变动表", "col_count": 2, "project_col": "A",
    "data_start_col_idx": 2, "data_start_row": 2,
    "col_name_map": {2: "金额"}, "split_col": "B", "split_keyword": "上年度",
}]

NAMING_UNMATCHED = [
    {"keyword": "资产负债表&货币资金", "names": ["7.1 资产负债表"]},
    {"keyword": "无规则表", "names": ["8.8 无规则表"]},
]

GOLDEN_CASES = [
    {
        "case_name": "golden_basic",
        "paragraphs": ["进取一号私募证券投资基金"],
        "tables": [
            [["7.1 资产负债表", "本年度", "上年度"],
             ["基金主代码", "018456", "018456"],
             ["货币资金", "1,000.5", "900"],
             ["结算备付金", "50", "40"]],
        ],
        "naming_rules": NAMING_71,
        "element_rules": ELEMENT_71,
        "expected_fund_name": "进取一号私募证券投资基金",
        "expected_alerts": [],
        "expected_fund_code": "018456",
        "expected_unmatched": [],
        "expected_data": {
            "审计报告_7.1 资产负债表_基金主代码_本年度": "018456",
            "审计报告_7.1 资产负债表_基金主代码_上年度": "018456",
            "审计报告_7.1 资产负债表_货币资金_本年度": 1000.5,
            "审计报告_7.1 资产负债表_货币资金_上年度": 900,
            "审计报告_7.1 资产负债表_结算备付金_本年度": 50,
            "审计报告_7.1 资产负债表_结算备付金_上年度": 40,
        },
    },
    {
        "case_name": "golden_split_year_suffix",
        "paragraphs": ["进取二号私募证券投资基金"],
        "tables": [
            [["7.2 利润表", "金额"],
             ["收入", "100"],
             ["上年度", ""],
             ["收入", "80"]],
        ],
        "naming_rules": NAMING_72,
        "element_rules": ELEMENT_72,
        "expected_fund_name": "进取二号私募证券投资基金",
        "expected_alerts": [],
        "expected_unmatched": [],
        "expected_data": {
            "审计报告_7.2 利润表_收入_金额本年度": 100,
            "审计报告_7.2 利润表_收入_金额上年度": 80,
        },
    },
    {
        "case_name": "golden_73_current_prior_merge",
        "paragraphs": ["进取三号私募证券投资基金"],
        "tables": [
            [["7.3 净资产变动表", "金额"], ["期初净资产", "1000"]],
            [["7.3 净资产变动表", "金额"], ["期初净资产", "900"]],
        ],
        "naming_rules": NAMING_73,
        "element_rules": ELEMENT_73,
        "expected_fund_name": "进取三号私募证券投资基金",
        "expected_alerts": [],
        "expected_unmatched": [],
        "expected_data": {
            "审计报告_7.3 净资产变动表_期初净资产_金额本年度": 1000,
            "审计报告_7.3 净资产变动表_期初净资产_金额上年度": 900,
        },
    },
    {
        "case_name": "golden_ambiguous_alert",
        "paragraphs": ["进取四号私募证券投资基金"],
        "tables": [
            [["资产负债表", "本年度", "上年度"], ["基金主代码", "111111", "111111"]],
            [["资产负债表", "本年度", "上年度"], ["基金主代码", "222222", "222222"]],
            [["资产负债表", "本年度", "上年度"], ["基金主代码", "333333", "333333"]],
        ],
        "naming_rules": [{"keyword": "资产负债表", "names": ["7.1 资产负债表"]}],
        "element_rules": ELEMENT_71,
        "expected_fund_name": "进取四号私募证券投资基金",
        "expected_alert_count": 1,
        "expected_alert_substring": "3 个表格",
        "expected_fund_code": "111111",
        "expected_data_key": "审计报告_7.1 资产负债表_基金主代码_本年度",
        "expected_values_absent": ["222222", "333333"],
    },
    {
        "case_name": "golden_unmatched_sheet",
        "paragraphs": ["进取五号私募证券投资基金"],
        "tables": [
            [["7.1 资产负债表", "本年度", "上年度"],
             ["基金主代码", "018456", "018456"],
             ["货币资金", "1,000", "900"]],
            [["8.8 无规则表", "数值"], ["某项目", "100"]],
        ],
        "naming_rules": NAMING_UNMATCHED,
        "element_rules": ELEMENT_71,
        "expected_fund_name": "进取五号私募证券投资基金",
        "expected_alerts": [],
        "expected_fund_code": "018456",
        "expected_unmatched": ["8.8 无规则表(列数=2)"],
        "expected_data_key": "审计报告_7.1 资产负债表_基金主代码_本年度",
    },
]


@pytest.mark.parametrize("case", GOLDEN_CASES, ids=[c["case_name"] for c in GOLDEN_CASES])
def test_audit_extraction_golden(tmp_path, case):
    path = _build_docx(
        tmp_path / "audit.docx",
        case["paragraphs"],
        case["tables"],
    )
    fund_name, alerts, out = _run_pipeline(path, case)

    assert fund_name == case["expected_fund_name"]

    if "expected_alerts" in case:
        assert alerts == case["expected_alerts"]
    if "expected_alert_count" in case:
        assert len(alerts) == case["expected_alert_count"]
    if "expected_alert_substring" in case:
        assert any(case["expected_alert_substring"] in a for a in alerts)

    if "expected_fund_code" in case:
        assert out["fund_code"] == case["expected_fund_code"]
    if "expected_unmatched" in case:
        assert out["unmatched"] == case["expected_unmatched"]

    if "expected_data" in case:
        assert out["data"] == case["expected_data"]
    if "expected_data_key" in case:
        assert case["expected_data_key"] in out["data"]
    if "expected_values_absent" in case:
        for val in case["expected_values_absent"]:
            assert val not in out["data"].values()
