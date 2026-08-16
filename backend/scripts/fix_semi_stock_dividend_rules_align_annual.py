"""中报勾稽规则 274/286 锚定合计口径、删除 275/287，严格对齐年报。

背景（2026-08-16 UFA-272/273 误报事故的举一反三）：
- 274 原公式把「利润表_其中：股票投资收益」锚到 6.4.7.10.1 分项
  「买卖股票差价收入」，年报 83/84/393/395 均锚定「合计」；
- 286 原公式把「利润表_股利收益」锚到 6.4.7.14 分项
  「股票投资产生的股利收益」，年报 89/90 均锚定「合计」。
  FOF 基金（012896）股利收益全部来自「基金投资产生的股利收益」，
  286/287 目前仅靠引擎对披露空值「-」走 skipped 才没有误报，属活雷；
- 275/287 为「分项 = 合计」恒真假设，年报无对应规则，按决策删除；
- 276 不动（与年报传递链 83/84+327 语义等价）。

动作：Excel 源（docs/rule_engine/勾稽规则表.xlsx 当期勾稽）改 274/286、
删 275/287 → recon_audit_detail + recon_current_rule 双写同步 →
ruleset revision bump → 全部中报报告重跑 current 勾稽验证。

用法：
    cd backend && /opt/anaconda3/bin/python3.12 scripts/fix_semi_stock_dividend_rules_align_annual.py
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
from app.services.ufa.rule_change import notify_rules_changed, validate_recon_formula
from app.services.ufa.rules_manager import get_ufa_rules_manager
from fund_extractor.reconciliation.engine import ReconciliationEngine

RULE_SHEET = "当期勾稽"
EXCEL_PATH = _BACKEND.parent / "docs" / "rule_engine" / "勾稽规则表.xlsx"

NEW_FORMULAS = {
    "274": "中报_6.2 利润表_其中：股票投资收益_本期末 = 中报_6.4.7.10.1 股票投资收益项目构成_合计_本期末",
    "286": "中报_6.2 利润表_股利收益_本期末 = 中报_6.4.7.14 股利收益_合计_本期末",
}
DELETE_RULE_NOS = ("275", "287")
WATCH_RULE_CODES = ("UFA-274", "UFA-276", "UFA-286")
GONE_RULE_CODES = ("UFA-275", "UFA-287")


def _fix_excel() -> None:
    import openpyxl

    wb = openpyxl.load_workbook(EXCEL_PATH)
    ws = wb[RULE_SHEET]
    updated, deleted, pending_deletes = [], [], []
    # 先改公式，再自底向上删行，避免行号位移
    rows_by_no = {}
    for idx, row in enumerate(ws.iter_rows(min_row=2), start=2):
        no = str(row[0].value or "").strip()
        if no:
            rows_by_no[no] = idx
    for rule_no, formula in NEW_FORMULAS.items():
        idx = rows_by_no.get(rule_no)
        if idx is None:
            raise RuntimeError(f"Excel 当期勾稽缺少规则行：{rule_no}")
        if ws.cell(row=idx, column=2).value != formula:
            ws.cell(row=idx, column=2).value = formula
            updated.append(rule_no)
    for rule_no in DELETE_RULE_NOS:
        idx = rows_by_no.get(rule_no)
        if idx is None:
            continue  # 幂等：已删除则跳过
        pending_deletes.append((idx, rule_no))
    # 自底向上删行，避免行号位移
    for idx, rule_no in sorted(pending_deletes, reverse=True):
        ws.delete_rows(idx, 1)
        deleted.append(rule_no)
    if updated or deleted:
        wb.save(EXCEL_PATH)
    print(f"Excel 当期勾稽：更新 {updated or '无（已是目标态）'}，删除 {deleted or '无（已删除）'}")


def _fix_db_rules(db) -> bool:
    """双写 recon_audit_detail / recon_current_rule，返回是否有变更。"""
    all_nos = list(NEW_FORMULAS) + list(DELETE_RULE_NOS)
    changed = False
    for model, formula_attr, table_name in (
        (ReconAuditDetail, "standardized_formula", "recon_audit_detail"),
        (ReconCurrentRule, "formula", "recon_current_rule"),
    ):
        query = db.query(model).filter(model.rule_no.in_(all_nos))
        if model is ReconAuditDetail:
            query = query.filter(ReconAuditDetail.rule_sheet == RULE_SHEET)
        rows = query.all()
        by_no = {row.rule_no: row for row in rows}
        missing = sorted(set(all_nos) - set(by_no))
        if missing:
            raise RuntimeError(f"{table_name} 缺少规则：{missing}")
        for rule_no, formula in NEW_FORMULAS.items():
            row = by_no[rule_no]
            if getattr(row, formula_attr) != formula:
                setattr(row, formula_attr, formula)
                changed = True
        for rule_no in DELETE_RULE_NOS:
            db.delete(by_no[rule_no])
            changed = True
    db.flush()
    # 双写一致性校验
    for rule_no, formula in NEW_FORMULAS.items():
        a = db.query(ReconAuditDetail).filter_by(rule_sheet=RULE_SHEET, rule_no=rule_no).one()
        c = db.query(ReconCurrentRule).filter_by(rule_no=rule_no).one()
        if a.standardized_formula != c.formula or c.formula != formula:
            raise RuntimeError(f"双写后公式不一致：{rule_no}")
    for rule_no in DELETE_RULE_NOS:
        if (
            db.query(ReconAuditDetail)
            .filter_by(rule_sheet=RULE_SHEET, rule_no=rule_no)
            .count()
        ):
            raise RuntimeError(f"删除后 recon_audit_detail 仍存在规则：{rule_no}")
        if db.query(ReconCurrentRule).filter_by(rule_no=rule_no).count():
            raise RuntimeError(f"删除后 recon_current_rule 仍存在规则：{rule_no}")
    return changed


def _tolerance(db) -> Decimal:
    config = db.query(SystemConfig).filter_by(key="ufa_reconciliation_tolerance").first()
    if config is None:
        return Decimal("0.01")
    try:
        return Decimal(config.value)
    except InvalidOperation as exc:
        raise RuntimeError(f"无效的 UFA 容差配置：{config.value!r}") from exc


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
        "rule_code", "rule_name", "formula", "status", "severity",
        "left_value", "right_value", "diff_value", "message",
        "source_table_index", "extra",
    )
    return [{f: copy.deepcopy(getattr(row, f)) for f in fields} for row in rows]


def _restore_diagnostics(db, run: UFAReconciliationRun, payloads: list[dict]) -> None:
    for payload in payloads:
        db.add(UFAReconciliationResult(run_id=run.id, **payload))
        run.rules_total = (run.rules_total or 0) + 1
        if payload["status"] in {"skipped", "field_missing", "formula_parse_failed"}:
            run.rules_skipped = (run.rules_skipped or 0) + 1
        elif payload["status"] in {"failed", "evaluation_failed", "sub_table_ambiguous"}:
            run.rules_failed = (run.rules_failed or 0) + 1
        run.status = "partial"


def _rerun_one_report(db, report: Report) -> dict:
    """复用最新提取结果重跑 current 勾稽，返回关注规则状态与计数。"""
    extract_run = (
        db.query(UFAExtractionRun)
        .filter(UFAExtractionRun.report_id == report.id)
        .order_by(UFAExtractionRun.created_at.desc())
        .first()
    )
    if extract_run is None:
        return {"error": "无提取结果，跳过"}

    old_run = (
        db.query(UFAReconciliationRun)
        .filter(
            UFAReconciliationRun.report_id == report.id,
            UFAReconciliationRun.scope == "current",
        )
        .order_by(UFAReconciliationRun.created_at.desc())
        .first()
    )
    old_failed = old_run.rules_failed if old_run else None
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
            UFAReconciliationResult.rule_code.in_(WATCH_RULE_CODES + GONE_RULE_CODES),
        )
        .all()
    )
    return {
        "statuses": {row.rule_code: row.status for row in rows},
        "old_failed": old_failed,
        "new_failed": new_run.rules_failed,
        "new_passed": new_run.rules_passed,
    }


def main() -> int:
    for rule_no, formula in NEW_FORMULAS.items():
        result = validate_recon_formula(formula, rule_no=rule_no, rule_sheet=RULE_SHEET)
        if not result["valid"]:
            raise RuntimeError(f"新公式语法校验失败 {rule_no}: {result['error']}")
        if result["warnings"]:
            print(f"  语义警告 {rule_no}: {result['warnings']}")

    _fix_excel()

    db = SessionLocal()
    try:
        changed = _fix_db_rules(db)
        db.commit()
        if changed:
            change = notify_rules_changed(
                db,
                None,
                "当期勾稽 274/286 锚定合计口径对齐年报；删除 275/287 分项=合计恒真规则",
            )
            db.commit()
            print(f"规则双写完成，ruleset revision={change['revision']}")
        else:
            print("规则已为目标状态，无需更新")

        reports = (
            db.query(Report)
            .filter(Report.report_type == "semi")
            .order_by(Report.period_end)
            .all()
        )
        print(f"\n重跑 {len(reports)} 份中报的 current 勾稽…")
        problems = []
        for report in reports:
            result = _rerun_one_report(db, report)
            db.commit()
            label = f"{report.fund.code} {report.period_end}"
            if "error" in result:
                print(f"  {label}: {result['error']}")
                continue
            statuses = result["statuses"]
            print(
                f"  {label}: passed={result['new_passed']} "
                f"failed={result['old_failed']}→{result['new_failed']} "
                f"274={statuses.get('UFA-274', '-')} 276={statuses.get('UFA-276', '-')} "
                f"286={statuses.get('UFA-286', '-')}"
            )
            for gone in GONE_RULE_CODES:
                if gone in statuses:
                    problems.append(f"{label} 仍评估了已删规则 {gone}")
            for code, status in statuses.items():
                if code in WATCH_RULE_CODES and status in {"failed", "evaluation_failed"}:
                    problems.append(f"{label} {code} 重跑后失败")
            if (result["new_failed"] or 0) > (result["old_failed"] or 0):
                problems.append(
                    f"{label} failed 数上升 {result['old_failed']}→{result['new_failed']}"
                )
        if problems:
            print("\n验证发现问题：")
            for p in problems:
                print(f"  ✗ {p}")
            return 1
        print("\n全部中报重跑通过：274/276/286 无失败，275/287 已不再评估")
        return 0
    finally:
        db.close()


if __name__ == "__main__":
    sys.exit(main())
