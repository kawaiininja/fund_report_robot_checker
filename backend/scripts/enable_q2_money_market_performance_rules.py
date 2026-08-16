"""放开货币型基金的二季报业绩表现差额规则，并重跑指定报告的当期勾稽。

规则 G-二季报-179～190 只校验份额一的净值增长率、基准收益率及其差额。
华安现金润利（007746）已披露并成功提取这些字段，不能因基金类型为货币型而
被整体排除。本脚本仅从这 12 条规则的 excluded_fund_types 中移除“货币型”，
双写 recon_audit_detail（运行时权威源）与 recon_current_rule（管理端表）。

与 enable_q1_money_market_performance_rules.py 为同一操作的一季报版本；
本脚本为二季报版本，用于对齐 007746 两期口径。

用法：
    cd backend && /opt/anaconda3/bin/python3.12 scripts/enable_q2_money_market_performance_rules.py
    cd backend && /opt/anaconda3/bin/python3.12 scripts/enable_q2_money_market_performance_rules.py --report-id <uuid>
"""

from __future__ import annotations

import argparse
import copy
import sys
from decimal import Decimal, InvalidOperation
from pathlib import Path

_BACKEND = Path(__file__).resolve().parent.parent
if str(_BACKEND) not in sys.path:
    sys.path.insert(0, str(_BACKEND))

from app.services.ufa.fund_extractor_bridge import ensure_fund_extractor_path

ensure_fund_extractor_path()

from app.core.database import SessionLocal
from app.models.models import (
    ReconAuditDetail,
    ReconCurrentRule,
    Report,
    SystemConfig,
    UFAExtractionRun,
    UFAReconciliationResult,
    UFAReconciliationRun,
)
from app.services.ufa.pg_data_loader import PostgresDataLoader
from app.services.ufa.pg_sink import PostgresReconciliationSink
from app.services.ufa.rule_change import notify_rules_changed
from app.services.ufa.rules_manager import get_ufa_rules_manager
from fund_extractor.reconciliation.engine import ReconciliationEngine

DEFAULT_REPORT_ID = "c87193db-6c75-408b-80ec-ffc6a64f386e"
EXPECTED_FUND_CODE = "007746"
EXPECTED_REPORT_TYPE = "q2"
RULE_NUMBERS = tuple(f"G-二季报-{number}" for number in range(179, 191))
RESULT_RULE_CODES = tuple(f"UFA-{rule_no}" for rule_no in RULE_NUMBERS)
MONEY_MARKET_TYPE = "货币型"


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report-id", default=DEFAULT_REPORT_ID)
    return parser.parse_args()


def _rules_by_number(rows: list, table_name: str) -> dict[str, object]:
    indexed = {row.rule_no: row for row in rows}
    missing = sorted(set(RULE_NUMBERS) - set(indexed))
    unexpected = sorted(set(indexed) - set(RULE_NUMBERS))
    if missing or unexpected or len(indexed) != len(rows):
        raise RuntimeError(
            f"{table_name} 规则集合不完整或重复：missing={missing}, unexpected={unexpected}"
        )
    return indexed


def _remove_money_market_exclusion(row) -> bool:
    original = row.excluded_fund_types
    excluded = list(original or [])
    updated = [fund_type for fund_type in excluded if fund_type != MONEY_MARKET_TYPE]
    if original == updated:
        return False
    row.excluded_fund_types = updated
    return True


def _diagnostic_payloads(db, run_id) -> list[dict]:
    rows = (
        db.query(UFAReconciliationResult)
        .filter(
            UFAReconciliationResult.run_id == run_id,
            UFAReconciliationResult.rule_code.like("UFA-EXTRACT-%"),
        )
        .all()
    )
    fields = (
        "rule_code",
        "rule_name",
        "formula",
        "status",
        "severity",
        "left_value",
        "right_value",
        "diff_value",
        "message",
        "source_table_index",
        "extra",
    )
    return [
        {
            field: copy.deepcopy(getattr(row, field))
            for field in fields
        }
        for row in rows
    ]


def _restore_diagnostics(
    db,
    run: UFAReconciliationRun,
    payloads: list[dict],
) -> None:
    for payload in payloads:
        db.add(UFAReconciliationResult(run_id=run.id, **payload))
        run.rules_total = (run.rules_total or 0) + 1
        if payload["status"] in {"skipped", "field_missing", "formula_parse_failed"}:
            run.rules_skipped = (run.rules_skipped or 0) + 1
        elif payload["status"] in {"failed", "evaluation_failed", "sub_table_ambiguous"}:
            run.rules_failed = (run.rules_failed or 0) + 1
        run.status = "partial"


def _tolerance(db) -> Decimal:
    config = db.query(SystemConfig).filter_by(key="ufa_reconciliation_tolerance").first()
    if config is None:
        return Decimal("0.01")
    try:
        return Decimal(config.value)
    except InvalidOperation as exc:
        raise RuntimeError(f"无效的 UFA 容差配置：{config.value!r}") from exc


def _rerun_current_reconciliation(db, report: Report) -> tuple[dict[str, str], int]:
    extract_run = (
        db.query(UFAExtractionRun)
        .filter(UFAExtractionRun.report_id == report.id)
        .order_by(UFAExtractionRun.created_at.desc())
        .first()
    )
    if extract_run is None:
        raise RuntimeError(f"报告 {report.id} 没有可复用的 UFA 提取结果")

    old_run = (
        db.query(UFAReconciliationRun)
        .filter(
            UFAReconciliationRun.report_id == report.id,
            UFAReconciliationRun.scope == "current",
        )
        .order_by(UFAReconciliationRun.created_at.desc())
        .first()
    )
    diagnostic_payloads = _diagnostic_payloads(db, old_run.id) if old_run else []
    if old_run:
        db.query(UFAReconciliationResult).filter(
            UFAReconciliationResult.run_id == old_run.id
        ).delete(synchronize_session=False)
        db.delete(old_run)
        db.flush()

    rules_manager = get_ufa_rules_manager()
    rules_manager.load_at_startup()
    loader = PostgresDataLoader(db)
    engine = ReconciliationEngine(
        data_loader=loader,
        sink=PostgresReconciliationSink(db, report.id),
        tolerance=_tolerance(db),
        raw_text_resolver=loader.load_search_corpus,
    )
    try:
        summary = engine.reconcile_run(
            extract_run_id=str(extract_run.id),
            rules=rules_manager.get_reconciliation_rules("current"),
            scope="current",
            fund_type=report.fund.type or "",
            is_new_fund=False,
            fund_registry=rules_manager.get_fund_registry(),
            ast_cache=rules_manager.get_ast_cache(),
        )
    finally:
        engine.close()

    new_run = db.query(UFAReconciliationRun).filter(
        UFAReconciliationRun.id == summary.recon_run_id
    ).one()
    _restore_diagnostics(db, new_run, diagnostic_payloads)
    db.flush()

    rows = (
        db.query(UFAReconciliationResult)
        .filter(
            UFAReconciliationResult.run_id == new_run.id,
            UFAReconciliationResult.rule_code.in_(RESULT_RULE_CODES),
        )
        .all()
    )
    statuses = {row.rule_code: row.status for row in rows}
    return statuses, new_run.rules_passed or 0


def main() -> int:
    args = _parse_args()
    db = SessionLocal()
    try:
        report = db.query(Report).filter(Report.id == args.report_id).one_or_none()
        if report is None:
            raise RuntimeError(f"报告不存在：{args.report_id}")
        if (
            report.fund is None
            or report.fund.code != EXPECTED_FUND_CODE
            or report.report_type != EXPECTED_REPORT_TYPE
            or report.fund.type != MONEY_MARKET_TYPE
        ):
            raise RuntimeError(
                "目标报告不符合预期："
                f"fund={getattr(report.fund, 'code', None)}, "
                f"report_type={report.report_type}, "
                f"fund_type={getattr(report.fund, 'type', None)}"
            )

        audit_rows = (
            db.query(ReconAuditDetail)
            .filter(
                ReconAuditDetail.rule_sheet == "当期勾稽",
                ReconAuditDetail.rule_no.in_(RULE_NUMBERS),
            )
            .all()
        )
        current_rows = (
            db.query(ReconCurrentRule)
            .filter(ReconCurrentRule.rule_no.in_(RULE_NUMBERS))
            .all()
        )
        audit_by_number = _rules_by_number(audit_rows, "recon_audit_detail")
        current_by_number = _rules_by_number(current_rows, "recon_current_rule")

        changed_audit = sum(
            _remove_money_market_exclusion(audit_by_number[rule_no])
            for rule_no in RULE_NUMBERS
        )
        changed_current = sum(
            _remove_money_market_exclusion(current_by_number[rule_no])
            for rule_no in RULE_NUMBERS
        )
        drift = [
            rule_no
            for rule_no in RULE_NUMBERS
            if list(audit_by_number[rule_no].excluded_fund_types or [])
            != list(current_by_number[rule_no].excluded_fund_types or [])
        ]
        if drift:
            raise RuntimeError(f"双写后的 excluded_fund_types 仍不一致：{drift}")
        db.commit()
        if changed_audit or changed_current:
            change = notify_rules_changed(
                db,
                None,
                "放开货币型基金二季报业绩表现差额规则 G-二季报-179～190",
            )
            db.commit()
            print(
                "规则双写已对齐："
                f"运行时表更新 {changed_audit} 条，管理端表更新 {changed_current} 条；"
                f"ruleset revision={change['revision']}"
            )
        else:
            print("规则双写已对齐，无需再次更新 ruleset revision")

        statuses, passed = _rerun_current_reconciliation(db, report)
        missing = sorted(set(RESULT_RULE_CODES) - set(statuses))
        if missing:
            raise RuntimeError(f"重跑后规则未出现在结果中：{missing}")
        bad = {code: s for code, s in statuses.items() if s not in {"pass", "skipped"}}
        if bad:
            raise RuntimeError(f"重跑结果存在异常状态：{bad}")
        db.commit()
        pass_count = sum(1 for s in statuses.values() if s == "pass")
        skip_count = sum(1 for s in statuses.values() if s == "skipped")
        print(
            f"当期勾稽重跑完成：G-二季报-179～190 通过 {pass_count} 条、不适用 {skip_count} 条；"
            f"当期通过总数={passed}"
        )
        for code in RESULT_RULE_CODES:
            print(f"    {code}: {statuses[code]}")
        return 0
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


if __name__ == "__main__":
    raise SystemExit(main())
