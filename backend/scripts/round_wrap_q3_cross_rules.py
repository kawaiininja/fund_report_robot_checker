"""跨期钩稽公式左端最外层 ROUND(..., 4) 落库 + 重跑 q3 2024 验证。

背景：3.2.1 净值增长率类跨期勾稽（(1+X)/(1+Y)-1 形态）因浮点尾差误报，
参照 UFA-610~613 先例把等式左边整体包 ROUND 保留 4 位小数。Excel 权威源
已改（含 610-613 漂移对齐），本脚本：
1. 双写 recon_audit_detail（权威源）+ recon_cross_rule（UI）：
   618-621（三季报手工规则）、622-625（年报基准）、G-三季报-622~625（生成规则）
2. notify_rules_changed 热重载
3. 重跑华安媒体互联网 q3 2024 (9cb45cb2) 跨期比对并打印目标规则结果

用法：
    cd backend && /opt/anaconda3/bin/python3.12 scripts/round_wrap_q3_cross_rules.py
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

TARGET_REPORT_ID = "9cb45cb2-ff7e-4a84-b304-3b34d9665f7d"  # 华安媒体互联网 q3 2024 初稿
RULE_NOS = [
    "618", "619", "620", "621", "622", "623", "624", "625",
    "G-三季报-622", "G-三季报-623", "G-三季报-624", "G-三季报-625",
]
VERIFY_NOS = ["UFA-618", "UFA-619", "UFA-620", "UFA-621",
              "UFA-G-三季报-622", "UFA-G-三季报-623", "UFA-G-三季报-624", "UFA-G-三季报-625"]


def wrap_left(formula: str) -> str | None:
    left, sep, right = formula.partition(" = ")
    assert sep, formula
    left = left.strip()
    if left.startswith("ROUND("):
        return None
    return f"ROUND({left}, 4) = {right.strip()}"


def main() -> int:
    engine = create_engine(settings.DATABASE_URL)
    db = Session(engine)

    print("[1] 双写 ROUND 包裹")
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

    print("\n[2] 热重载")
    result = notify_rules_changed(db, None, "跨期 618-625/G-三季报-622~625 左端外层 ROUND 4 位小数")
    print(f"    ✓ {result}")

    print("\n[3] 重跑 q3 2024 跨期比对")
    mgr = get_ufa_rules_manager()
    mgr.load_at_startup()
    rules = mgr.get_reconciliation_rules("cross")

    report = db.query(Report).filter(Report.id == TARGET_REPORT_ID).one()
    extract_run = (
        db.query(UFAExtractionRun)
        .filter(UFAExtractionRun.report_id == report.id)
        .order_by(UFAExtractionRun.created_at.desc())
        .first()
    )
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
    tolerance = Decimal("0.01")
    cfg = db.query(SystemConfig).filter_by(key="ufa_reconciliation_tolerance").first()
    if cfg:
        tolerance = Decimal(cfg.value)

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
    print(f"    ✓ total={summary.rules_total} passed={summary.rules_passed} "
          f"failed={summary.rules_failed} skipped={summary.rules_skipped}")

    print("\n[4] 目标规则结果")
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
        print(f"    {r.rule_code:22s} {r.status:14s} left={r.left_value} right={r.right_value} diff={r.diff_value} {r.message or ''}")
    found = {r.rule_code for r in rows}
    missing = [n for n in VERIFY_NOS if n not in found]
    if missing:
        print(f"    ⚠ 未出现在结果中: {missing}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
