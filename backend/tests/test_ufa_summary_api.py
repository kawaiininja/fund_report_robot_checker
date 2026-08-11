"""GET /api/reports/{id}/ufa-summary — Channel U 稽核摘要（含通过项章节分布）。"""
import uuid

from app.models.models import (
    UFAExtractionRun,
    UFAReconciliationResult,
    UFAReconciliationRun,
)
from tests.conftest import seed_fund, seed_report


def test_ufa_summary_unavailable_without_extract_run(client, db):
    fund = seed_fund(db, code="889001", name="摘要测试基金")
    report = seed_report(db, fund=fund, report_type="年报")
    report.file_url = "/tmp/x.docx"
    db.commit()

    res = client.get(f"/api/reports/{report.id}/ufa-summary")
    assert res.status_code == 200
    data = res.json()
    assert data["available"] is False
    assert data["channel_u_supported"] is True


def test_ufa_summary_splits_passed_by_scope(client, db):
    fund = seed_fund(db, code="889002", name="摘要拆分基金")
    report = seed_report(db, fund=fund, report_type="年报")
    report.file_url = "/tmp/y.docx"
    db.commit()

    extract_run = UFAExtractionRun(
        id=uuid.uuid4(),
        report_id=report.id,
        fund_code=fund.code,
        report_type=report.report_type,
        period="2025",
        status="success",
        summary={"extraction_engine": "fund_extractor"},
    )
    db.add(extract_run)
    db.flush()

    db.add(
        UFAReconciliationRun(
            id=uuid.uuid4(),
            extract_run_id=extract_run.id,
            report_id=report.id,
            scope="current",
            status="success",
            rules_total=10,
            rules_passed=7,
            rules_failed=2,
            rules_skipped=1,
        )
    )
    db.add(
        UFAReconciliationRun(
            id=uuid.uuid4(),
            extract_run_id=extract_run.id,
            report_id=report.id,
            scope="cross",
            status="success",
            rules_total=5,
            rules_passed=3,
            rules_failed=1,
            rules_skipped=1,
        )
    )
    db.commit()

    res = client.get(f"/api/reports/{report.id}/ufa-summary")
    assert res.status_code == 200
    data = res.json()
    assert data["available"] is True
    assert data["rules_passed"] == 10
    assert data["rules_passed_current"] == 7
    assert data["rules_passed_cross"] == 3
    assert data["rules_failed"] == 3
    assert data["rules_skipped"] == 2
    assert data["rules_total"] == 15
    assert data["extraction_engine"] == "fund_extractor"
    assert data["passed_chapter_distribution"] == []


def test_ufa_summary_passed_chapter_distribution(client, db):
    fund = seed_fund(db, code="889003", name="章节分布基金")
    report = seed_report(db, fund=fund, report_type="年报")
    report.file_url = "/tmp/z.docx"
    db.commit()

    extract_run = UFAExtractionRun(
        id=uuid.uuid4(),
        report_id=report.id,
        fund_code=fund.code,
        report_type=report.report_type,
        period="2025",
        status="success",
        summary={"extraction_engine": "fund_extractor"},
    )
    db.add(extract_run)
    db.flush()

    current_run = UFAReconciliationRun(
        id=uuid.uuid4(),
        extract_run_id=extract_run.id,
        report_id=report.id,
        scope="current",
        status="success",
        rules_total=2,
        rules_passed=1,
        rules_failed=1,
        rules_skipped=0,
    )
    cross_run = UFAReconciliationRun(
        id=uuid.uuid4(),
        extract_run_id=extract_run.id,
        report_id=report.id,
        scope="cross",
        status="success",
        rules_total=1,
        rules_passed=1,
        rules_failed=0,
        rules_skipped=0,
    )
    db.add_all([current_run, cross_run])
    db.flush()

    db.add_all(
        [
            UFAReconciliationResult(
                id=uuid.uuid4(),
                run_id=current_run.id,
                rule_code="UFA-1",
                rule_name="当期勾稽",
                formula=(
                    "[3.1 主要会计数据和财务指标_本期利润_本期] = "
                    "[3.1 主要会计数据和财务指标_本期利润_上期]"
                ),
                status="pass",
            ),
            UFAReconciliationResult(
                id=uuid.uuid4(),
                run_id=current_run.id,
                rule_code="UFA-2",
                rule_name="当期勾稽",
                formula=(
                    "[7.4 净资产变动表_实收基金_本期] = "
                    "[7.4 净资产变动表_实收基金_上期]"
                ),
                status="failed",
            ),
            UFAReconciliationResult(
                id=uuid.uuid4(),
                run_id=cross_run.id,
                rule_code="UFA-K1",
                rule_name="跨期勾稽",
                formula=(
                    "[3.1 主要会计数据和财务指标_期末净资产_本期末] = "
                    "[去年年报_3.1 主要会计数据和财务指标_期末净资产_本期末]"
                ),
                status="pass",
            ),
        ]
    )
    db.commit()

    res = client.get(f"/api/reports/{report.id}/ufa-summary")
    assert res.status_code == 200
    data = res.json()
    dist = data["passed_chapter_distribution"]
    by_label = {row["label"]: row["count"] for row in dist}
    # 仅通过项：当期 3.1 pass + 跨期 3.1 pass；7.4 failed 不计入
    assert by_label == {"3.1 主要会计数据和财务指标": 2}
    assert "7.4 净资产变动表" not in by_label
