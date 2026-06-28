"""Phase 2 AST reconciliation tests."""

from decimal import Decimal
from pathlib import Path

from app.services.ufa.address import ExtractedField
from app.services.ufa.extraction_fields import builtin_reconciliation_rules
from app.services.ufa.reconciliation.engine import ReconciliationEngine
from app.services.ufa.reconciliation.models import ReconciliationRule
from app.services.ufa.reconciliation.postgres_data_loader import PostgresDataLoader
from app.services.ufa.reconciliation.postgres_sink import PostgresReconciliationSink
from app.services.ufa.store import UFAStore
from app.services.ufa.reconciliation.evaluator import FormulaEvaluator
from tests.conftest import seed_fund, seed_report


def test_formula_evaluator_passes_simple_equation():
    store = UFAStore()
    store.add(ExtractedField(table_name="T", item="A", period="本年度", raw_value="100", numeric_value=Decimal("100"), ufa="A"))
    store.add(ExtractedField(table_name="T", item="B", period="本年度", raw_value="100", numeric_value=Decimal("100"), ufa="B"))

    result = FormulaEvaluator().evaluate_formula("A = B", store)
    assert result.status == "pass"


def test_formula_evaluator_reports_missing_field():
    store = UFAStore()
    result = FormulaEvaluator().evaluate_formula("MISSING = 1", store)
    assert result.status == "field_missing"
    assert "MISSING" in result.missing_fields


def test_postgres_engine_runs_builtin_share_rule(db):
    fund = seed_fund(db, code="040001", name="测试基金")
    report = seed_report(db, fund=fund, report_type="年报")

    from app.models.models import UFAExtractionRun, UFAFieldValue

    extract_run = UFAExtractionRun(
        report_id=report.id,
        fund_code="040001",
        report_type="年报",
        period="2024",
        source_file="sample.docx",
        status="success",
    )
    db.add(extract_run)
    db.flush()

    rows = [
        ("SHARE_BEGIN", "100"),
        ("SHARE_SUB", "20"),
        ("SHARE_RED", "10"),
        ("SHARE_END", "105"),
    ]
    for ufa, value in rows:
        db.add(UFAFieldValue(
            run_id=extract_run.id,
            report_id=report.id,
            category="7.2 基金份额变动情况",
            ufa_address=ufa,
            label=ufa,
            raw_value=value,
            numeric_value=Decimal(value),
            extra={"table_name": "7.2 基金份额变动情况", "project": ufa, "period_label": "本年度", "ufa": ufa},
        ))
    db.flush()

    engine = ReconciliationEngine(
        data_loader=PostgresDataLoader(db),
        sink=PostgresReconciliationSink(db, report.id),
    )
    summary = engine.reconcile_run(
        extract_run_id=str(extract_run.id),
        rules=[rule for rule in builtin_reconciliation_rules() if rule.rule_no == "SHARE-001"],
    )
    engine.close()

    assert summary.rules_total == 1
    assert summary.rules_failed == 1
    assert summary.status == "failed"


def test_postgres_loader_round_trip(db):
    fund = seed_fund(db, code="001")
    report = seed_report(db, fund=fund)

    from app.models.models import UFAExtractionRun, UFAFieldValue

    extract_run = UFAExtractionRun(
        report_id=report.id,
        fund_code="001",
        report_type="年报",
        period="2025",
        source_file="x.docx",
        status="success",
    )
    db.add(extract_run)
    db.flush()
    db.add(UFAFieldValue(
        run_id=extract_run.id,
        report_id=report.id,
        category="T",
        ufa_address="TOKEN",
        label="item",
        raw_value="1",
        numeric_value=Decimal("1"),
        extra={
            "table_name": "T",
            "project": "item",
            "period_label": "本年度",
            "ufa": "TOKEN",
        },
    ))
    db.flush()

    store = PostgresDataLoader(db).load_store(str(extract_run.id))
    assert store.get("TOKEN") == Decimal("1")


def test_engine_skips_cross_period_rules_for_new_funds(db):
    fund = seed_fund(db, code="040002", name="新基金")
    report = seed_report(db, fund=fund, report_type="年报")

    from app.models.models import UFAExtractionRun, UFAFieldValue

    extract_run = UFAExtractionRun(
        report_id=report.id,
        fund_code="040002",
        report_type="年报",
        period="2025",
        source_file="new_fund.docx",
        status="success",
    )
    db.add(extract_run)
    db.flush()

    db.add(UFAFieldValue(
        run_id=extract_run.id,
        report_id=report.id,
        category="T",
        ufa_address="A",
        label="item A",
        raw_value="100",
        numeric_value=Decimal("100"),
        extra={"table_name": "T", "project": "A", "period_label": "本年度", "ufa": "A"},
    ))
    db.flush()

    engine = ReconciliationEngine(
        data_loader=PostgresDataLoader(db),
        sink=PostgresReconciliationSink(db, report.id),
    )
    cross_rule = ReconciliationRule(
        formula="A = 去年年报_A",
        rule_no="NEWFUND-01",
        rule_sheet="T",
    )

    summary = engine.reconcile_run(
        extract_run_id=str(extract_run.id),
        rules=[cross_rule],
        scope="all",
        is_new_fund=True,
    )
    engine.close()

    assert summary.rules_total == 1
    assert summary.rules_skipped == 1
    assert summary.rules_passed == 0
    assert summary.rules_failed == 0

    from app.models.models import UFAReconciliationResult
    result = db.query(UFAReconciliationResult).filter_by(run_id=summary.recon_run_id).first()
    assert result is not None
    assert result.status == "skipped"
    assert result.message == "新基金豁免跨期对比"
