"""账务勾稽打通测试：账务字段 + 账务规则 -> 生成 scope=accounting 的核对运行。"""
import io
from contextlib import contextmanager
from datetime import date

import openpyxl
from sqlalchemy.orm import sessionmaker

import app.core.database as database_module
from app.models.models import (
    ExtAccountRule, Fund, ReconAccountingDataRule, Report,
    UFAExtractionRun, UFAFieldValue, UFAReconciliationRun,
)
from app.services.ufa.rules_manager import get_ufa_rules_manager


@contextmanager
def _seed(db, formula):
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
    db.flush()
    # 年报侧字段：与账务字段配对的等值字段
    db.add(UFAFieldValue(
        run_id=run.id, report_id=report.id, category="年报",
        ufa_address="资产总计_期末数", label="资产总计_期末数",
        raw_value="100.5", numeric_value=100.5,
    ))
    db.add(ExtAccountRule(
        file_keyword="资产负债表", sheet_keyword="Sheet", table_name="资产负债表",
        col_names=["期末数", "期初数"], fund_code_source="文件名", fund_code_regex=r"(\d{6})",
    ))
    db.add(ReconAccountingDataRule(rule_no="ZW001", formula=formula))
    db.commit()
    # 规则管理器缓存 snapshot，必须 reload 才能让新规则生效。
    # 测试使用 SQLite 内存库，临时让 SessionLocal 指向测试引擎以加载种子规则。
    original_session_local = database_module.SessionLocal
    test_session_local = sessionmaker(autocommit=False, autoflush=False, bind=db.bind)
    database_module.SessionLocal = test_session_local
    manager = get_ufa_rules_manager()
    old_snapshot = manager._snapshot
    try:
        manager.reload()
        yield fund, report, run
    finally:
        database_module.SessionLocal = original_session_local
        manager._snapshot = old_snapshot


def _xlsx_bytes():
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Sheet1"
    ws.append(["项目", "期末数", "期初数"])
    ws.append(["资产总计", 100.5, 90])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def test_accounting_recon_pass(client, db):
    with _seed(db, "账务_资产负债表_资产总计_期末数 = 资产总计_期末数") as (fund, report, run):
        resp = client.post(
            f"/api/reports/{report.id}/account-files",
            files=[("files", ("513900 测试基金_资产负债表.xlsx", _xlsx_bytes(),
                              "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"))],
        )
        assert resp.status_code == 200, resp.text
        recon = resp.json()["accounting_recon"]
        assert recon is not None
        assert recon["rules_total"] == 1
        assert recon["rules_passed"] == 1

        runs = db.query(UFAReconciliationRun).filter_by(extract_run_id=run.id, scope="accounting").all()
        assert len(runs) == 1


def test_accounting_recon_fail_on_mismatch(client, db):
    with _seed(db, "账务_资产负债表_资产总计_期末数 = 资产总计_期末数") as (fund, report, run):
        # 改年报字段值制造不一致
        row = db.query(UFAFieldValue).filter_by(ufa_address="资产总计_期末数").one()
        row.numeric_value = 999
        db.commit()
        resp = client.post(
            f"/api/reports/{report.id}/account-files",
            files=[("files", ("513900 测试基金_资产负债表.xlsx", _xlsx_bytes(),
                              "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"))],
        )
        recon = resp.json()["accounting_recon"]
        assert recon["rules_failed"] == 1


def test_accounting_recon_rerun_replaces(client, db):
    with _seed(db, "账务_资产负债表_资产总计_期末数 = 资产总计_期末数") as (fund, report, run):
        for _ in range(2):
            client.post(
                f"/api/reports/{report.id}/account-files",
                files=[("files", ("513900 测试基金_资产负债表.xlsx", _xlsx_bytes(),
                                  "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"))],
            )
        runs = db.query(UFAReconciliationRun).filter_by(extract_run_id=run.id, scope="accounting").all()
        assert len(runs) == 1
