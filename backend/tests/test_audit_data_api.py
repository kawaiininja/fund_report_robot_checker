"""audit_data 路由测试。fixture/客户端用法镜像 test_account_data_api.py。"""
import io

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


def test_upload_success(client, db, auth_headers, monkeypatch):
    _seed_rules(db)
    report, run = _make_report_with_run(db)
    # 模拟「无审计勾稽规则」场景：rules_manager 单例加载的是真实 DB 规则
    from app.services.ufa.rules_manager import get_ufa_rules_manager
    manager = get_ufa_rules_manager()
    monkeypatch.setattr(manager, "get_reconciliation_rules", lambda scope: [])
    res = client.post(f"/api/reports/{report.id}/audit-files",
                      files=[("files", ("audit.docx", _docx_bytes(), "application/vnd.openxmlformats-officedocument.wordprocessingml.document"))],
                      headers=auth_headers)
    assert res.status_code == 200
    body = res.json()
    assert body["success"] is True and body["fields_persisted"] == 6
    assert body["files"][0]["fund_matched"] is True
    assert body["audit_recon"] is None  # 无审计勾稽规则 → None


def test_upload_report_not_found(client, auth_headers):
    import uuid
    res = client.post(f"/api/reports/{uuid.uuid4()}/audit-files",
                      files=[("files", ("a.docx", _docx_bytes(), "application/octet-stream"))],
                      headers=auth_headers)
    assert res.status_code == 404


def test_upload_no_extract_run_409(client, db, auth_headers):
    _seed_rules(db)
    fund_report, _run = _make_report_with_run(db)
    # 删掉 run 模拟无提取
    from app.models.models import UFAExtractionRun
    db.query(UFAExtractionRun).delete()
    db.commit()
    res = client.post(f"/api/reports/{fund_report.id}/audit-files",
                      files=[("files", ("a.docx", _docx_bytes(), "application/octet-stream"))],
                      headers=auth_headers)
    assert res.status_code == 409


def test_upload_wrong_ext_400(client, db, auth_headers):
    report, run = _make_report_with_run(db)
    res = client.post(f"/api/reports/{report.id}/audit-files",
                      files=[("files", ("a.xlsx", b"xx", "application/octet-stream"))],
                      headers=auth_headers)
    assert res.status_code == 400


def test_fields_list_and_clear(client, db, auth_headers):
    _seed_rules(db)
    report, run = _make_report_with_run(db)
    client.post(f"/api/reports/{report.id}/audit-files",
                files=[("files", ("audit.docx", _docx_bytes(), "application/octet-stream"))],
                headers=auth_headers)
    res = client.get(f"/api/reports/{report.id}/audit-fields", headers=auth_headers)
    assert res.status_code == 200 and res.json()["count"] == 6
    assert any(f["key"] == "审计报告_7.1 资产负债表_货币资金_本年度" for f in res.json()["fields"])

    res = client.delete(f"/api/reports/{report.id}/audit-fields", headers=auth_headers)
    assert res.json()["deleted"] == 6
    res = client.get(f"/api/reports/{report.id}/audit-fields", headers=auth_headers)
    assert res.json()["count"] == 0
