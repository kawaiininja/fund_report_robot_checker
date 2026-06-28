from pathlib import Path

from docx import Document

from app.models.models import (
    UFAExtractionRun,
    UFAFieldValue,
    UFAReconciliationResult,
    UFAReconciliationRun,
)
from app.services.channel_u_service import run_channel_u
from tests.conftest import seed_fund, seed_report


def _make_channel_u_docx(tmp_path: Path) -> Path:
    path = tmp_path / "华安基金" / "主动权益类" / "040001_annual_report.docx"
    path.parent.mkdir(parents=True)

    doc = Document()
    doc.add_paragraph("华安策略优选混合型证券投资基金2024年年度报告")
    doc.add_paragraph("截至 2024 年 12 月 31 日")

    basic = doc.add_table(rows=2, cols=2)
    basic.rows[0].cells[0].text = "基金名称"
    basic.rows[0].cells[1].text = "华安策略优选混合型证券投资基金"
    basic.rows[1].cells[0].text = "基金主代码"
    basic.rows[1].cells[1].text = "040001"

    share = doc.add_table(rows=5, cols=2)
    share.rows[0].cells[0].text = "基金份额的变动"
    share.rows[1].cells[0].text = "报告期期初基金份额总额"
    share.rows[1].cells[1].text = "100.00"
    share.rows[2].cells[0].text = "期间基金总申购份额"
    share.rows[2].cells[1].text = "20.00"
    share.rows[3].cells[0].text = "期间基金总赎回份额"
    share.rows[3].cells[1].text = "10.00"
    share.rows[4].cells[0].text = "报告期期末基金份额总额"
    share.rows[4].cells[1].text = "105.00"

    holder = doc.add_table(rows=2, cols=6)
    holder.rows[0].cells[0].text = "持有人户数（户）"
    holder.rows[0].cells[1].text = "户均持有的基金份额"
    holder.rows[1].cells[0].text = "32,863"
    holder.rows[1].cells[1].text = "5,335.81"
    holder.rows[1].cells[2].text = "60.00"
    holder.rows[1].cells[3].text = "60.00"
    holder.rows[1].cells[4].text = "39.00"
    holder.rows[1].cells[5].text = "39.00"

    doc.save(str(path))
    return path


def test_channel_u_persists_runs_and_returns_issues(db, tmp_path):
    fund = seed_fund(db, code="040001", name="华安策略优选混合")
    report = seed_report(db, fund=fund, report_type="年报")
    docx_path = _make_channel_u_docx(tmp_path)

    result = run_channel_u(db=db, report=report, file_path=docx_path)
    db.commit()

    assert result is not None
    assert len(result.issues) >= 2
    assert {issue.rule_code for issue in result.issues} >= {"UFA-SHARE-001", "UFA-HOLDER-001"}

    assert db.query(UFAExtractionRun).count() == 1
    assert db.query(UFAFieldValue).count() > 0
    assert db.query(UFAReconciliationRun).count() == 1
    failed_results = db.query(UFAReconciliationResult).filter(
        UFAReconciliationResult.status == "failed"
    ).all()
    assert {row.rule_code for row in failed_results} >= {"UFA-SHARE-001", "UFA-HOLDER-001"}
