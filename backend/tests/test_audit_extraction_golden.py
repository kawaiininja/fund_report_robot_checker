"""审计报告提取 L3 黄金基准 — 合成 docx 端到端（extract→selective→compress）。"""
from docx import Document

from fund_extractor.audit import compress_audit_one, extract_audit_one, selective_audit_one


def _build_docx(path, paragraphs, tables):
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


def _run_pipeline(path, naming_rules, element_rules, report_year="2024"):
    raw_wb, fund_full_name = extract_audit_one(path)
    assert raw_wb is not None
    selective_wb, alerts = selective_audit_one(raw_wb, naming_rules)
    out = compress_audit_one(selective_wb, element_rules, report_year=report_year)
    return fund_full_name, alerts, out


NAMING_71 = [{"keyword": "资产负债表&货币资金", "names": ["7.1 资产负债表"]}]
ELEMENT_71 = [{
    "keyword": "7.1 资产负债表", "col_count": 3, "project_col": "A",
    "data_start_col_idx": 2, "data_start_row": 2,
    "col_name_map": {2: "本年度", 3: "上年度"}, "split_col": None, "split_keyword": None,
}]


def test_golden_basic(tmp_path):
    path = _build_docx(
        tmp_path / "audit.docx",
        ["进取一号私募证券投资基金"],
        [[["7.1 资产负债表", "本年度", "上年度"],
          ["基金主代码", "018456", "018456"],
          ["货币资金", "1,000.5", "900"],
          ["结算备付金", "50", "40"]]],
    )
    fund_name, alerts, out = _run_pipeline(path, NAMING_71, ELEMENT_71)
    assert fund_name == "进取一号私募证券投资基金"
    assert alerts == []
    assert out["fund_code"] == "018456"
    assert out["unmatched"] == []
    assert out["data"] == {
        "审计报告_7.1 资产负债表_基金主代码_本年度": "018456",
        "审计报告_7.1 资产负债表_基金主代码_上年度": "018456",
        "审计报告_7.1 资产负债表_货币资金_本年度": 1000.5,
        "审计报告_7.1 资产负债表_货币资金_上年度": 900,
        "审计报告_7.1 资产负债表_结算备付金_本年度": 50,
        "审计报告_7.1 资产负债表_结算备付金_上年度": 40,
    }


NAMING_72 = [{"keyword": "利润表&收入", "names": ["7.2 利润表"]}]
ELEMENT_72 = [{
    "keyword": "7.2 利润表", "col_count": 2, "project_col": "A",
    "data_start_col_idx": 2, "data_start_row": 2,
    "col_name_map": {2: "金额"}, "split_col": "A", "split_keyword": "上年度",
}]


def test_golden_split_year_suffix(tmp_path):
    path = _build_docx(
        tmp_path / "audit.docx",
        ["进取二号私募证券投资基金"],
        [[["7.2 利润表", "金额"],
          ["收入", "100"],
          ["上年度", ""],
          ["收入", "80"]]],
    )
    fund_name, alerts, out = _run_pipeline(path, NAMING_72, ELEMENT_72)
    assert fund_name == "进取二号私募证券投资基金"
    assert alerts == []
    assert out["unmatched"] == []
    assert out["data"] == {
        "审计报告_7.2 利润表_收入_金额本年度": 100,
        "审计报告_7.2 利润表_收入_金额上年度": 80,
    }


NAMING_73 = [{"keyword": "净资产变动表", "names": ["7.3 净资产变动表-本期", "7.3 净资产变动表-上期"]}]
ELEMENT_73 = [{
    "keyword": "7.3 净资产变动表", "col_count": 2, "project_col": "A",
    "data_start_col_idx": 2, "data_start_row": 2,
    "col_name_map": {2: "金额"}, "split_col": "B", "split_keyword": "上年度",
}]


def test_golden_73_current_prior_merge(tmp_path):
    path = _build_docx(
        tmp_path / "audit.docx",
        ["进取三号私募证券投资基金"],
        [
            [["7.3 净资产变动表", "金额"], ["期初净资产", "1000"]],
            [["7.3 净资产变动表", "金额"], ["期初净资产", "900"]],
        ],
    )
    fund_name, alerts, out = _run_pipeline(path, NAMING_73, ELEMENT_73)
    assert fund_name == "进取三号私募证券投资基金"
    assert alerts == []
    assert out["unmatched"] == []
    assert out["data"] == {
        "审计报告_7.3 净资产变动表_期初净资产_金额本年度": 1000,
        "审计报告_7.3 净资产变动表_期初净资产_金额上年度": 900,
    }


def test_golden_ambiguous_alert(tmp_path):
    naming = [{"keyword": "资产负债表", "names": ["7.1 资产负债表"]}]
    path = _build_docx(
        tmp_path / "audit.docx",
        ["进取四号私募证券投资基金"],
        [
            [["资产负债表", "本年度", "上年度"], ["基金主代码", "111111", "111111"]],
            [["资产负债表", "本年度", "上年度"], ["基金主代码", "222222", "222222"]],
            [["资产负债表", "本年度", "上年度"], ["基金主代码", "333333", "333333"]],
        ],
    )
    fund_name, alerts, out = _run_pipeline(path, naming, ELEMENT_71)
    assert fund_name == "进取四号私募证券投资基金"
    assert len(alerts) == 1 and "3 个表格" in alerts[0]
    assert out["fund_code"] == "111111"
    assert "审计报告_7.1 资产负债表_基金主代码_本年度" in out["data"]
    assert "222222" not in out["data"].values()
    assert "333333" not in out["data"].values()


NAMING_UNMATCHED = [
    {"keyword": "资产负债表&货币资金", "names": ["7.1 资产负债表"]},
    {"keyword": "无规则表", "names": ["8.8 无规则表"]},
]


def test_golden_unmatched_sheet(tmp_path):
    path = _build_docx(
        tmp_path / "audit.docx",
        ["进取五号私募证券投资基金"],
        [
            [["7.1 资产负债表", "本年度", "上年度"],
             ["基金主代码", "018456", "018456"],
             ["货币资金", "1,000", "900"]],
            [["8.8 无规则表", "数值"], ["某项目", "100"]],
        ],
    )
    fund_name, alerts, out = _run_pipeline(path, NAMING_UNMATCHED, ELEMENT_71)
    assert fund_name == "进取五号私募证券投资基金"
    assert alerts == []
    assert out["fund_code"] == "018456"
    assert out["unmatched"] == ["8.8 无规则表(列数=2)"]
    assert "审计报告_7.1 资产负债表_基金主代码_本年度" in out["data"]
