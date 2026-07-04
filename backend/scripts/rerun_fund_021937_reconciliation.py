"""重新跑批基金 021937 的核对流程。

被核对报告：2026 Q1 季报（id=8af60e82-046b-4e47-a74e-71ed8e20a133）
历史报告：2025 年全部报告（semi/q2/q3/annual/q4）
核对范围：当期勾稽 + 跨期勾稽
展示要求：全部结果（通过 + 失败 + 跳过 + 字段缺失），不遗漏任何状态

用法：
    cd backend && python scripts/rerun_fund_021937_reconciliation.py
"""

from __future__ import annotations

import os
import sys
from collections import Counter
from pathlib import Path

# 确保 backend 在 path
_BACKEND = Path(__file__).resolve().parent.parent
if str(_BACKEND) not in sys.path:
    sys.path.insert(0, str(_BACKEND))

from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.models import (
    Report,
    UFAExtractionRun,
    UFAFieldValue,
    UFAReconciliationResult,
    UFAReconciliationRun,
)
from app.services.ufa.rules_manager import get_ufa_rules_manager

FUND_CODE = "021937"
TARGET_REPORT_ID = "8af60e82-046b-4e47-a74e-71ed8e20a133"  # 2026 Q1


def main() -> int:
    engine = create_engine(settings.DATABASE_URL)
    db = Session(engine)

    # ---- 1. 加载 UFA 规则 ----
    print("=" * 80)
    print(f"[1] 加载 UFA 规则 (RULE_SOURCE={getattr(settings, 'RULE_SOURCE', 'db')})")
    rules_dir = settings.resolved_ufa_rules_dir()
    print(f"    rules_dir: {rules_dir}")
    mgr = get_ufa_rules_manager()
    mgr.load_at_startup(rules_dir)
    snapshot = mgr.snapshot
    if snapshot:
        current_rules = snapshot.get_reconciliation_rules("current")
        cross_rules = snapshot.get_reconciliation_rules("cross")
        print(f"    当期勾稽规则: {len(current_rules)} 条")
        print(f"    跨期勾稽规则: {len(cross_rules)} 条")
        print(f"    AST 缓存: {'已预编译' if snapshot.ast_cache else '无'}")
        if snapshot.parse_errors:
            print(f"    ⚠ 解析错误: {len(snapshot.parse_errors)} 条")
    else:
        print("    ⚠ 规则快照为空")
        return 1

    # ---- 2. 查找被核对报告 ----
    print("\n" + "=" * 80)
    print("[2] 被核对报告")
    report = db.query(Report).filter(Report.id == TARGET_REPORT_ID).first()
    if not report:
        print(f"    ✗ 报告不存在: {TARGET_REPORT_ID}")
        return 1
    fund = report.fund
    print(f"    基金: {fund.code} {fund.name} ({fund.type})")
    print(f"    报告: type={report.report_type} period_end={report.period_end} status={report.status}")

    # 解析文件路径
    file_url = report.file_url or ""
    basename = os.path.basename(file_url)
    file_path = Path(settings.UPLOAD_DIR) / basename
    if not file_path.exists():
        file_path = Path(settings.UPLOAD_DIR) / "docs" / basename
    if not file_path.exists():
        print(f"    ✗ 文件不存在: {file_path}")
        return 1
    print(f"    文件: {file_path} ({file_path.stat().st_size} bytes)")

    # ---- 3. 清除被核对报告的旧 UFA 数据和 audit_issue ----
    print("\n" + "=" * 80)
    print("[3] 清除旧 UFA 数据和 audit_issue（被核对报告）")
    from app.models.models import AuditIssue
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
    print(f"    已清除 {len(old_runs)} 个提取运行及其关联数据")

    # ---- 4. 执行 Channel U 核对 ----
    print("\n" + "=" * 80)
    print("[4] 执行 Channel U 核对（当期 + 跨期）")
    from app.services.channel_u_service import run_channel_u

    try:
        result = run_channel_u(
            db=db,
            report=report,
            file_path=str(file_path),
        )
        db.commit()
    except Exception as e:
        db.rollback()
        print(f"    ✗ 核对失败: {e}")
        import traceback
        traceback.print_exc()
        return 1

    if result is None:
        print("    ✗ 核对返回 None（非 DOCX 文件？）")
        return 1

    print(f"    ✓ 核对完成")
    print(f"    提取运行 ID: {result.extract_run_id}")
    print(f"    勾稽运行 ID: {result.recon_run_id}")
    print(f"    持久化字段数: {result.summary.get('fields_persisted', 0)}")
    print(f"    规则总数: {result.summary.get('rules_total', 0)}")
    print(f"    失败数: {result.summary.get('rules_failed', 0)}")
    print(f"    跳过数: {result.summary.get('rules_skipped', 0)}")
    print(f"    状态: {result.summary.get('status', 'unknown')}")
    print(f"    生成 issue 数: {len(result.issues)}")

    # ---- 4b. 持久化 Channel U issue 到 audit_issue 表 ----
    print("\n    持久化 issue 到 audit_issue 表...")
    import uuid as _uuid
    saved_count = 0
    for candidate in result.issues:
        is_channel_u = candidate.rule_code.startswith("UFA-")
        highlight_type = "table" if (candidate.node_id or "").startswith("table_") else "text"
        highlight_pos = None
        if candidate.node_id:
            highlight_pos = {
                "type": highlight_type,
                "nodeId": candidate.node_id,
            }
            if candidate.recon_detail:
                highlight_pos["recon"] = candidate.recon_detail
        issue = AuditIssue(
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
        )
        db.add(issue)
        saved_count += 1
    db.commit()
    print(f"    已持久化 {saved_count} 条 audit_issue")

    # ---- 5. 查询全部勾稽结果（含通过） ----
    print("\n" + "=" * 80)
    print("[5] 全部勾稽结果明细")

    recon_runs = db.query(UFAReconciliationRun).filter(
        UFAReconciliationRun.extract_run_id == result.extract_run_id
    ).order_by(UFAReconciliationRun.scope).all()

    all_results: list[UFAReconciliationResult] = []
    for rr in recon_runs:
        results = db.query(UFAReconciliationResult).filter(
            UFAReconciliationResult.run_id == rr.id
        ).all()
        print(f"\n    --- 勾稽运行: scope={rr.scope} status={rr.status} ---")
        print(f"    规则总数={rr.rules_total} 通过={rr.rules_passed} 失败={rr.rules_failed} 跳过={rr.rules_skipped}")
        all_results.extend(results)

    # ---- 6. 按状态分组统计 ----
    print("\n" + "=" * 80)
    print("[6] 结果统计（按状态）")
    status_counter = Counter(r.status for r in all_results)
    severity_counter = Counter(r.severity for r in all_results if r.status != "pass")
    print(f"    总结果数: {len(all_results)}")
    for status, count in status_counter.most_common():
        pct = count / len(all_results) * 100 if all_results else 0
        print(f"    {status:25s}: {count:5d} ({pct:.1f}%)")
    if severity_counter:
        print(f"\n    非通过结果按严重级别:")
        for sev, count in severity_counter.most_common():
            print(f"    {sev:25s}: {count:5d}")

    # ---- 7. 展示全部结果明细 ----
    print("\n" + "=" * 80)
    print("[7] 全部核对结果明细（完整展示，含通过/失败/跳过）")
    print("=" * 80)

    # 按状态分组展示
    status_order = ["failed", "field_missing", "evaluation_failed", "formula_parse_failed", "skipped", "pass"]

    for status in status_order:
        status_results = [r for r in all_results if r.status == status]
        if not status_results:
            continue

        status_label = {
            "pass": "✓ 核对一致（PASS）",
            "failed": "✗ 核对不一致（FAILED）",
            "field_missing": "⚠ 字段缺失（FIELD_MISSING）",
            "skipped": "⊘ 跳过（SKIPPED）",
            "evaluation_failed": "⚠ 求值失败（EVALUATION_FAILED）",
            "formula_parse_failed": "⚠ 公式解析失败（FORMULA_PARSE_FAILED）",
        }.get(status, status)

        print(f"\n{'─' * 80}")
        print(f"  {status_label}  —  共 {len(status_results)} 条")
        print(f"{'─' * 80}")

        for i, r in enumerate(status_results, 1):
            print(f"\n  [{i}] 规则: {r.rule_code} | {r.rule_name}")
            print(f"      公式: {r.formula}")
            print(f"      严重级别: {r.severity}")
            if r.left_value is not None:
                print(f"      左值: {r.left_value}")
            if r.right_value is not None:
                print(f"      右值: {r.right_value}")
            if r.diff_value is not None:
                print(f"      差异: {r.diff_value}")
            if r.message:
                msg = r.message[:200] + "..." if len(r.message or "") > 200 else r.message
                print(f"      消息: {msg}")
            if r.source_table_index is not None:
                print(f"      表格索引: {r.source_table_index}")

    # ---- 8. 展示提取的字段值 ----
    print("\n" + "=" * 80)
    print("[8] 提取的字段值（前 30 条）")
    print("=" * 80)
    field_values = db.query(UFAFieldValue).filter(
        UFAFieldValue.run_id == result.extract_run_id
    ).limit(30).all()
    print(f"    总字段数: {db.query(UFAFieldValue).filter(UFAFieldValue.run_id == result.extract_run_id).count()}")
    for i, fv in enumerate(field_values, 1):
        print(f"  [{i}] {fv.ufa_address}: {fv.raw_value} (numeric={fv.numeric_value})")

    # ---- 9. 汇总 ----
    print("\n" + "=" * 80)
    print("[9] 核对汇总")
    print("=" * 80)
    print(f"  基金: {fund.code} {fund.name}")
    print(f"  被核对报告: {report.report_type} {report.period_end}")
    print(f"  提取字段数: {result.summary.get('fields_persisted', 0)}")
    print(f"  勾稽结果总数: {len(all_results)}")
    print(f"    通过: {status_counter.get('pass', 0)}")
    print(f"    失败: {status_counter.get('failed', 0)}")
    print(f"    字段缺失: {status_counter.get('field_missing', 0)}")
    print(f"    跳过: {status_counter.get('skipped', 0)}")
    print(f"    求值失败: {status_counter.get('evaluation_failed', 0)}")
    print(f"    公式解析失败: {status_counter.get('formula_parse_failed', 0)}")
    print(f"  生成审核 issue 数: {len(result.issues)}")
    print(f"\n  前端审核工作台地址: http://localhost:5173/reports/{report.id}/audit")

    db.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
