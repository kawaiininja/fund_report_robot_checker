"""一季报当期勾稽规则补齐：新增 477-480（克隆自三/四季报 468-471/472-475）。

背景：2026-07-25 批次补建了三季报（468-471）、四季报（472-475）的 4 条当期
规则，漏了一季报版本，导致一季报稽核项（57）比三/四季报（61）少 4。本脚本
克隆一季报版（477-480，全局空闲号码段）：
  477  5.11.3 其他资产构成 合计 = 明细 7 项加总
  478  6 份额变动 期末(份额一) = 期初 + 总申购 - 总赎回
  479  同上（份额二）
  480  2 基金产品概况 报告期末基金份额总额(份额一) = (份额二)

三处写入：Excel 权威源 勾稽规则表.xlsx 当期勾稽 sheet 追加 4 行、
recon_audit_detail（当期勾稽）、recon_current_rule；热重载后重跑
2024/2025/2026 三个一季报 current scope 验证 34→38 且全部 pass。

用法：
    cd backend && /opt/anaconda3/bin/python3.12 scripts/backfill_q1_current_rules.py
"""

from __future__ import annotations

import sys
from decimal import Decimal
from pathlib import Path

_BACKEND = Path(__file__).resolve().parent.parent
if str(_BACKEND) not in sys.path:
    sys.path.insert(0, str(_BACKEND))

from app.services.ufa.fund_extractor_bridge import ensure_fund_extractor_path

ensure_fund_extractor_path()

from openpyxl import load_workbook
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.core.config import settings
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

XLSX = _BACKEND.parent / "docs" / "rule_engine" / "勾稽规则表.xlsx"
REMARK = "由三/四季报当期规则克隆，补一季报覆盖空白（2026-07-30）"
Q1 = "一季报"
NEW_RULES = [
    ("477",
     f"{Q1}_5.11.3 其他资产构成_合计_金额（元） = {Q1}_5.11.3 其他资产构成_存出保证金_金额（元） + {Q1}_5.11.3 其他资产构成_应收证券清算款_金额（元） + {Q1}_5.11.3 其他资产构成_应收股利_金额（元） + {Q1}_5.11.3 其他资产构成_应收利息_金额（元） + {Q1}_5.11.3 其他资产构成_应收申购款_金额（元） + {Q1}_5.11.3 其他资产构成_其他应收款_金额（元） + {Q1}_5.11.3 其他资产构成_其他_金额（元）"),
    ("478",
     f"{Q1}_6 开放式基金份额变动_报告期期末基金份额总额_（份额一） = {Q1}_6 开放式基金份额变动_报告期期初基金份额总额_（份额一） + {Q1}_6 开放式基金份额变动_报告期期间基金总申购份额_（份额一） - {Q1}_6 开放式基金份额变动_减:报告期期间基金总赎回份额_（份额一）"),
    ("479",
     f"{Q1}_6 开放式基金份额变动_报告期期末基金份额总额_（份额二） = {Q1}_6 开放式基金份额变动_报告期期初基金份额总额_（份额二） + {Q1}_6 开放式基金份额变动_报告期期间基金总申购份额_（份额二） - {Q1}_6 开放式基金份额变动_减:报告期期间基金总赎回份额_（份额二）"),
    ("480",
     f"{Q1}_2 基金产品概况_报告期末基金份额总额_（份额一） = {Q1}_2 基金产品概况_报告期末基金份额总额_（份额二）"),
]
NEW_NOS = [n for n, _ in NEW_RULES]
TARGET_REPORT_PREFIXES = [
    "4fc19404",  # 2025 Q1 修订稿
    "99211915",  # 2026 Q1 初稿
    "c9b0f531",  # 2024 Q1 修订稿
]


def update_excel() -> None:
    print("[1] Excel 当期勾稽追加 4 行")
    wb = load_workbook(XLSX)
    ws = wb["当期勾稽"]
    existing = {str(row[0].value or "").strip() for row in ws.iter_rows(min_row=2)}
    assert not (existing & set(NEW_NOS)), f"序号已存在: {existing & set(NEW_NOS)}"
    for no, formula in NEW_RULES:
        ws.append([no, formula, "否", "否", REMARK, None, None, None, None, Q1])
        print(f"    ✓ {no}")
    wb.save(XLSX)


def rerun_report(db: Session, report_id: str, rules, mgr, tolerance: Decimal) -> None:
    report = db.query(Report).filter(Report.id == report_id).one()
    extract_run = (
        db.query(UFAExtractionRun)
        .filter(UFAExtractionRun.report_id == report.id)
        .order_by(UFAExtractionRun.created_at.desc())
        .first()
    )
    assert extract_run, f"{report_id} 无提取 run"
    old_run = (
        db.query(UFAReconciliationRun)
        .filter(
            UFAReconciliationRun.report_id == report.id,
            UFAReconciliationRun.scope == "current",
        )
        .order_by(UFAReconciliationRun.created_at.desc())
        .first()
    )
    if old_run:
        db.query(UFAReconciliationResult).filter(
            UFAReconciliationResult.run_id == old_run.id
        ).delete()
        db.delete(old_run)
        db.commit()
        print(f"    已删除旧 current run {old_run.id}")

    fund = report.fund
    engine = ReconciliationEngine(
        data_loader=PostgresDataLoader(db),
        sink=PostgresReconciliationSink(db, report.id),
        tolerance=tolerance,
    )
    summary = engine.reconcile_run(
        extract_run_id=str(extract_run.id),
        rules=rules,
        scope="current",
        fund_type=(fund.type or "") if fund else "",
        is_new_fund=False,
        fund_registry=mgr.get_fund_registry(),
        ast_cache=mgr.get_ast_cache(),
    )
    engine.close()
    db.commit()
    print(f"    ✓ {report.period_end} {report.version}: total={summary.rules_total} "
          f"passed={summary.rules_passed} failed={summary.rules_failed} skipped={summary.rules_skipped}")

    rows = (
        db.query(UFAReconciliationResult)
        .join(UFAReconciliationRun, UFAReconciliationResult.run_id == UFAReconciliationRun.id)
        .filter(
            UFAReconciliationRun.report_id == report.id,
            UFAReconciliationRun.scope == "current",
            UFAReconciliationResult.rule_code.in_([f"UFA-{n}" for n in NEW_NOS]),
        )
        .order_by(UFAReconciliationResult.rule_code)
        .all()
    )
    for r in rows:
        print(f"    {r.rule_code:10s} {r.status:14s} left={r.left_value} right={r.right_value} diff={r.diff_value} {r.message or ''}")
    missing = [f"UFA-{n}" for n in NEW_NOS if f"UFA-{n}" not in {r.rule_code for r in rows}]
    if missing:
        print(f"    ⚠ 新规则未出现在结果中: {missing}")


def main() -> int:
    update_excel()

    engine = create_engine(settings.DATABASE_URL)
    db = Session(engine)

    print("\n[2] DB 双写新增")
    for table in (ReconAuditDetail, ReconCurrentRule):
        clash = db.query(table).filter(table.rule_no.in_(NEW_NOS)).all()
        if table is ReconAuditDetail:
            clash = [r for r in clash if r.rule_sheet == "当期勾稽"]
        assert not clash, f"{table.__name__} 已存在: {[r.rule_no for r in clash]}"

    for no, formula in NEW_RULES:
        check = validate_recon_formula(formula, rule_no=no, rule_sheet="当期勾稽")
        if not check["valid"]:
            print(f"    ✗ {no} 公式语法校验失败: {check['error']}")
            return 1
        db.add(ReconAuditDetail(
            rule_sheet="当期勾稽",
            rule_no=no,
            standardized_formula=formula,
            raw_formula=formula,
            problem_type="",
            severity="",
            applicable_fund_types=[],
            excluded_fund_types=[],
            applicable_report_types=[Q1],
        ))
        db.add(ReconCurrentRule(
            rule_no=no,
            formula=formula,
            skip_new_fund=False,
            skip_cross=False,
            applicable_fund_types=[],
            excluded_fund_types=[],
            applicable_fund_codes=[],
            excluded_fund_codes=[],
            applicable_report_types=[Q1],
            remark=REMARK,
        ))
        print(f"    ✓ {no}")
    db.commit()

    print("\n[3] 热重载")
    result = notify_rules_changed(db, None, "新增一季报当期规则 477-480（克隆自三/四季报批次）")
    print(f"    ✓ {result}")

    print("\n[4] 重跑一季报当期比对")
    mgr = get_ufa_rules_manager()
    mgr.load_at_startup()
    rules = mgr.get_reconciliation_rules("current")

    tolerance = Decimal("0.01")
    cfg = db.query(SystemConfig).filter_by(key="ufa_reconciliation_tolerance").first()
    if cfg:
        tolerance = Decimal(cfg.value)

    all_reports = db.query(Report).all()
    for prefix in TARGET_REPORT_PREFIXES:
        report = next(r for r in all_reports if str(r.id).startswith(prefix))
        rerun_report(db, str(report.id), rules, mgr, tolerance)
    return 0


if __name__ == "__main__":
    sys.exit(main())
