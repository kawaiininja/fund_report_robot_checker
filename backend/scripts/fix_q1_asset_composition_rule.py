"""修复一季报资产组合勾稽 UFA-340，并重跑华安日日鑫 2024Q1。

货币基金的 5.1 表通常不列示零持仓的权益、基金、贵金属和衍生品。将这些
可选组成项显式包裹为 NZ(...)，避免其被当作提取缺失；同时双写运行时权威表
recon_audit_detail 和管理端表 recon_current_rule。
"""

from __future__ import annotations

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
    AuditIssue,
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

REPORT_ID = "9bdb8a4f-abd0-4dbf-811e-3ca1417f1e3b"
FUND_CODE = "040038"
RULE_NO = "340"
RULE_CODE = "UFA-340"

FORMULA = (
    "一季报_5.1 报告期末基金资产组合情况_合计_金额"
    " = NZ(一季报_5.1 报告期末基金资产组合情况_权益投资_金额)"
    " + NZ(一季报_5.1 报告期末基金资产组合情况_基金投资_金额)"
    " + 一季报_5.1 报告期末基金资产组合情况_固定收益投资_金额"
    " + NZ(一季报_5.1 报告期末基金资产组合情况_贵金属投资_金额)"
    " + NZ(一季报_5.1 报告期末基金资产组合情况_金融衍生品投资_金额)"
    " + 一季报_5.1 报告期末基金资产组合情况_买入返售金融资产_金额"
    " + 一季报_5.1 报告期末基金资产组合情况_银行存款和结算备付金合计_金额"
    " + 一季报_5.1 报告期末基金资产组合情况_其他资产_金额"
)


def _tolerance(db) -> Decimal:
    config = db.query(SystemConfig).filter_by(key="ufa_reconciliation_tolerance").first()
    if config is None:
        return Decimal("0.01")
    try:
        return Decimal(config.value)
    except InvalidOperation as exc:
        raise RuntimeError(f"无效的 UFA 容差配置：{config.value!r}") from exc


def _copy_diagnostics(db, run_id) -> list[dict]:
    rows = (
        db.query(UFAReconciliationResult)
        .filter(
            UFAReconciliationResult.run_id == run_id,
            UFAReconciliationResult.rule_code.like("UFA-EXTRACT-%"),
        )
        .all()
    )
    names = (
        "rule_code", "rule_name", "formula", "status", "severity",
        "left_value", "right_value", "diff_value", "message",
        "source_table_index", "extra",
    )
    return [{name: copy.deepcopy(getattr(row, name)) for name in names} for row in rows]


def _restore_diagnostics(db, run: UFAReconciliationRun, diagnostics: list[dict]) -> None:
    for payload in diagnostics:
        db.add(UFAReconciliationResult(run_id=run.id, **payload))
        run.rules_total = (run.rules_total or 0) + 1
        run.rules_skipped = (run.rules_skipped or 0) + 1
        run.status = "partial"


def _rerun_current(db, report: Report) -> UFAReconciliationRun:
    extraction_run = (
        db.query(UFAExtractionRun)
        .filter(UFAExtractionRun.report_id == report.id)
        .order_by(UFAExtractionRun.created_at.desc())
        .first()
    )
    if extraction_run is None:
        raise RuntimeError("报告没有可复用的 UFA 提取结果")

    old_run = (
        db.query(UFAReconciliationRun)
        .filter(
            UFAReconciliationRun.report_id == report.id,
            UFAReconciliationRun.scope == "current",
        )
        .order_by(UFAReconciliationRun.created_at.desc())
        .first()
    )
    diagnostics = _copy_diagnostics(db, old_run.id) if old_run else []
    if old_run:
        db.query(UFAReconciliationResult).filter(
            UFAReconciliationResult.run_id == old_run.id
        ).delete(synchronize_session=False)
        db.delete(old_run)
        db.flush()

    manager = get_ufa_rules_manager()
    manager.load_at_startup()
    loader = PostgresDataLoader(db)
    engine = ReconciliationEngine(
        data_loader=loader,
        sink=PostgresReconciliationSink(db, report.id),
        tolerance=_tolerance(db),
        raw_text_resolver=loader.load_search_corpus,
    )
    try:
        summary = engine.reconcile_run(
            extract_run_id=str(extraction_run.id),
            rules=manager.get_reconciliation_rules("current"),
            scope="current",
            fund_type=report.fund.type or "",
            is_new_fund=False,
            fund_registry=manager.get_fund_registry(),
            ast_cache=manager.get_ast_cache(),
        )
    finally:
        engine.close()

    run = db.query(UFAReconciliationRun).filter(
        UFAReconciliationRun.id == summary.recon_run_id
    ).one()
    _restore_diagnostics(db, run, diagnostics)
    db.flush()
    return run


def main() -> int:
    db = SessionLocal()
    try:
        report = db.query(Report).filter(Report.id == REPORT_ID).one()
        if report.fund is None or report.fund.code != FUND_CODE:
            raise RuntimeError(f"目标报告不符合预期：{REPORT_ID}")

        audit_rule = db.query(ReconAuditDetail).filter(
            ReconAuditDetail.rule_sheet == "当期勾稽",
            ReconAuditDetail.rule_no == RULE_NO,
        ).one()
        current_rule = db.query(ReconCurrentRule).filter(
            ReconCurrentRule.rule_no == RULE_NO
        ).one()
        audit_rule.standardized_formula = FORMULA
        audit_rule.raw_formula = FORMULA
        current_rule.formula = FORMULA
        db.commit()

        change = notify_rules_changed(
            db, None, "UFA-340 对货币基金可选资产类别改用 NZ 零值口径"
        )
        db.commit()

        run = _rerun_current(db, report)
        result = db.query(UFAReconciliationResult).filter(
            UFAReconciliationResult.run_id == run.id,
            UFAReconciliationResult.rule_code == RULE_CODE,
        ).one()
        if result.status != "pass":
            raise RuntimeError(
                f"{RULE_CODE} 重跑结果应为 pass，实际为 {result.status}: {result.message}"
            )

        resolved = db.query(AuditIssue).filter(
            AuditIssue.report_id == report.id,
            AuditIssue.issue_source == "data_validator",
            AuditIssue.status == "待处理",
            AuditIssue.title.contains(RULE_CODE),
        ).update({"status": "已消除"}, synchronize_session=False)
        db.commit()
        print(
            f"双写规则已更新，revision={change['revision']}；"
            f"{RULE_CODE}={result.status}；已消除问题单 {resolved} 条；"
            f"当期通过={run.rules_passed}，跳过={run.rules_skipped}"
        )
        return 0
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


if __name__ == "__main__":
    raise SystemExit(main())
