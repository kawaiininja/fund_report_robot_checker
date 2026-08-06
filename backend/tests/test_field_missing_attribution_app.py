"""应用层接线测试：语料加载 / sink 持久化 / 归因计数合并。"""

import uuid

from app.models.models import UFAExtractionRun, UFAReconciliationResult
from app.services.channel_u_service import _merge_attribution_stats
from app.services.ufa.pg_data_loader import PostgresDataLoader
from app.services.ufa.pg_sink import PostgresReconciliationSink
from fund_extractor.reconciliation.models import ReconciliationResult

from tests.conftest import seed_fund, seed_report


def test_load_search_corpus_returns_structured_sections_and_raw_text(db):
    fund = seed_fund(db, code="001071")
    report = seed_report(db, fund=fund, report_type="年报")
    report.raw_text = "正文包含账户维护费"
    report.parsed_structure = {"sections": [
        {"title": "7.2 报告期末按行业分类的股票投资组合", "full_text": "本基金本报告期末未持有股票。"},
    ]}
    db.commit()

    extract_run = UFAExtractionRun(
        report_id=report.id, fund_code="001071", report_type="年报",
        period="2025", source_file="x.docx", status="success",
    )
    db.add(extract_run)
    db.flush()

    corpus = PostgresDataLoader(db).load_search_corpus(str(extract_run.id))
    assert "账户维护费" in corpus.raw_text
    assert len(corpus.sections) == 1
    assert "按行业分类" in corpus.sections[0].title
    assert "未持有股票" in corpus.sections[0].full_text


def test_load_search_corpus_missing_run_returns_empty(db):
    assert PostgresDataLoader(db).load_search_corpus(str(uuid.uuid4())).is_empty()


def test_sink_persists_attribution_reason(db):
    fund = seed_fund(db, code="001071")
    report = seed_report(db, fund=fund, report_type="年报")
    extract_run = UFAExtractionRun(
        report_id=report.id, fund_code="001071", report_type="年报",
        period="2025", source_file="x.docx", status="success",
    )
    db.add(extract_run)
    db.flush()

    sink = PostgresReconciliationSink(db, report.id)
    run_id = sink.begin_reconciliation_run(str(extract_run.id), scope="current")
    sink.write_reconciliation_results(run_id, [
        ReconciliationResult(
            formula="A = B", status="skipped",
            missing_fields=["B"],
            attribution_reason="source_not_disclosed",
            message="源报告未披露「B」，规则不适用，跳过",
        ),
        ReconciliationResult(formula="C = D", status="failed", message="不平衡"),
    ])
    rows = (
        db.query(UFAReconciliationResult)
        .filter_by(run_id=run_id)
        .order_by(UFAReconciliationResult.formula)
        .all()
    )
    by_formula = {r.formula: r for r in rows}
    assert by_formula["A = B"].extra["attribution_reason"] == "source_not_disclosed"
    assert (by_formula["C = D"].extra or {}).get("attribution_reason") is None


def test_merge_attribution_stats():
    assert _merge_attribution_stats([None, None]) is None
    assert _merge_attribution_stats([
        {"field_missing_total": 10, "attributed_skipped": 8, "retained": 2},
        None,
        {"field_missing_total": 5, "attributed_skipped": 5, "retained": 0},
    ]) == {"field_missing_total": 15, "attributed_skipped": 13, "retained": 2}
