"""账务数据上传/查询/清空 API 测试。"""
import io
import uuid
from datetime import date

import openpyxl

from app.models.models import (
    ExtAccountRule, Fund, Report, UFAExtractionRun, UFAFieldValue,
)


def _seed_report(db):
    fund = Fund(code="513900", name="测试基金", type="股票型")
    db.add(fund)
    db.flush()
    report = Report(
        fund_id=fund.id, report_type="annual", period_end=date(2025, 12, 31),
        version="初稿", file_url="/uploads/x.docx", status="待审核",
    )
    db.add(report)
    db.flush()
    run = UFAExtractionRun(
        report_id=report.id, fund_code="513900", report_type="年报",
        period="2025", source_file="x.docx", status="success",
    )
    db.add(run)
    db.commit()
    return fund, report, run


def _seed_rule(db):
    db.add(ExtAccountRule(
        file_keyword="资产负债表", sheet_keyword="Sheet", table_name="资产负债表",
        header_rows=1, project_col="A", data_start_col="B", col_count="X",
        col_names=["期末数", "期初数"], fund_code_source="文件名",
        fund_code_regex=r"(\d{6})", extract_mode="逐行",
    ))
    db.commit()


def _xlsx_bytes():
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Sheet1"
    ws.append(["项目", "期末数", "期初数"])
    ws.append(["资产总计", 100.5, 90])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def test_upload_extract_persist_query_clear(client, db):
    fund, report, run = _seed_report(db)
    _seed_rule(db)

    resp = client.post(
        f"/api/reports/{report.id}/account-files",
        files=[("files", ("513900 测试基金_资产负债表.xlsx", _xlsx_bytes(),
                          "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"))],
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["success"] is True
    assert data["funds_matched"] == ["513900"]
    assert data["fields_persisted"] == 2
    assert "资产负债表" in data["imported_tables"]

    rows = db.query(UFAFieldValue).filter_by(run_id=run.id, category="账务数据").all()
    assert len(rows) == 2
    by_key = {r.ufa_address: r for r in rows}
    assert float(by_key["账务_资产负债表_资产总计_期末数"].numeric_value) == 100.5

    resp = client.get(f"/api/reports/{report.id}/account-fields")
    assert resp.status_code == 200
    assert resp.json()["count"] == 2

    resp = client.delete(f"/api/reports/{report.id}/account-fields")
    assert resp.status_code == 200
    assert resp.json()["deleted"] == 2
    assert db.query(UFAFieldValue).filter_by(run_id=run.id, category="账务数据").count() == 0


def test_upload_replace_semantics(client, db):
    fund, report, run = _seed_report(db)
    _seed_rule(db)
    for _ in range(2):
        resp = client.post(
            f"/api/reports/{report.id}/account-files",
            files=[("files", ("513900 测试基金_资产负债表.xlsx", _xlsx_bytes(),
                              "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"))],
        )
        assert resp.status_code == 200
    # replace：不累积
    assert db.query(UFAFieldValue).filter_by(run_id=run.id, category="账务数据").count() == 2


def test_upload_without_extract_run_409(client, db):
    fund = Fund(code="513900", name="测试基金", type="股票型")
    db.add(fund)
    db.flush()
    report = Report(
        fund_id=fund.id, report_type="annual", period_end=date(2025, 12, 31),
        version="初稿", file_url="/uploads/x.docx", status="待审核",
    )
    db.add(report)
    db.commit()
    _seed_rule(db)
    resp = client.post(
        f"/api/reports/{report.id}/account-files",
        files=[("files", ("513900 测试基金_资产负债表.xlsx", _xlsx_bytes(),
                          "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"))],
    )
    assert resp.status_code == 409


def test_upload_without_extract_run_no_orphan_files(client, db, tmp_path, monkeypatch):
    """无提取运行时 409 拒绝，且不应在 account 上传目录留下文件。"""
    account_dir = tmp_path / "account"
    account_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(
        "app.services.ufa.account_service.ensure_upload_root", lambda: account_dir
    )

    fund = Fund(code="513900", name="测试基金", type="股票型")
    db.add(fund)
    db.flush()
    report = Report(
        fund_id=fund.id, report_type="annual", period_end=date(2025, 12, 31),
        version="初稿", file_url="/uploads/x.docx", status="待审核",
    )
    db.add(report)
    db.commit()
    _seed_rule(db)

    before = set(account_dir.iterdir())
    resp = client.post(
        f"/api/reports/{report.id}/account-files",
        files=[("files", ("513900 测试基金_资产负债表.xlsx", _xlsx_bytes(),
                          "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"))],
    )
    assert resp.status_code == 409
    assert set(account_dir.iterdir()) == before


def test_upload_skips_other_fund_codes(client, db):
    fund, report, run = _seed_report(db)
    _seed_rule(db)
    resp = client.post(
        f"/api/reports/{report.id}/account-files",
        files=[("files", ("110022 其他基金_资产负债表.xlsx", _xlsx_bytes(),
                          "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"))],
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["fields_persisted"] == 0
    assert "110022" in data["skipped_fund_codes"]


def test_upload_report_not_found_404(client, db):
    _seed_report(db)
    _seed_rule(db)
    resp = client.post(
        f"/api/reports/{str(uuid.uuid4())}/account-files",
        files=[("files", ("513900 测试基金_资产负债表.xlsx", _xlsx_bytes(),
                          "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"))],
    )
    assert resp.status_code == 404


def test_upload_no_files_422(client, db):
    fund, report, run = _seed_report(db)
    _seed_rule(db)
    resp = client.post(
        f"/api/reports/{report.id}/account-files",
        files=[],
    )
    # FastAPI list[UploadFile] = File(...) with no file parts yields 422 validation error.
    assert resp.status_code == 422


def test_upload_bad_extension_400(client, db):
    fund, report, run = _seed_report(db)
    _seed_rule(db)
    resp = client.post(
        f"/api/reports/{report.id}/account-files",
        files=[("files", ("x.txt", b"hello", "text/plain"))],
    )
    assert resp.status_code == 400


def test_account_fields_report_not_found_404(client, db):
    random_id = str(uuid.uuid4())
    resp = client.get(f"/api/reports/{random_id}/account-fields")
    assert resp.status_code == 404
    resp = client.delete(f"/api/reports/{random_id}/account-fields")
    assert resp.status_code == 404


def test_upload_recon_failure_still_persists(client, db, monkeypatch):
    """账务勾稽异常时仍应返回 200 并持久化字段，同时暴露错误信息。"""
    fund, report, run = _seed_report(db)
    _seed_rule(db)

    def _raise(*args, **kwargs):
        raise RuntimeError("勾稽服务不可用")

    monkeypatch.setattr(
        "app.services.ufa.accounting_recon.run_accounting_reconciliation", _raise
    )

    resp = client.post(
        f"/api/reports/{report.id}/account-files",
        files=[("files", ("513900 测试基金_资产负债表.xlsx", _xlsx_bytes(),
                          "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"))],
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["success"] is True
    assert data["fields_persisted"] == 2
    assert data["accounting_recon"] is None
    assert "勾稽服务不可用" in data["accounting_recon_error"]
    assert db.query(UFAFieldValue).filter_by(run_id=run.id, category="账务数据").count() == 2
