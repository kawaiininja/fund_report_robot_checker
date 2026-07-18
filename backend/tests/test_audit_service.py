"""审计报告服务测试辅助工厂（Task 3 将追加真实服务测试）。"""

from datetime import date

from app.models.models import Fund, Report, UFAExtractionRun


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
