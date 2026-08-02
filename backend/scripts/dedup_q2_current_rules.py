"""二季报当期勾稽重复规则清理：删除 243/244/245/247/251/252/253。

背景：二季报当期手工规则存在两组语义重复双写（均 2026-07-19 12:08 同批创建）：
  243 ≈ 444（期末份额净值 = ROUND(资产净值/份额总额, 4)，等式两边互换）
  244 ≈ 445（同上，份额二）
  245 ≈ 446（5.1 资产组合合计 = 8 项加总，加数顺序不同）
  247 ≈ 449（5.1 其他资产 = 5.11.3 合计，等式两边互换；247 为反向写法）
  251 ≈ 450、252 ≈ 451（2 概况份额总额 = 6 期末份额总额）
  253 ≈ 449（与 449 完全相同）
保留 444-446/449-451 组及无重复的 246/248/249/250。清理后二季报当期稽核项
由 45 降为 38，与三季报/四季报对齐。

注意：recon_audit_detail.rule_no 跨 sheet 不唯一（跨期勾稽存在无关的同号
243/251），删除必须限定 rule_sheet='当期勾稽'。

本脚本：
1. Excel 权威源 docs/rule_engine/勾稽规则表.xlsx 当期勾稽 sheet 删除 7 行
2. recon_current_rule 删除 7 条 + recon_audit_detail（限当期勾稽）删除 7 条
3. notify_rules_changed 热重载
4. 重跑 2025 Q2 初稿与 2024 Q2 初稿的 current scope 比对并打印汇总

用法：
    cd backend && /opt/anaconda3/bin/python3.12 scripts/dedup_q2_current_rules.py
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
from app.services.ufa.rule_change import notify_rules_changed
from app.services.ufa.rules_manager import get_ufa_rules_manager
from fund_extractor.reconciliation.engine import ReconciliationEngine

XLSX = _BACKEND.parent / "docs" / "rule_engine" / "勾稽规则表.xlsx"
DUP_NOS = {"243", "244", "245", "247", "251", "252", "253"}
TARGET_REPORT_PREFIXES = [
    "3b0b135d",  # 2025 Q2 初稿
    "edceedae",  # 2024 Q2 初稿
]


def update_excel() -> None:
    print("[1] Excel 当期勾稽删除重复行")
    wb = load_workbook(XLSX)
    ws = wb["当期勾稽"]
    hit_rows = [
        row[0].row
        for row in ws.iter_rows(min_row=2)
        if str(row[0].value or "").strip() in DUP_NOS
    ]
    assert len(hit_rows) == len(DUP_NOS), f"Excel 命中 {len(hit_rows)} 行，预期 {len(DUP_NOS)}"
    for r in sorted(hit_rows, reverse=True):
        no = ws.cell(row=r, column=1).value
        ws.delete_rows(r)
        print(f"    ✓ 删除行 {r} (no={no})")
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
    leftovers = (
        db.query(UFAReconciliationResult)
        .join(UFAReconciliationRun, UFAReconciliationResult.run_id == UFAReconciliationRun.id)
        .filter(
            UFAReconciliationRun.report_id == report.id,
            UFAReconciliationRun.scope == "current",
            UFAReconciliationResult.rule_code.in_([f"UFA-{n}" for n in DUP_NOS]),
        )
        .all()
    )
    if leftovers:
        print(f"    ✗ 仍有已删规则出现在结果中: {[r.rule_code for r in leftovers]}")


def main() -> int:
    update_excel()

    engine = create_engine(settings.DATABASE_URL)
    db = Session(engine)

    print("\n[2] DB 双写删除")
    rows = db.query(ReconCurrentRule).filter(ReconCurrentRule.rule_no.in_(DUP_NOS)).all()
    assert len(rows) == len(DUP_NOS), f"recon_current_rule 命中 {len(rows)} 条，预期 {len(DUP_NOS)}"
    for r in rows:
        db.delete(r)
    print(f"    ✓ recon_current_rule 删除 {len(rows)} 条")

    detail_rows = (
        db.query(ReconAuditDetail)
        .filter(
            ReconAuditDetail.rule_sheet == "当期勾稽",
            ReconAuditDetail.rule_no.in_(DUP_NOS),
        )
        .all()
    )
    assert len(detail_rows) == len(DUP_NOS), (
        f"recon_audit_detail(当期勾稽) 命中 {len(detail_rows)} 条，预期 {len(DUP_NOS)}"
    )
    for r in detail_rows:
        db.delete(r)
    print(f"    ✓ recon_audit_detail(当期勾稽) 删除 {len(detail_rows)} 条")
    db.commit()

    print("\n[3] 热重载")
    result = notify_rules_changed(db, None, "删除二季报当期重复规则 243/244/245/247/251/252/253")
    print(f"    ✓ {result}")

    print("\n[4] 重跑 Q2 当期比对")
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
