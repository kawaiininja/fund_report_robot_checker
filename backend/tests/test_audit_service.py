"""audit_service：规则加载、持久化 replace 语义、端到端编排。"""
from datetime import date

from docx import Document

from app.models.models import ExtElementRule, ExtNamingRule, Fund, Report, UFAExtractionRun, UFAFieldValue
from app.services.ufa.audit_service import (
    AUDIT_CATEGORY,
    clear_audit_fields,
    extract_and_persist,
    load_audit_element_rules_from_db,
    load_audit_naming_rules_from_db,
    stage_workbook_path,
)


def _make_report_with_run(db):
    """构造一个基金 + 年报 + UFA 提取运行，返回 (report, run)。"""
    fund = Fund(code="513900", name="测试基金", type="股票型")
    db.add(fund)
    db.flush()
    report = Report(
        fund_id=fund.id,
        report_type="annual",
        period_end=date(2025, 12, 31),
        version="初稿",
        file_url="/uploads/x.docx",
        status="待审核",
    )
    db.add(report)
    db.flush()
    run = UFAExtractionRun(
        report_id=report.id,
        fund_code="513900",
        report_type="年报",
        period="2025",
        source_file="x.docx",
        status="success",
    )
    db.add(run)
    db.flush()
    db.commit()
    return report, run


def _make_audit_docx(path):
    doc = Document()
    doc.add_paragraph("进取一号私募证券投资基金")
    t = doc.add_table(rows=4, cols=3)
    rows = [
        ["资产负债表", "本年度", "上年度"],
        ["基金主代码", "018456", "018456"],
        ["货币资金", "1,000", "900"],
        ["银行存款", "2,000", "1,800"],
    ]
    for r, row in enumerate(rows):
        for c, val in enumerate(row):
            t.cell(r, c).text = val
    doc.save(str(path))
    return str(path)


def _seed_rules(db):
    db.add(ExtNamingRule(report_type="审计报告", keywords=["资产负债表", "货币资金"], table_names=["7.1 资产负债表"]))
    db.add(ExtElementRule(
        report_type="审计报告", table_name="7.1 资产负债表", total_cols="3",
        item_col="A", data_start_col="B", item_start_row=2,
        column_names=["本年度", "上年度"], split_col=None, split_keyword=None,
    ))
    db.commit()


class TestRuleLoading:
    def test_naming_rules_source_shape(self, db):
        _seed_rules(db)
        rules = load_audit_naming_rules_from_db(db)
        assert rules == [{"keyword": "资产负债表&货币资金", "names": ["7.1 资产负债表"]}]

    def test_element_rules_source_shape(self, db):
        _seed_rules(db)
        rules = load_audit_element_rules_from_db(db)
        assert rules == [{
            "keyword": "7.1 资产负债表", "col_count": 3, "project_col": "A",
            "data_start_col_idx": 2, "data_start_row": 2,
            "col_name_map": {2: "本年度", 3: "上年度"},
            "split_col": None, "split_keyword": None,
        }]

    def test_other_report_types_excluded(self, db):
        db.add(ExtNamingRule(report_type="年报", keywords=["x"], table_names=["y"]))
        db.commit()
        assert load_audit_naming_rules_from_db(db) == []


class TestExtractAndPersist:
    def test_end_to_end(self, db, tmp_path):
        _seed_rules(db)
        report, run = _make_report_with_run(db)
        path = _make_audit_docx(tmp_path / "audit.docx")

        result = extract_and_persist(db, report, [path])
        assert result["success"] is True
        assert result["files"][0]["fund_full_name"] == "进取一号私募证券投资基金"
        assert result["files"][0]["fund_code"] == "018456"
        assert result["fields_persisted"] == 6

        rows = db.query(UFAFieldValue).filter_by(category=AUDIT_CATEGORY).all()
        assert len(rows) == 6
        keys = {r.ufa_address for r in rows}
        assert "审计报告_7.1 资产负债表_货币资金_本年度" in keys
        # 阶段工作簿已落盘
        assert stage_workbook_path(report.id, "compress").is_file()

    def test_replace_semantics(self, db, tmp_path):
        _seed_rules(db)
        report, run = _make_report_with_run(db)
        path = _make_audit_docx(tmp_path / "audit.docx")
        extract_and_persist(db, report, [path])
        result = extract_and_persist(db, report, [path])
        assert result["fields_persisted"] == 6
        assert db.query(UFAFieldValue).filter_by(category=AUDIT_CATEGORY).count() == 6

    def test_no_rules_fails(self, db, tmp_path):
        report, run = _make_report_with_run(db)
        path = _make_audit_docx(tmp_path / "audit.docx")
        result = extract_and_persist(db, report, [path])
        assert result["success"] is False and "未配置" in result["message"]

    def test_clear(self, db, tmp_path):
        _seed_rules(db)
        report, run = _make_report_with_run(db)
        path = _make_audit_docx(tmp_path / "audit.docx")
        extract_and_persist(db, report, [path])
        assert clear_audit_fields(db, report) == 6
        assert db.query(UFAFieldValue).filter_by(category=AUDIT_CATEGORY).count() == 0
