"""审计导出端点测试。fixture 用法镜像 test_audit_data_api.py。"""
import io

import openpyxl
import pytest
from docx import Document

from app.models.models import ExtElementRule, ExtNamingRule
from tests.test_audit_service import _make_report_with_run


@pytest.fixture
def auth_headers():
    return {}


def _docx_bytes():
    doc = Document()
    doc.add_paragraph("进取一号私募证券投资基金")
    t = doc.add_table(rows=4, cols=3)
    rows = [
        ["项目", "本年度", "上年度"],
        ["基金主代码", "513900", "513900"],
        ["货币资金", "1,000", "900"],
        ["银行存款", "2,000", "1,800"],
    ]
    for r, row in enumerate(rows):
        for c, val in enumerate(row):
            t.cell(r, c).text = val
    buf = io.BytesIO()
    doc.save(buf)
    buf.seek(0)
    return buf.read()


def _seed_rules(db):
    db.add(ExtNamingRule(report_type="审计报告", keywords=["货币资金"], table_names=["7.1 资产负债表"]))
    db.add(ExtElementRule(report_type="审计报告", table_name="7.1 资产负债表", total_cols="3",
                          item_col="A", data_start_col="B", item_start_row=2,
                          column_names=["本年度", "上年度"], split_col=None, split_keyword=None))
    db.commit()


def _upload(client, db, headers):
    _seed_rules(db)
    report, run = _make_report_with_run(db)
    client.post(f"/api/reports/{report.id}/audit-files",
                files=[("files", ("audit.docx", _docx_bytes(), "application/octet-stream"))],
                headers=headers)
    return report


def test_fields_export_xlsx(client, db, auth_headers):
    report = _upload(client, db, auth_headers)
    res = client.get(f"/api/reports/{report.id}/audit-fields/export?format=xlsx", headers=auth_headers)
    assert res.status_code == 200
    wb = openpyxl.load_workbook(io.BytesIO(res.content))
    rows = list(wb.active.iter_rows(values_only=True))
    assert rows[0] == ("UFA地址", "原始值", "数值")
    keys = {r[0] for r in rows[1:]}
    assert "审计报告_7.1 资产负债表_货币资金_本年度" in keys


def test_fields_export_csv(client, db, auth_headers):
    report = _upload(client, db, auth_headers)
    res = client.get(f"/api/reports/{report.id}/audit-fields/export?format=csv", headers=auth_headers)
    assert res.status_code == 200
    assert "审计报告_7.1 资产负债表_货币资金_本年度" in res.content.decode("utf-8-sig")


def test_stage_export(client, db, auth_headers):
    report = _upload(client, db, auth_headers)
    for stage in ("raw", "selective", "compress"):
        res = client.get(f"/api/reports/{report.id}/audit-extract/export?stage={stage}", headers=auth_headers)
        assert res.status_code == 200, stage
        wb = openpyxl.load_workbook(io.BytesIO(res.content))
        assert wb.sheetnames
    # compress 含汇总 sheet 与提取 key
    res = client.get(f"/api/reports/{report.id}/audit-extract/export?stage=compress", headers=auth_headers)
    wb = openpyxl.load_workbook(io.BytesIO(res.content))
    keys = {r[0] for r in wb["汇总"].iter_rows(values_only=True)}
    assert "审计报告_7.1 资产负债表_货币资金_本年度" in keys


def test_stage_export_404_before_upload(client, db, auth_headers):
    report, run = _make_report_with_run(db)
    res = client.get(f"/api/reports/{report.id}/audit-extract/export?stage=raw", headers=auth_headers)
    assert res.status_code == 404


def test_stage_export_bad_stage_422(client, db, auth_headers):
    report, run = _make_report_with_run(db)
    res = client.get(f"/api/reports/{report.id}/audit-extract/export?stage=bogus", headers=auth_headers)
    assert res.status_code == 422
