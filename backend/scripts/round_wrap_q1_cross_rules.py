"""跨期钩稽公式 614-617（一季报）左端最外层 ROUND(..., 4)：Excel 权威源 + DB 双写 + 热重载 + 重跑验证。

背景：3.2.1 净值增长率类跨期勾稽（(1+X)/(1+Y)-1 形态）因浮点尾差误报。
UFA-610~613（中报）、618-621（三季报）、622-625（年报基准）已先后包裹
ROUND 保留 4 位小数，本轮补齐一季报 614-617（规则为跨年共享，2025/2026
一季报均适用）。本脚本：
1. 改 Excel 权威源 docs/rule_engine/勾稽规则表.xlsx 跨期勾稽 sheet 614-617
2. 双写 recon_audit_detail（权威源）+ recon_cross_rule（UI）
3. notify_rules_changed 热重载
4. 重跑华安媒体互联网 2026 一季报初稿 (99211915) 与 2025 一季报修订稿
   (4fc19404) 跨期比对并打印目标规则结果

用法：
    cd backend && /opt/anaconda3/bin/python3.12 scripts/round_wrap_q1_cross_rules.py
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
    ReconCrossRule,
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
RULE_NOS = ["614", "615", "616", "617"]
VERIFY_NOS = [f"UFA-{n}" for n in RULE_NOS]
TARGET_REPORT_IDS = [
    "99211915-3392-4c71-993a-877651067816",  # 华安媒体互联网 2026 一季报 初稿
    "4fc19404-a206-45f2-bb26-f1f040d3123d",  # 华安媒体互联网 2025 一季报 修订稿
]


def wrap_left(formula: str) -> str | None:
    left, sep, right = formula.partition(" = ")
    assert sep, formula
    left = left.strip()
    if left.startswith("ROUND("):
        return None
    return f"ROUND({left}, 4) = {right.strip()}"


def update_excel() -> None:
    print("[1] Excel 权威源 ROUND 包裹")
    wb = load_workbook(XLSX)
    ws = wb["跨期勾稽"]
    seen = set()
    for row in ws.iter_rows(min_row=2):
        no = str(row[0].value or "").strip()
        if no not in RULE_NOS:
            continue
        seen.add(no)
        cell = row[1]
        new = wrap_left(str(cell.value))
        if new is None:
            print(f"    跳过（已含 ROUND）: {no}")
            continue
        cell.value = new
        print(f"    ✓ {no}")
    assert seen == set(RULE_NOS), f"Excel 命中 {sorted(seen)}，预期 {RULE_NOS}"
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
            UFAReconciliationRun.scope == "cross",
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
        print(f"    已删除旧 cross run {old_run.id}")

    fund = report.fund
    engine = ReconciliationEngine(
        data_loader=PostgresDataLoader(db),
        sink=PostgresReconciliationSink(db, report.id),
        tolerance=tolerance,
    )
    summary = engine.reconcile_run(
        extract_run_id=str(extract_run.id),
        rules=rules,
        scope="cross",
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
            UFAReconciliationRun.scope == "cross",
            UFAReconciliationResult.rule_code.in_(VERIFY_NOS),
        )
        .order_by(UFAReconciliationResult.rule_code)
        .all()
    )
    for r in rows:
        print(f"    {r.rule_code:10s} {r.status:14s} left={r.left_value} right={r.right_value} diff={r.diff_value} {r.message or ''}")
    missing = [n for n in VERIFY_NOS if n not in {r.rule_code for r in rows}]
    if missing:
        print(f"    ⚠ 未出现在结果中: {missing}")


def main() -> int:
    update_excel()

    engine = create_engine(settings.DATABASE_URL)
    db = Session(engine)

    print("\n[2] DB 双写 ROUND 包裹")
    for table, col in ((ReconAuditDetail, "standardized_formula"), (ReconCrossRule, "formula")):
        rows = db.query(table).filter(table.rule_no.in_(RULE_NOS)).all()
        assert len(rows) == len(RULE_NOS), f"{table.__name__} 命中 {len(rows)} 条，预期 {len(RULE_NOS)}"
        for r in rows:
            new = wrap_left(getattr(r, col))
            if new is None:
                print(f"    跳过（已含 ROUND）: {r.rule_no}")
                continue
            check = validate_recon_formula(new, rule_no=r.rule_no, rule_sheet="跨期勾稽")
            if not check["valid"]:
                print(f"    ✗ {r.rule_no} 新公式语法校验失败: {check['error']}")
                return 1
            setattr(r, col, new)
            if table is ReconAuditDetail:
                r.raw_formula = new
            print(f"    ✓ {r.rule_no}")
    db.commit()

    print("\n[3] 热重载")
    result = notify_rules_changed(db, None, "跨期 614-617（一季报）左端外层 ROUND 4 位小数")
    print(f"    ✓ {result}")

    print("\n[4] 重跑跨期比对")
    mgr = get_ufa_rules_manager()
    mgr.load_at_startup()
    rules = mgr.get_reconciliation_rules("cross")

    tolerance = Decimal("0.01")
    cfg = db.query(SystemConfig).filter_by(key="ufa_reconciliation_tolerance").first()
    if cfg:
        tolerance = Decimal(cfg.value)

    for rid in TARGET_REPORT_IDS:
        rerun_report(db, rid, rules, mgr, tolerance)
    return 0


if __name__ == "__main__":
    sys.exit(main())
