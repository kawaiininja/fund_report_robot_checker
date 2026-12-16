"""Phase 1b Task 4：UFA 汇总（端点 #9）契约测试。

锚定最新一条 `UFAExtractionRun`（created_at DESC, id DESC 确定性并列裁决），
Top 失败规则与 `fund_extractor.reconciliation.engine._summarize` 口径一致：
failed / evaluation_failed / sub_table_ambiguous 计入，precision_exceeded 仅存
`status_counts`；`UFA-EXTRACT-%` 诊断码排除。
"""

import uuid
from datetime import datetime

from app.models.models import UFAExtractionRun, UFAReconciliationResult, UFAReconciliationRun
from tests.conftest import seed_fund, seed_report

_FORMULA_31 = (
    "[3.1 主要会计数据和财务指标_本期利润_本期] = "
    "[3.1 主要会计数据和财务指标_本期利润_上期]"
)
_FORMULA_74 = "[7.4 净资产变动表_实收基金_本期] = [7.4 净资产变动表_实收基金_上期]"


def _seed_extract_run(db, report, *, created_at=None, run_id=None):
    run = UFAExtractionRun(
        id=run_id or uuid.uuid4(),
        report_id=report.id,
        fund_code=report.fund.code,
        report_type=report.report_type,
        period="2026",
        status="success",
        summary={},
    )
    if created_at is not None:
        run.created_at = created_at
    db.add(run)
    db.commit()
    db.refresh(run)
    return run


def _seed_recon_run(
    db, report, extract_run, *, scope="current", status="success",
    total=0, passed=0, failed=0, skipped=0,
):
    run = UFAReconciliationRun(
        id=uuid.uuid4(),
        extract_run_id=extract_run.id,
        report_id=report.id,
        scope=scope,
        status=status,
        rules_total=total,
        rules_passed=passed,
        rules_failed=failed,
        rules_skipped=skipped,
    )
    db.add(run)
    db.commit()
    db.refresh(run)
    return run


def _seed_result(db, recon_run, *, rule_code, status, formula=""):
    row = UFAReconciliationResult(
        id=uuid.uuid4(),
        run_id=recon_run.id,
        rule_code=rule_code,
        rule_name=rule_code,
        formula=formula,
        status=status,
    )
    db.add(row)
    db.commit()
    return row


def _summary(api_key_client, report):
    response = api_key_client.get(f"/api/v1/integration/reports/{report.id}/ufa-summary")
    assert response.status_code == 200
    return response.json()["result"]


def test_ufa_summary_unavailable_without_extraction_run(db, api_key_client):
    report = seed_report(db, seed_fund(db, code="040020"), report_type="年报")
    result = _summary(api_key_client, report)
    assert result["available"] is False
    assert result["extract_run_id"] is None
    assert result["rules_total"] == 0
    assert result["rules_passed"] == 0
    assert result["rules_failed"] == 0
    assert result["rules_skipped"] == 0
    assert result["status_counts"] == {}
    assert result["top_failed_rules"] == []
    assert result["chapter_distribution"] == []


def test_ufa_summary_maps_totals_status_counts_and_top_failed_rules(db, api_key_client):
    report = seed_report(db, seed_fund(db, code="040021"), report_type="年报")
    extract = _seed_extract_run(db, report)
    current = _seed_recon_run(
        db, report, extract, scope="current", total=20, passed=8, failed=11, skipped=1,
    )
    _seed_recon_run(
        db, report, extract, scope="cross", total=5, passed=3, failed=0, skipped=2,
    )

    # 通过项：进入 chapter_distribution
    _seed_result(db, current, rule_code="UFA-101", status="pass", formula=_FORMULA_31)
    _seed_result(db, current, rule_code="UFA-102", status="pass", formula=_FORMULA_31)
    _seed_result(db, current, rule_code="UFA-103", status="pass", formula=_FORMULA_74)
    # Top 失败集合：count 降序、rule_code 升序，最多 10 个
    for _ in range(3):
        _seed_result(db, current, rule_code="UFA-203", status="failed")
    for _ in range(2):
        _seed_result(db, current, rule_code="UFA-201", status="failed")
    for _ in range(2):
        _seed_result(db, current, rule_code="UFA-202", status="failed")
    _seed_result(db, current, rule_code="UFA-301", status="evaluation_failed")
    _seed_result(db, current, rule_code="UFA-302", status="sub_table_ambiguous")
    for code in ("UFA-501", "UFA-502", "UFA-503", "UFA-504", "UFA-505", "UFA-506"):
        _seed_result(db, current, rule_code=code, status="failed")
    # precision_exceeded 只在 status_counts，不进入 Top
    for _ in range(5):
        _seed_result(db, current, rule_code="UFA-401", status="precision_exceeded")
    # 诊断码 UFA-EXTRACT-% 排除（即使失败次数最多）
    for _ in range(4):
        _seed_result(db, current, rule_code="UFA-EXTRACT-001", status="failed")

    result = _summary(api_key_client, report)
    assert result["available"] is True
    assert result["extract_run_id"] == str(extract.id)
    # 汇总口径来自 recon run 聚合列（current + cross）
    assert result["rules_total"] == 25
    assert result["rules_passed"] == 11
    assert result["rules_failed"] == 11
    assert result["rules_skipped"] == 3
    assert result["status_counts"] == {
        "pass": 3,
        "failed": 7 + 6 + 4,
        "evaluation_failed": 1,
        "sub_table_ambiguous": 1,
        "precision_exceeded": 5,
    }
    failed_codes = [row["rule_code"] for row in result["top_failed_rules"]]
    assert failed_codes == [
        "UFA-203", "UFA-201", "UFA-202", "UFA-301", "UFA-302",
        "UFA-501", "UFA-502", "UFA-503", "UFA-504", "UFA-505",
    ]
    assert "UFA-401" not in failed_codes and "UFA-EXTRACT-001" not in failed_codes
    assert result["top_failed_rules"][0]["failed_count"] == 3
    assert result["top_failed_rules"][1]["failed_count"] == 2
    assert result["chapter_distribution"] == [
        {"chapter": "3.1", "label": "3.1 主要会计数据和财务指标", "count": 2},
        {"chapter": "7.4", "label": "7.4 净资产变动表", "count": 1},
    ]


def test_ufa_summary_ignores_historical_rerun_results(db, api_key_client):
    report = seed_report(db, seed_fund(db, code="040022"), report_type="年报")
    old_run = _seed_extract_run(
        db, report, created_at=datetime(2026, 12, 13, 8, 0, 0),
    )
    old_recon = _seed_recon_run(db, report, old_run, total=3, passed=0, failed=3, skipped=0)
    for code in ("UFA-901", "UFA-902", "UFA-903"):
        _seed_result(db, old_recon, rule_code=code, status="failed")

    new_run = _seed_extract_run(
        db, report, created_at=datetime(2026, 12, 14, 8, 0, 0),
    )
    _seed_recon_run(db, report, new_run, total=3, passed=3, failed=0, skipped=0)

    result = _summary(api_key_client, report)
    assert result["extract_run_id"] == str(new_run.id)
    assert result["rules_failed"] == 0
    assert result["top_failed_rules"] == []
    assert "UFA-901" not in str(result)


def test_ufa_summary_same_second_tiebreak_orders_by_id_desc(db, api_key_client):
    report = seed_report(db, seed_fund(db, code="040023"), report_type="年报")
    same_time = datetime(2026, 12, 14, 8, 0, 0)
    smaller_id = uuid.UUID("00000000-0000-4000-8000-000000000001")
    larger_id = uuid.UUID("00000000-0000-4000-8000-000000000002")
    _seed_extract_run(db, report, created_at=same_time, run_id=smaller_id)
    larger_run = _seed_extract_run(db, report, created_at=same_time, run_id=larger_id)
    expected_id = str(larger_run.id)
    assert expected_id == str(max(smaller_id, larger_id))
    for _ in range(2):  # 同秒并存的两种插入顺序都得到同一确定性答案
        assert _summary(api_key_client, report)["extract_run_id"] == expected_id


def test_report_and_ufa_summary_shrink_chapter_distribution_under_24kib(
    db, api_key_client, monkeypatch
):
    report = seed_report(db, seed_fund(db, code="040024"), report_type="年报")
    extract = _seed_extract_run(db, report)
    _seed_recon_run(db, report, extract, scope="current", total=10, passed=10, failed=0, skipped=0)
    oversized_dist = [
        {"chapter": f"C-{i}", "label": f"超长章节名称-{i}-" + ("章" * 40), "count": i}
        for i in range(400)
    ]
    monkeypatch.setattr(
        "app.services.ufa.chapter_distribution.build_passed_chapter_distribution",
        lambda _rows: list(oversized_dist),
    )

    ufa_resp = api_key_client.get(f"/api/v1/integration/reports/{report.id}/ufa-summary")
    assert ufa_resp.status_code == 200
    assert len(ufa_resp.content) <= 24_576
    assert ufa_resp.json()["result"]["truncated"] is True

    rep_resp = api_key_client.get(f"/api/v1/integration/reports/{report.id}/summary")
    assert rep_resp.status_code == 200
    assert len(rep_resp.content) <= 24_576
    assert rep_resp.json()["result"]["truncated"] is True
