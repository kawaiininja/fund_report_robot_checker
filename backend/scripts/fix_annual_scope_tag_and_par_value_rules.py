"""修复 518880/040038/007746 中报两条伪 failed 勾稽规则的根因，并重跑验证。

背景（问题单 41df151e / 72dad708 排查结论）：

1. UFA-99（当期勾稽 99 号）是年报专用规则，Excel 源（勾稽规则表.xlsx）标注
   适用报告类型=年报，但 DB 双写表中标签丢失（null），导致中报 current scope
   误跑：左值「实收基金上年度」经章节映射（7.3→6.3）取到中报「上年度可比
   期间」期末（上年 06-30），右值附注「上年度末」是上年 12-31，期间错位
   产生伪 failed。→ 回补 applicable_report_types=["年报"]。
2. UFA-G-中报-100（生成规则）右值取「本期末_基金份额」（份数）与左值金额
   比对，隐含面值=1 元假设；份额折算基金（518880 约 2.648 元/份）与浮动
   净值货币（007746 面值 100 元）必然 failed。年报 99/100 已修为 账面金额，
   生成规则未同步。→ 右值改为 本期末_账面金额（附注 6.4.7.7 该列已正确
   提取，三只基金均在库）。

双写 recon_audit_detail（运行时权威源）与 recon_current_rule（管理端表），
随后复用已有提取结果重跑三只基金 2024 中报的 current 勾稽，并消除不再
检出的通道 U 旧问题单（UFA-272/273 等仍在检出的不受影响）。

用法：
    cd backend && python scripts/fix_annual_scope_tag_and_par_value_rules.py
    cd backend && python scripts/fix_annual_scope_tag_and_par_value_rules.py --skip-rerun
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
    AuditIssue,
    ReconAuditDetail,
    ReconCurrentRule,
    Report,
    SystemConfig,
    UFAExtractionRun,
    UFAReconciliationResult,
    UFAReconciliationRun,
)
from app.services.channel_u_service import (
    _reconciliation_results_to_issues,
    eliminate_stale_channel_u_issues,
)
from app.services.ufa.pg_data_loader import PostgresDataLoader
from app.services.ufa.pg_sink import PostgresReconciliationSink
from app.services.ufa.rule_change import notify_rules_changed
from app.services.ufa.rules_manager import get_ufa_rules_manager
from app.services.ufa.table_index import build_ufa_table_index_lookup
from fund_extractor.reconciliation.engine import ReconciliationEngine

RULE_SHEET = "当期勾稽"
ANNUAL_TAG = ["年报"]
TAGGED_RULE_NOS = ("99", "100")
PAR_VALUE_RULE_NO = "G-中报-100"
ALL_RULE_NOS = TAGGED_RULE_NOS + (PAR_VALUE_RULE_NO,)

# 份额一 本期末 份数 → 账面金额（面值≠1 产品类修复）
PAR_VALUE_FORMULA_OLD = "本期末_基金份额"
PAR_VALUE_FORMULA_NEW = "本期末_账面金额"

# 2024 中报三只受影响基金（fund_code → report_id）
TARGET_REPORTS = {
    "518880": "7de5b90f-1ab9-4c9e-b74f-7a5868f3940f",
    "040038": "ad66f114-9c46-4606-929c-4fbaf602734a",
    "007746": "30a5b99d-7b4d-4ffb-aa07-eb22031b076b",
}
# 修复后应被消除的存量伪 failed 问题单
STALE_ISSUE_IDS = {
    "518880": ["41df151e-bb5e-4146-a655-f0f11c4d411e", "72dad708-f8fb-48bf-820d-9d3518eaa4dc"],
    "040038": ["64cfd4fa-8b08-4e0e-81ed-321e76b475f8"],
    "007746": ["e47ecfe4-6767-4954-855d-6e36dfa68893"],
}
WATCH_RULE_CODES = ("UFA-99", "UFA-100", "UFA-G-中报-100")


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--skip-rerun", action="store_true", help="只改规则，不重跑验证")
    return parser.parse_args()


def _tolerance(db) -> Decimal:
    config = db.query(SystemConfig).filter_by(key="ufa_reconciliation_tolerance").first()
    if config is None:
        return Decimal("0.01")
    try:
        return Decimal(config.value)
    except InvalidOperation as exc:
        raise RuntimeError(f"无效的 UFA 容差配置：{config.value!r}") from exc


def _fix_rule_rows(audit_by_no: dict, current_by_no: dict) -> tuple[int, int]:
    """回补年报标签 + 修正面值假设公式，返回两表各自改动条数。"""
    changed = [0, 0]
    for idx, by_no in enumerate((audit_by_no, current_by_no)):
        for rule_no in TAGGED_RULE_NOS:
            row = by_no[rule_no]
            if list(row.applicable_report_types or []) != ANNUAL_TAG:
                row.applicable_report_types = list(ANNUAL_TAG)
                changed[idx] += 1
        row = by_no[PAR_VALUE_RULE_NO]
        attr = "standardized_formula" if hasattr(row, "standardized_formula") else "formula"
        formula = getattr(row, attr)
        if PAR_VALUE_FORMULA_OLD in formula:
            setattr(row, attr, formula.replace(PAR_VALUE_FORMULA_OLD, PAR_VALUE_FORMULA_NEW))
            changed[idx] += 1
        raw = getattr(row, "raw_formula", None)
        if raw and PAR_VALUE_FORMULA_OLD in raw:
            row.raw_formula = raw.replace(PAR_VALUE_FORMULA_OLD, PAR_VALUE_FORMULA_NEW)
    return changed[0], changed[1]


def _apply_rule_fixes(db) -> None:
    audit_rows = (
        db.query(ReconAuditDetail)
        .filter(
            ReconAuditDetail.rule_sheet == RULE_SHEET,
            ReconAuditDetail.rule_no.in_(ALL_RULE_NOS),
        )
        .all()
    )
    current_rows = (
        db.query(ReconCurrentRule)
        .filter(ReconCurrentRule.rule_no.in_(ALL_RULE_NOS))
        .all()
    )
    audit_by_no = {row.rule_no: row for row in audit_rows}
    current_by_no = {row.rule_no: row for row in current_rows}
    for table_name, indexed in (("recon_audit_detail", audit_by_no), ("recon_current_rule", current_by_no)):
        missing = sorted(set(ALL_RULE_NOS) - set(indexed))
        if missing or len(indexed) != len((audit_rows if table_name == "recon_audit_detail" else current_rows)):
            raise RuntimeError(f"{table_name} 规则集合不完整或重复：missing={missing}")

    changed_audit, changed_current = _fix_rule_rows(audit_by_no, current_by_no)

    # 双写一致性校验：标签与公式语义两表必须对齐
    for rule_no in ALL_RULE_NOS:
        a, c = audit_by_no[rule_no], current_by_no[rule_no]
        if list(a.applicable_report_types or []) != list(c.applicable_report_types or []):
            raise RuntimeError(f"双写后 applicable_report_types 不一致：{rule_no}")
        if PAR_VALUE_FORMULA_OLD in (c.formula or ""):
            raise RuntimeError(f"recon_current_rule 仍含份数口径：{rule_no}")
    db.commit()
    if changed_audit or changed_current:
        change = notify_rules_changed(
            db,
            None,
            "回补当期勾稽 99/100 年报标签；G-中报-100 右值改账面金额（面值≠1 修复）",
        )
        db.commit()
        print(
            f"规则双写完成：权威源改 {changed_audit} 条，管理端改 {changed_current} 条；"
            f"ruleset revision={change['revision']}"
        )
    else:
        print("规则已为目标状态，无需更新")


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


def _rerun_one_report(db, report: Report) -> dict[str, str]:
    """复用最新提取结果重跑 current 勾稽，返回关注规则的最终状态。"""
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

    # 消除不再检出的通道 U 旧问题单（候选集 = 该提取 run 全部勾稽结果，
    # 与 run_channel_u 的口径一致；UFA-272/273 仍在检出则键值命中保留）。
    recon_run_ids = [
        row.id for row in db.query(UFAReconciliationRun).filter(
            UFAReconciliationRun.extract_run_id == extract_run.id
        ).all()
    ]
    table_lookup = build_ufa_table_index_lookup(db, extract_run.id)
    issues = _reconciliation_results_to_issues(
        db.query(UFAReconciliationResult)
        .filter(UFAReconciliationResult.run_id.in_(recon_run_ids))
        .all(),
        table_lookup=table_lookup,
    )
    eliminated = eliminate_stale_channel_u_issues(db, report.id, issues)
    db.flush()

    rows = (
        db.query(UFAReconciliationResult)
        .filter(
            UFAReconciliationResult.run_id == new_run.id,
            UFAReconciliationResult.rule_code.in_(WATCH_RULE_CODES),
        )
        .all()
    )
    statuses = {row.rule_code: row.status for row in rows}
    print(
        f"  {report.fund.code}: 重跑完成 rules_total={new_run.rules_total} "
        f"passed={new_run.rules_passed} failed={new_run.rules_failed} "
        f"skipped={new_run.rules_skipped}，消除旧问题单 {eliminated} 条"
    )
    return statuses


def _verify_issues(db) -> None:
    for fund_code, issue_ids in STALE_ISSUE_IDS.items():
        rows = db.query(AuditIssue).filter(AuditIssue.id.in_(issue_ids)).all()
        bad = {str(row.id): row.status for row in rows if row.status != "已消除"}
        if bad:
            raise RuntimeError(f"{fund_code} 伪 failed 问题单未消除：{bad}")
        print(f"  {fund_code}: {len(rows)} 条伪 failed 问题单已置「已消除」")
    # UFA-272/273 等仍在检出的问题单必须原样保留
    survivors = (
        db.query(AuditIssue)
        .filter(
            AuditIssue.issue_source == "data_validator",
            AuditIssue.status == "待处理",
            AuditIssue.title.like("数据稽核：当期勾稽 · UFA-27%"),
        )
        .all()
    )
    if len(survivors) != 4:
        raise RuntimeError(f"UFA-272/273 存量问题单数量异常：{len(survivors)}（预期 4）")
    print("  UFA-272/273 四条仍在检出的问题单保持「待处理」（未误伤）")


def main() -> int:
    args = _parse_args()
    db = SessionLocal()
    try:
        _apply_rule_fixes(db)
        if args.skip_rerun:
            print("已跳过重跑（--skip-rerun）")
            return 0

        for fund_code, report_id in TARGET_REPORTS.items():
            report = db.query(Report).filter(Report.id == report_id).one_or_none()
            if report is None or report.fund is None or report.fund.code != fund_code:
                raise RuntimeError(f"目标报告不符合预期：fund={fund_code} report={report_id}")
            if report.report_type != "semi":
                raise RuntimeError(f"目标报告不是中报：{fund_code} {report.report_type}")
            statuses = _rerun_one_report(db, report)
            # UFA-99/100 已限定年报，中报结果中不应出现；G-中报-100 必须通过
            for code in ("UFA-99", "UFA-100"):
                if statuses.get(code) not in (None, "skipped"):
                    raise RuntimeError(f"{fund_code} {code} 未被跳过：{statuses.get(code)}")
            if statuses.get("UFA-G-中报-100") != "pass":
                raise RuntimeError(
                    f"{fund_code} UFA-G-中报-100 未通过：{statuses.get('UFA-G-中报-100')}"
                )
        db.commit()
        _verify_issues(db)
        db.commit()
        print("三只基金 2024 中报重跑验证全部通过")
        return 0
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


if __name__ == "__main__":
    raise SystemExit(main())
