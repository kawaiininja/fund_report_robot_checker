"""重新钩稽华安媒体互联网混合 2024Q1 报告。

触发场景：用户反馈问题清单中"G-一季报-7"钩稽异常，根因是 SUM 公式漏了"（份额二）"参数。
修复公式后通过本脚本清除旧 UFA 数据、重跑 Channel U 核对、刷新 audit_issue。

用法：
    cd backend && /opt/anaconda3/bin/python3.12 scripts/rerun_huamac_q1_2024_reconciliation.py
"""

from __future__ import annotations

import os
import sys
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
from app.services.ufa.rules_manager import get_ufa_rules_manager

TARGET_REPORT_ID = "c9b0f531-327d-49bb-b922-90b9952841b5"  # 华安媒体互联网混合 2024Q1


def main() -> int:
    engine = create_engine(settings.DATABASE_URL)
    db = Session(engine)

    print("=" * 80)
    print("[1] 加载 UFA 规则")
    mgr = get_ufa_rules_manager()
    mgr.load_at_startup()
    snapshot = mgr.snapshot
    if not snapshot:
        print("    ✗ 规则快照为空")
        return 1
    print(f"    当期勾稽规则: {len(snapshot.get_reconciliation_rules('current'))} 条")
    print(f"    跨期勾稽规则: {len(snapshot.get_reconciliation_rules('cross'))} 条")

    print("\n" + "=" * 80)
    print("[2] 加载目标报告")
    report = db.query(Report).filter(Report.id == TARGET_REPORT_ID).first()
    if not report:
        print(f"    ✗ 报告不存在: {TARGET_REPORT_ID}")
        return 1
    print(f"    基金: {report.fund.code} {report.fund.name}")
    print(f"    报告: {report.report_type} {report.period_end} status={report.status}")

    file_url = report.file_url or ""
    basename = os.path.basename(file_url)
    file_path = Path(settings.UPLOAD_DIR) / basename
    if not file_path.exists():
        file_path = Path(settings.UPLOAD_DIR) / "docs" / basename
    if not file_path.exists():
        print(f"    ✗ 文件不存在: {file_path}")
        return 1
    print(f"    文件: {file_path}")

    print("\n" + "=" * 80)
    print("[3] 清除旧 UFA 提取/钩稽数据 + audit_issue")
    old_issues = db.query(AuditIssue).filter(
        AuditIssue.report_id == report.id,
        AuditIssue.issue_source == "data_validator",
    ).all()
    for iss in old_issues:
        db.delete(iss)
    print(f"    已删除 {len(old_issues)} 条 data_validator issue")

    old_runs = db.query(UFAExtractionRun).filter(
        UFAExtractionRun.report_id == report.id
    ).all()
    for run in old_runs:
        old_recon = db.query(UFAReconciliationRun).filter(
            UFAReconciliationRun.extract_run_id == run.id
        ).all()
        for rr in old_recon:
            db.query(UFAReconciliationResult).filter(
                UFAReconciliationResult.run_id == rr.id
            ).delete()
            db.delete(rr)
        db.query(UFAFieldValue).filter(UFAFieldValue.run_id == run.id).delete()
        db.delete(run)
    db.commit()
    print(f"    已清除 {len(old_runs)} 个旧提取运行")

    print("\n" + "=" * 80)
    print("[4] 执行 Channel U 核对")
    from app.services.channel_u_service import run_channel_u

    try:
        result = run_channel_u(db=db, report=report, file_path=str(file_path))
        db.commit()
    except Exception as e:
        db.rollback()
        print(f"    ✗ 核对失败: {e}")
        import traceback
        traceback.print_exc()
        return 1

    if result is None:
        print("    ✗ 核对返回 None")
        return 1

    print(f"    ✓ 核对完成: rules_total={result.summary.get('rules_total')} "
          f"failed={result.summary.get('rules_failed')} "
          f"skipped={result.summary.get('rules_skipped')}")

    print("\n" + "=" * 80)
    print("[5] 持久化 issue 到 audit_issue 表")
    import uuid as _uuid
    saved = 0
    for candidate in result.issues:
        is_channel_u = candidate.rule_code.startswith("UFA-")
        highlight_type = "table" if (candidate.node_id or "").startswith("table_") else "text"
        highlight_pos = None
        if candidate.node_id:
            highlight_pos = {"type": highlight_type, "nodeId": candidate.node_id}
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
    print(f"    已持久化 {saved} 条 audit_issue")

    print("\n" + "=" * 80)
    print("[6] 检查 G-一季报-7 钩稽结果")
    target = db.query(UFAReconciliationResult).filter(
        UFAReconciliationResult.run_id == result.recon_run_id,
        UFAReconciliationResult.rule_code == "G-一季报-7",
    ).first()
    if target:
        print(f"    rule_code: {target.rule_code}")
        print(f"    formula:   {target.formula}")
        print(f"    status:    {target.status}")
        print(f"    left:      {target.left_value}")
        print(f"    right:     {target.right_value}")
        print(f"    diff:      {target.diff_value}")
    else:
        print("    ⚠ 未找到 G-一季报-7 钩稽记录")

    print("\n" + "=" * 80)
    print("[7] 全部失败/异常结果")
    all_results = db.query(UFAReconciliationResult).filter(
        UFAReconciliationResult.run_id == result.recon_run_id
    ).all()
    bad = [r for r in all_results if r.status not in ("pass",)]
    print(f"    非 pass 结果: {len(bad)}/{len(all_results)}")
    for r in bad[:20]:
        print(f"      [{r.status}] {r.rule_code}: left={r.left_value} right={r.right_value}")

    status_counter = Counter(r.status for r in all_results)
    print(f"\n    状态分布: {dict(status_counter)}")
    print(f"\n  前端审核工作台: http://localhost:5173/audit/{report.id}")

    db.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
