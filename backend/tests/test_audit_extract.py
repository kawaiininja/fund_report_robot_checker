"""audit 库层：helpers + Word 表格提取（源语义回归）。"""
from docx import Document

from fund_extractor.audit import extract_audit_fund_name, extract_audit_one
from fund_extractor.audit.helpers import (
    build_dynamic_col_name_map,
    find_extraction_rule,
    merge_ab_columns,
    process_rows_v2,
    replace_year,
)


def _make_docx(path, paragraphs=(), tables=()):
    """tables: list of list[list[str]]（每个元素一张表的行x列）。"""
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


class TestReplaceYear:
    def test_basic(self):
        assert replace_year("2024年数据_2023年数据_2022年数据", "2024") == "本年数据_去年数据_前年数据"

    def test_empty_year_uses_last_year(self, monkeypatch):
        class FakeNow:
            year = 2025
        import fund_extractor.audit.helpers as h
        monkeypatch.setattr(h, "datetime", type("D", (), {"now": staticmethod(lambda: FakeNow())}))
        assert replace_year("2024年", "") == "本年"

    def test_bad_year_returns_text(self):
        assert replace_year("2024年", "abc") == "2024年"


class TestFindExtractionRule:
    RULES = [
        {"keyword": "资产负债表", "col_count": 4},
        {"keyword": "利润表", "col_count": "X"},
    ]

    def test_exact_col_count_first(self):
        assert find_extraction_rule("7.1 资产负债表", 4, self.RULES)["keyword"] == "资产负债表"

    def test_fallback_x(self):
        assert find_extraction_rule("7.2 利润表", 99, self.RULES)["col_count"] == "X"

    def test_no_match(self):
        assert find_extraction_rule("9.9 其他", 4, self.RULES) is None


class TestBuildDynamicColNameMap:
    def test_maps_from_data_start_col(self):
        rule = {"data_start_col_idx": 2, "col_name_map": {2: "本年度", 3: "上年度"}}
        assert build_dynamic_col_name_map(rule, 4) == {2: "本年度", 3: "上年度"}

    def test_truncates_to_base_names(self):
        rule = {"data_start_col_idx": 2, "col_name_map": {2: "本年度", 3: "上年度"}}
        assert build_dynamic_col_name_map(rule, 10) == {2: "本年度", 3: "上年度"}


class TestMergeAbColumns:
    def test_merge_and_delete_col(self):
        from openpyxl import Workbook
        wb = Workbook()
        ws = wb.active
        ws.append(["资", "产总计", 100])
        ws.append(["负债合计", None, 200])
        merge_ab_columns(ws)
        assert ws.cell(row=1, column=1).value == "资产总计"
        assert ws.cell(row=1, column=2).value == 100
        assert ws.cell(row=2, column=1).value == "负债合计"


class TestProcessRowsV2:
    def _sheet(self, rows):
        from openpyxl import Workbook
        wb = Workbook()
        ws = wb.active
        for row in rows:
            ws.append(row)
        return ws

    def test_basic_key_value(self):
        from openpyxl import Workbook
        src = self._sheet([
            ["项目", "本年度"],
            ["货币资金", "1,234.5"],
        ])
        wb = Workbook()
        target = wb.active
        n = process_rows_v2(src, "7.1 资产负债表", 1, 2, 2, {2: "本年度"}, target, key_prefix="审计报告_")
        assert n == 1
        assert list(target.iter_rows(values_only=True)) == [("审计报告_7.1 资产负债表_货币资金_本年度", 1234.5)]

    def test_code_row_keeps_text(self):
        from openpyxl import Workbook
        src = self._sheet([
            ["项目", "本年度"],
            ["基金主代码", "018456"],
        ])
        wb = Workbook()
        target = wb.active
        process_rows_v2(src, "7.1 资产负债表", 1, 2, 2, {2: "本年度"}, target, key_prefix="审计报告_")
        assert list(target.iter_rows(values_only=True)) == [("审计报告_7.1 资产负债表_基金主代码_本年度", "018456")]

    def test_duplicate_names_get_cn_suffix_when_not_skipped(self):
        from openpyxl import Workbook
        src = self._sheet([
            ["项目", "本年度"],
            ["股票投资", 1],
            ["股票投资", 2],
        ])
        wb = Workbook()
        target = wb.active
        process_rows_v2(src, "7.4 表", 1, 2, 3, {2: "本年度"}, target, key_prefix="审计报告_")
        keys = [r[0] for r in target.iter_rows(values_only=True)]
        assert keys == ["审计报告_7.4 表_股票投资一_本年度", "审计报告_7.4 表_股票投资二_本年度"]


class TestExtractAuditOne:
    def test_tables_to_sheets_and_fund_name(self, tmp_path):
        path = _make_docx(
            tmp_path / "audit.docx",
            paragraphs=["某某基金管理有限公司", "进取一号私募证券投资基金", "2024年度审计报告"],
            tables=[
                [["项目", "本年度"], ["货币资金", "1000"]],
                [["项目", "本期"], ["收入", "50"]],
            ],
        )
        wb, fund_name = extract_audit_one(path)
        assert fund_name == "进取一号私募证券投资基金"
        assert wb.sheetnames == ["表格1", "表格2"]
        assert [c.value for c in wb["表格1"][1]] == ["项目", "本年度"]
        assert wb["表格2"].cell(row=2, column=2).value == "50"

    def test_no_tables_returns_none(self, tmp_path):
        path = _make_docx(tmp_path / "empty.docx", paragraphs=["没有任何表格"])
        wb, fund_name = extract_audit_one(path)
        assert wb is None and fund_name == ""

    def test_fund_name_cut_at_first_chinese(self, tmp_path):
        path = _make_docx(tmp_path / "f.docx", paragraphs=["Audit of 华夏成长灵活配置混合型证券投资基金年报"])
        assert extract_audit_fund_name(path) == "华夏成长灵活配置混合型证券投资基金"
