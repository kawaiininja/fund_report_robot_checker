"""重新钩稽华安媒体互联网混合 2024 中期报告（semi）。

触发场景：规则主表 UFA-610/611/612/613 已改为外层 ROUND，但 ae0df05e (semi)
的 cross run 是改前生成的旧快照，需要重跑刷新。

用法：
    cd backend && /opt/anaconda3/bin/python3.12 scripts/rerun_huamac_semi_2024_reconciliation.py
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

TARGET_REPORT_ID = "ae0df05e-a42e-4670-82a6-cca454efc3a0"  # 华安媒体互联网混合 2024 中期报告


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
    print("[6] 检查 UFA-610/611/612/613 钩稽结果")
    target_rules = db.query(UFAReconciliationResult).filter(
        UFAReconciliationResult.rule_code.in_(["UFA-610", "UFA-611", "UFA-612", "UFA-613"]),
    ).order_by(UFAReconciliationResult.created_at.desc()).limit(4).all()
    for r in target_rules:
        print(f"    {r.rule_code}: {r.status}")
        print(f"      left:  {r.left_value}")
        print(f"      right: {r.right_value}")
        print(f"      diff:  {r.diff_value}")
        # 验证 ROUND 位置：应以 "ROUND((" 开头
        is_outer = r.formula.strip().startswith("ROUND(")
        print(f"      外层 ROUND: {'✓' if is_outer else '✗ 仍是内层'}")

    print("\n" + "=" * 80)
    print("[7] 全部结果状态分布")
    all_results = db.query(UFAReconciliationResult).filter(
        UFAReconciliationResult.run_id == result.recon_run_id
    ).all()
    status_counter = Counter(r.status for r in all_results)
    print(f"    {dict(status_counter)}")
    print(f"\n  前端审核工作台: http://localhost:5173/audit/{report.id}")

    db.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
