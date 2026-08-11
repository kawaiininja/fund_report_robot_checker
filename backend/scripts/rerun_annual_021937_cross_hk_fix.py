"""重跑 021937 华安半导体 2025 年报（report 47859581）验证跨期港股通修复。

背景：跨期勾稽 212/215/218/221 左值（年报 7.1/7.4.7.2/8.1 股票投资，口径含
港股通）原本只对比四季报 5.2.1 境内合计，持有港股通的基金必误报
（issue 14e3addc 遗留事项 1）。已参照 UFA-271 在右端加 NZ(四季报_5.2.3
港股通合计)。

本基金 2025 四季报（d8d02215）已用修复后的命名/要素规则重新提取：
境内合计 23,094,398.80 + 港股通合计 2,901,323.28 = 25,995,722.08。
年报重跑后跨期勾稽四季报_ 前缀将解析到该提取运行。

验证点：
- 跨期结果 UFA-K212/K215/K218/K221 使用含 NZ 的新公式
- 四条规则状态 pass（若年报披露与四季报一致）
- 勾稽结果不产生这四条规则的问题单

用法：
    cd backend && /opt/anaconda3/bin/python3.12 scripts/rerun_annual_021937_cross_hk_fix.py
"""

from __future__ import annotations

import os
import sys
import uuid as _uuid
from collections import Counter
from pathlib import Path

_BACKEND = Path(__file__).resolve().parent.parent
if str(_BACKEND) not in sys.path:
    sys.path.insert(0, str(_BACKEND))

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.models import (
    AuditIssue,
    Report,
    UFAExtractionRun,
    UFAFieldValue,
    UFAReconciliationResult,
    UFAReconciliationRun,
)

TARGET_REPORT_ID = "47859581-da28-4aa4-a07e-b79f3e59c76f"  # 021937 2025 年报
TARGET_CODES = {"UFA-K212", "UFA-K215", "UFA-K218", "UFA-K221"}

failures: list[str] = []


def check(ok: bool, label: str, detail: str = "") -> None:
    mark = "✓" if ok else "✗"
    print(f"    {mark} {label}" + (f" — {detail}" if detail and not ok else ""))
    if not ok:
        failures.append(f"{label} {detail}")


def main() -> int:
    engine = create_engine(settings.DATABASE_URL)
    db = Session(engine)

    print("[1] 定位报告与源文件")
    report = db.query(Report).filter(Report.id == TARGET_REPORT_ID).first()
    if not report:
        print(f"    ✗ 报告不存在: {TARGET_REPORT_ID}")
        return 1
    fund = report.fund
    print(f"    基金: {fund.code} {fund.name} ({fund.type})")
    print(f"    报告: type={report.report_type} period_end={report.period_end}")

    basename = os.path.basename(report.file_url or "")
    file_path = Path(settings.UPLOAD_DIR) / basename
    if not file_path.exists():
        file_path = Path(settings.UPLOAD_DIR) / "docs" / basename
    if not file_path.exists():
        print(f"    ✗ 文件不存在: {file_path}")
        return 1
    print(f"    文件: {file_path}")

    print("\n[2] 清除旧 UFA 数据与 data_validator 问题单")
    old_issues = db.query(AuditIssue).filter(
        AuditIssue.report_id == report.id,
        AuditIssue.issue_source == "data_validator",
    ).all()
    for iss in old_issues:
        db.delete(iss)
    old_runs = db.query(UFAExtractionRun).filter(
        UFAExtractionRun.report_id == report.id
    ).all()
    for run in old_runs:
        for rr in db.query(UFAReconciliationRun).filter(
            UFAReconciliationRun.extract_run_id == run.id
        ).all():
            db.query(UFAReconciliationResult).filter(
                UFAReconciliationResult.run_id == rr.id
            ).delete()
            db.delete(rr)
        db.query(UFAFieldValue).filter(UFAFieldValue.run_id == run.id).delete()
        db.delete(run)
    db.commit()
    print(f"    已清除 {len(old_issues)} 条问题单、{len(old_runs)} 个提取运行")

    print("\n[3] 执行 Channel U（提取 + 当期/跨期勾稽）")
    # 先加载规则快照：未加载时 get_reconciliation_rules 只回退内置规则，
    # 勾稽几乎不执行（rules_total=1 的假象）
    from app.services.ufa.rules_manager import get_ufa_rules_manager

    snapshot = get_ufa_rules_manager().load_at_startup()
    print(f"    规则快照: 当期={len(snapshot.get_reconciliation_rules('current'))} "
          f"跨期={len(snapshot.get_reconciliation_rules('cross'))}")

    from app.services.channel_u_service import run_channel_u

    try:
        result = run_channel_u(db=db, report=report, file_path=str(file_path))
        db.commit()
    except Exception as exc:
        db.rollback()
        import traceback
        traceback.print_exc()
        print(f"    ✗ 核对失败: {exc}")
        return 1
    if result is None:
        print("    ✗ 核对返回 None（非 DOCX？）")
        return 1
    print(f"    提取运行: {result.extract_run_id}")

    print("\n[4] 持久化新问题单")
    saved = 0
    for candidate in result.issues:
        is_channel_u = candidate.rule_code.startswith("UFA-")
        highlight_pos = None
        if candidate.node_id:
            highlight_pos = {
                "type": "table" if candidate.node_id.startswith("table_") else "text",
                "nodeId": candidate.node_id,
            }
            if candidate.recon_detail:
                highlight_pos["recon"] = candidate.recon_detail
        db.add(AuditIssue(
            id=_uuid.uuid4(),
            report_id=report.id,
            severity=candidate.severity,
            section=candidate.section_id or "数据稽核",
            section_title="数据稽核",
            title=candidate.title,
            description=candidate.description or "",
            highlight_pos=highlight_pos,
            diff_value=candidate.diff_value or "",
            status="待处理",
            issue_source="data_validator" if is_channel_u else None,
            element_type="data" if is_channel_u else None,
        ))
        saved += 1
    db.commit()
    print(f"    已持久化 {saved} 条")

    print("\n[5] 验证：跨期 212/215/218/221 使用新公式且通过")
    recon_runs = db.query(UFAReconciliationRun).filter(
        UFAReconciliationRun.extract_run_id == result.extract_run_id
    ).all()
    all_results = [
        r for rr in recon_runs
        for r in db.query(UFAReconciliationResult).filter(
            UFAReconciliationResult.run_id == rr.id).all()
    ]
    targets = {r.rule_code: r for r in all_results if r.rule_code in TARGET_CODES}
    check(len(targets) == 4, "四条目标规则均有结果",
          f"got {sorted(targets)}")
    for code in sorted(targets):
        row = targets[code]
        has_nz = "NZ(四季报_5.2.3" in row.formula
        check(has_nz, f"{code} 公式含 NZ(港股通合计)", row.formula[:120])
        check(row.status == "pass", f"{code} 状态 pass",
              f"status={row.status} left={row.left_value} right={row.right_value} msg={row.message}")
        print(f"    {code}: 左={row.left_value} 右={row.right_value} 状态={row.status}")

    print("\n[6] 验证：问题单不含这四条规则")
    issues = db.query(AuditIssue).filter(
        AuditIssue.report_id == report.id,
        AuditIssue.issue_source == "data_validator",
    ).all()
    bad = [i for i in issues
           if (i.highlight_pos or {}).get("recon", {}).get("ruleCode") in TARGET_CODES]
    check(not bad, "audit_issue 无 K212/K215/K218/K221 问题单",
          f"仍有 {len(bad)} 条")

    status_counter = Counter(r.status for r in all_results)
    print(f"\n    勾稽结果状态分布: {dict(status_counter)}")
    failed_rows = [r for r in all_results if r.status == "failed"]
    if failed_rows:
        print(f"    失败规则 {len(failed_rows)} 条（供排查）:")
        for r in failed_rows[:10]:
            print(f"      {r.rule_code} left={r.left_value} right={r.right_value}")

    print("\n" + ("=" * 60))
    if failures:
        print(f"✗ {len(failures)} 项验证失败:")
        for f in failures:
            print(f"  - {f}")
        return 1
    print("✓ 全部验证通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
