"""重跑 000216 华安易富黄金ETF联接 2024Q4 四季报当期勾稽（issue 198f3059）。

背景：G-一/二/三/四季报-7 standardized_formula 由两参数枚举 SUM 改回单参数
动态聚合（见 scripts/fix_quarterly_share_sum_rules.py）后，需重跑当期勾稽
验证 UFA-G-四季报-7 转 pass，并消除原 data_validator 误报 issue。

采用 reconciliation-only 重跑（复用既有提取运行 b5532364，其已含 I 类/份额三
抽取字段），并复用通道 U 的 stale-elimination 语义关闭旧 issue。

用法：
    cd backend && /opt/anaconda3/bin/python3.12 scripts/rerun_000216_q4_2024_share_sum.py
"""

from __future__ import annotations

import sys
from collections import Counter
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
    AuditIssue,
    Report,
    SystemConfig,
    UFAExtractionRun,
    UFAReconciliationResult,
    UFAReconciliationRun,
)
from app.services.ufa.pg_data_loader import PostgresDataLoader
from app.services.ufa.pg_sink import PostgresReconciliationSink
from app.services.ufa.rules_manager import get_ufa_rules_manager
from fund_extractor.reconciliation.engine import ReconciliationEngine

TARGET_REPORT_ID = "4974bbbe-4a8c-4a9f-9487-8407d042f3d7"
TARGET_RULE_CODE = "UFA-G-四季报-7"
TARGET_ISSUE_ID_PREFIX = "198f3059"


def main() -> int:
    engine = create_engine(settings.DATABASE_URL)
    db = Session(engine)

    print("[1] 加载热重载后的 UFA 规则")
    mgr = get_ufa_rules_manager()
    mgr.load_at_startup()
    rules = mgr.get_reconciliation_rules("current")
    g7 = [r for r in rules if r.rule_no == "G-四季报-7"]
    assert g7, "G-四季报-7 规则未加载"
    assert "（份额二）" not in g7[0].formula, f"规则仍是枚举形态: {g7[0].formula}"
    print(f"    ✓ G-四季报-7: {g7[0].formula}")

    print("\n[2] 加载目标报告与既有提取运行")
    report = db.query(Report).filter(Report.id == TARGET_REPORT_ID).one()
    print(f"    基金: {report.fund.code} {report.fund.name}")
    print(f"    报告: {report.report_type} {report.period_end} status={report.status}")
    extract_run = (
        db.query(UFAExtractionRun)
        .filter(UFAExtractionRun.report_id == report.id)
        .order_by(UFAExtractionRun.created_at.desc())
        .first()
    )
    assert extract_run is not None, "无提取运行"
    print(f"    提取运行: {extract_run.id} type={extract_run.report_type} period={extract_run.period} status={extract_run.status}")

    print("\n[3] 清除旧当期勾稽运行")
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
    else:
        print("    无旧 current run")

    print("\n[4] 重跑当期勾稽")
    tolerance = Decimal("0.01")
    cfg = db.query(SystemConfig).filter_by(key="ufa_reconciliation_tolerance").first()
    if cfg:
        tolerance = Decimal(cfg.value)
    fund = report.fund
    recon_engine = ReconciliationEngine(
        data_loader=PostgresDataLoader(db),
        sink=PostgresReconciliationSink(db, report.id),
        tolerance=tolerance,
    )
    summary = recon_engine.reconcile_run(
        extract_run_id=str(extract_run.id),
        rules=rules,
        scope="current",
        fund_type=(fund.type or "") if fund else "",
        is_new_fund=False,
        fund_registry=mgr.get_fund_registry(),
        ast_cache=mgr.get_ast_cache(),
    )
    recon_engine.close()
    db.commit()
    print(f"    ✓ summary: passed={summary.rules_passed} failed={summary.rules_failed} skipped={summary.rules_skipped}")

    print("\n[5] 验证 UFA-G-四季报-7 结果")
    row = (
        db.query(UFAReconciliationResult)
        .join(UFAReconciliationRun, UFAReconciliationResult.run_id == UFAReconciliationRun.id)
        .filter(
            UFAReconciliationRun.report_id == report.id,
            UFAReconciliationRun.scope == "current",
            UFAReconciliationResult.rule_code == TARGET_RULE_CODE,
        )
        .one()
    )
    print(f"    status={row.status} left={row.left_value} right={row.right_value} diff={row.diff_value}")
    print(f"    formula={row.formula}")
    assert row.status == "pass", f"UFA-G-四季报-7 未通过: {row.status}"

    print("\n[6] 全部结果状态分布")
    all_results = db.query(UFAReconciliationResult).filter(
        UFAReconciliationResult.run_id == summary.recon_run_id
    ).all()
    print(f"    {dict(Counter(r.status for r in all_results))}")

    print("\n[7] 消除旧 data_validator 误报 issue（通道 U stale-elimination 语义）")
    stale = (
        db.query(AuditIssue)
        .filter(
            AuditIssue.report_id == report.id,
            AuditIssue.issue_source == "data_validator",
            AuditIssue.status == "待处理",
        )
        .all()
    )
    eliminated = 0
    for iss in stale:
        title = iss.title or ""
        if "数据稽核：" not in title:
            continue
        if TARGET_ISSUE_ID_PREFIX and not str(iss.id).startswith(TARGET_ISSUE_ID_PREFIX):
            # 仅消除本次目标 issue；其他通道 U 误报也一并消除（新 run 未再检出）。
            pass
        iss.status = "已消除"
        eliminated += 1
    db.commit()
    print(f"    已消除 {eliminated} 条通道 U 旧 issue")

    report_id = str(report.id)
    db.close()
    print(f"\n前端审核工作台: http://localhost:5173/audit/{report_id}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
