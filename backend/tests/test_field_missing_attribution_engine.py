"""引擎层 field_missing 归因接线测试（PG loader/sink + SQLite 内存库）。"""

from decimal import Decimal

from app.models.models import (
    UFAExtractionRun,
    UFAFieldValue,
    UFAReconciliationResult,
)
from app.services.ufa.pg_data_loader import PostgresDataLoader
from app.services.ufa.pg_sink import PostgresReconciliationSink
from fund_extractor.reconciliation.engine import ReconciliationEngine
from fund_extractor.reconciliation.missing_field_attribution import SearchCorpus
from fund_extractor.reconciliation.models import ReconciliationRule

from tests.conftest import seed_fund, seed_report

_LHS = "7.4.7.18 其他费用_审计费用_本年度"
_RHS = "7.4.7.18 其他费用_账户维护费_本年度"
_FORMULA = f"{_LHS} = {_RHS}"


def _seed_report_with_gap(db, raw_text: str):
    """种子：LHS 有值 100，RHS 不提取 → 评估必出 field_missing。"""
    fund = seed_fund(db, code="007213")
    report = seed_report(db, fund=fund, report_type="年报")
    report.raw_text = raw_text
    db.commit()

    extract_run = UFAExtractionRun(
        report_id=report.id,
        fund_code="007213",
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
        category="7.4.7.18 其他费用",
        ufa_address=_LHS,
        label=_LHS,
        raw_value="100",
        numeric_value=Decimal("100"),
        extra={"table_name": "7.4.7.18 其他费用", "project": _LHS,
               "period_label": "本年度", "ufa": _LHS},
    ))
    # RHS 以空值落库（模拟提取到目标行但为空，或目标行缺失），评估器按 field_missing 处理
    db.add(UFAFieldValue(
        run_id=extract_run.id,
        report_id=report.id,
        category="7.4.7.18 其他费用",
        ufa_address=_RHS,
        label=_RHS,
        raw_value="",
        numeric_value=None,
        extra={"table_name": "7.4.7.18 其他费用", "project": _RHS,
               "period_label": "本年度", "ufa": _RHS},
    ))
    db.flush()
    return report, extract_run


def _run_engine(db, report, extract_run, resolver=None):
    kwargs = {}
    if resolver is not None:
        kwargs["raw_text_resolver"] = resolver
    engine = ReconciliationEngine(
        data_loader=PostgresDataLoader(db),
        sink=PostgresReconciliationSink(db, report.id),
        **kwargs,
    )
    summary = engine.reconcile_run(
        extract_run_id=str(extract_run.id),
        rules=[ReconciliationRule(formula=_FORMULA, rule_no="T-01", rule_sheet="当期勾稽")],
        scope="current",
    )
    engine.close()
    row = (
        db.query(UFAReconciliationResult)
        .filter_by(run_id=summary.recon_run_id)
        .one()
    )
    return summary, row


def test_undisclosed_missing_field_flips_to_skipped(db):
    report, extract_run = _seed_report_with_gap(db, "7.4.7.18 其他费用 只有审计费用，没有目标行")
    summary, row = _run_engine(
        db, report, extract_run,
        resolver=lambda run_id: SearchCorpus.from_text(report.raw_text),
    )
    assert row.status == "skipped"
    assert row.extra["attribution_reason"] == "source_not_disclosed"
    assert "账户维护费" in row.message
    assert summary.attribution == {
        "field_missing_total": 1,
        "attributed_skipped": 1,
        "retained": 0,
    }
    # 汇总指标零变化不变量：field_missing 本就在 skipped 桶
    assert summary.rules_failed == 0
    assert summary.rules_skipped == 1


def test_disclosed_missing_field_is_kept(db):
    report, extract_run = _seed_report_with_gap(
        db,
        "7.4.7.18 其他费用\n| 审计费用 | 100 |\n| 账户维护费 | 36,000.00 |",
    )
    summary, row = _run_engine(
        db, report, extract_run,
        resolver=lambda run_id: SearchCorpus.from_text(report.raw_text),
    )
    assert row.status == "field_missing"
    assert (row.extra or {}).get("attribution_reason") is None
    assert summary.attribution == {
        "field_missing_total": 1,
        "attributed_skipped": 0,
        "retained": 1,
    }


def test_no_resolver_regression_invariant(db):
    """不传 resolver：结果与现状逐字节一致（回归保护，GPT 审核 5.1 固化）。"""
    report, extract_run = _seed_report_with_gap(db, "任何语料都无所谓")
    summary, row = _run_engine(db, report, extract_run)  # 不传 resolver
    assert row.status == "field_missing"
    assert (row.extra or {}).get("attribution_reason") is None
    assert summary.attribution is None


def test_rules_filtered_pre_evaluation_never_enter_attribution(db):
    """评估前被过滤的规则（新基金豁免/历史缺失）不产生 field_missing，归因计数为 0
    （GPT 审核 P10：is_new_fund 路径回归）。"""
    from datetime import date

    fund = seed_fund(db, code="012896")
    fund.established_date = date(2025, 6, 1)  # 距 period_end(2026-03-31) < 365 天 → 新基金
    db.commit()
    report = seed_report(db, fund=fund, report_type="年报")
    report.raw_text = "任何语料"
    db.commit()

    extract_run = UFAExtractionRun(
        report_id=report.id, fund_code="012896", report_type="年报",
        period="2026", source_file="x.docx", status="success",
    )
    db.add(extract_run)
    db.flush()

    engine = ReconciliationEngine(
        data_loader=PostgresDataLoader(db),
        sink=PostgresReconciliationSink(db, report.id),
        raw_text_resolver=lambda run_id: SearchCorpus.from_text(report.raw_text),
    )
    summary = engine.reconcile_run(
        extract_run_id=str(extract_run.id),
        rules=[ReconciliationRule(formula="A = 去年年报_A", rule_no="NF-01", rule_sheet="跨期勾稽")],
        scope="cross",
        is_new_fund=True,
    )
    engine.close()
    assert summary.attribution == {
        "field_missing_total": 0,
        "attributed_skipped": 0,
        "retained": 0,
    }
