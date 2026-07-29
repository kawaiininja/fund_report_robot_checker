"""修复 UFA-271 当期勾稽规则右端列名并重跑修订稿验证。

背景：勾稽规则表.xlsx 当期勾稽 271 行右端误写为 `合计_行业类别`（文本列，
提取器不产出数值字段），应为 `合计_公允价值（元）`。Excel 已改，本脚本：
1. 双写 recon_audit_detail（权威源）+ recon_current_rule（UI）
2. notify_rules_changed 热重载（递增修订号，运行中的后端自行刷新）
3. 用既有提取运行重跑 549f72be（华安媒体互联网 2024中报 修订稿）当期比对

用法：
    cd backend && /opt/anaconda3/bin/python3.12 scripts/fix_ufa271_right_column.py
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

TARGET_REPORT_ID = "549f72be-977a-49d6-9519-e605796b0d0b"  # 华安媒体互联网 2024中报 修订稿
OLD_TAIL = "合计_行业类别"
NEW_TAIL = "合计_公允价值（元）"


def main() -> int:
    engine = create_engine(settings.DATABASE_URL)
    db = Session(engine)

    print("[1] 双写规则修复")
    detail = db.query(ReconAuditDetail).filter(
        ReconAuditDetail.rule_sheet == "当期勾稽",
        ReconAuditDetail.rule_no == "271",
    ).one()
    assert OLD_TAIL in detail.standardized_formula, detail.standardized_formula
    new_formula = detail.standardized_formula.replace(OLD_TAIL, NEW_TAIL)

    check = validate_recon_formula(new_formula, rule_no="271", rule_sheet="当期勾稽")
    if not check["valid"]:
        print(f"    ✗ 新公式语法校验失败: {check['error']}")
        return 1
    if check["warnings"]:
        print(f"    语义警告: {check['warnings']}")

    detail.standardized_formula = new_formula
    detail.raw_formula = new_formula
    ui_rule = db.query(ReconCurrentRule).filter(ReconCurrentRule.rule_no == "271").one()
    assert OLD_TAIL in ui_rule.formula, ui_rule.formula
    ui_rule.formula = new_formula
    db.commit()
    print(f"    ✓ {new_formula}")

    print("\n[2] 热重载")
    result = notify_rules_changed(db, None, "fix UFA-271 右端列名 行业类别→公允价值（元）")
    print(f"    ✓ {result}")

    print("\n[3] 重跑修订稿当期比对")
    mgr = get_ufa_rules_manager()
    mgr.load_at_startup()
    rules = mgr.get_reconciliation_rules("current")
    assert any(NEW_TAIL in (r.formula or "") for r in rules), "规则快照未包含修复后公式"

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
        scope="current",
        fund_type=(fund.type or "") if fund else "",
        is_new_fund=False,
        fund_registry=mgr.get_fund_registry(),
        ast_cache=mgr.get_ast_cache(),
    )
    engine.close()
    db.commit()
    print(f"    ✓ summary={summary}")

    print("\n[4] 验证 UFA-271 结果")
    row = (
        db.query(UFAReconciliationResult)
        .join(UFAReconciliationRun, UFAReconciliationResult.run_id == UFAReconciliationRun.id)
        .filter(
            UFAReconciliationRun.report_id == report.id,
            UFAReconciliationRun.scope == "current",
            UFAReconciliationResult.rule_code == "UFA-271",
        )
        .one()
    )
    print(f"    status={row.status} left={row.left_value} right={row.right_value} diff={row.diff_value}")
    print(f"    message={row.message!r}")
    return 0 if row.status == "pass" else 2


if __name__ == "__main__":
    sys.exit(main())
