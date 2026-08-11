"""重跑华安安平6个月定开债三期年报 Channel U，验证 3.1 借表头修复（5 条「提示」根因）。

触发场景：单份额类别年报 3.1 表（单行表头 + 3 个年度数据列）被 extract_31
的借表头启发式吃掉首行数据（本期已实现收益），generic 兜底生成绝对年份键
（…_2025年），导致 UFA-13/33/34 跨期勾稽 field_missing（问题中心 5 条
severity=info 的「[提取缺失] 数据稽核：跨期勾稽」记录）。

修复后重跑顺序：2023 → 2024 → 2025（跨期勾稽依赖前一年报的最新提取快照：
2025 年报 UFA-13/33 引用 2024 年报，UFA-34 引用 2023 年报）。

用法：
    cd backend && /opt/anaconda3/bin/python3.12 scripts/rerun_anping_annuals_fix31_borrow.py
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
from app.services.ufa.rules_manager import get_ufa_rules_manager

# 顺序即重跑顺序：跨期引用链 2025 → 2024 → 2023，先刷历史快照
TARGETS = [
    ("d30a98b3-b32c-4d51-8fd3-1800533e9a7f", "2023 年报（被 UFA-34 前年报 引用）"),
    ("87d18881-0f9d-4336-a102-1c77ce9848ce", "2024 年报（2 条提示 + 被 2025 引用）"),
    ("4a341f65-acda-4e39-9c0a-ee7051d81c08", "2025 年报（3 条提示）"),
]
TARGET_RULES = ["UFA-13", "UFA-33", "UFA-34"]
# 修复后应存在的相对期间键（build_ufa_key 顺序: table_share_item_period）
EXPECT_FIELD = "3.1 主要会计数据和财务指标_（份额一）_本期已实现收益_"
# 修复前 generic 兜底生成的绝对年份键模式（修复后不应再出现）
BAD_FIELD_PATTERNS = ("%_本期已实现收益_2023年", "%_本期已实现收益_2024年", "%_本期已实现收益_2025年")


def _resolve_file_path(file_url: str) -> Path:
    basename = os.path.basename(file_url or "")
    path = Path(settings.UPLOAD_DIR) / basename
    if not path.exists():
        path = Path(settings.UPLOAD_DIR) / "docs" / basename
    return path


def _clear_old(db: Session, report: Report) -> None:
    """清除旧 data_validator issue + 旧提取/钩稽运行（重跑前刷新快照）。"""
    old_issues = db.query(AuditIssue).filter(
        AuditIssue.report_id == report.id,
        AuditIssue.issue_source == "data_validator",
    ).all()
    for iss in old_issues:
        db.delete(iss)
    print(f"    已删除 {len(old_issues)} 条旧 data_validator issue")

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


def _persist_issues(db: Session, report: Report, result) -> int:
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
    return saved


def main() -> int:
    engine = create_engine(settings.DATABASE_URL)
    db = Session(engine)

    print("[0] 加载 UFA 规则")
    mgr = get_ufa_rules_manager()
    mgr.load_at_startup()
    if not mgr.snapshot:
        print("    ✗ 规则快照为空")
        return 1

    failures = 0
    for report_id, label in TARGETS:
        print("\n" + "=" * 80)
        print(f"[重跑] {label}  report_id={report_id}")
        report = db.query(Report).filter(Report.id == report_id).first()
        if not report:
            print("    ✗ 报告不存在")
            failures += 1
            continue
        file_path = _resolve_file_path(report.file_url)
        if not file_path.exists():
            print(f"    ✗ 文件不存在: {file_path}")
            failures += 1
            continue

        _clear_old(db, report)

        from app.services.channel_u_service import run_channel_u

        try:
            result = run_channel_u(db=db, report=report, file_path=str(file_path))
            db.commit()
        except Exception as e:
            db.rollback()
            print(f"    ✗ 核对失败: {e}")
            import traceback
            traceback.print_exc()
            failures += 1
            continue
        if result is None:
            print("    ✗ 核对返回 None")
            failures += 1
            continue
        saved = _persist_issues(db, report, result)
        print(f"    ✓ 核对完成: rules_total={result.summary.get('rules_total')} "
              f"failed={result.summary.get('rules_failed')} "
              f"skipped={result.summary.get('rules_skipped')}，持久化 {saved} 条 issue")

        # --- 验证 1：本期已实现收益的键形态 ---
        rows = db.query(UFAFieldValue).filter(
            UFAFieldValue.run_id == result.extract_run_id,
            UFAFieldValue.ufa_address.like("%本期已实现收益%"),
        ).all()
        addrs = sorted({r.ufa_address for r in rows})
        print("    本期已实现收益键:")
        for a in addrs:
            print(f"      {a}")
        good = [a for a in addrs if EXPECT_FIELD in a]
        bad = [a for a in addrs if any(
            a.endswith(p.lstrip("%")) for p in BAD_FIELD_PATTERNS
        )]
        if bad:
            print(f"    ✗ 仍存在绝对年份键: {bad}")
            failures += 1
        elif not good:
            print("    ✗ 未抽到相对期间键（（份额一）_本期已实现收益_本年度…）")
            failures += 1
        else:
            print(f"    ✓ 相对期间键 {len(good)} 个，无绝对年份键")

        # --- 验证 2：UFA-13/33/34 钩稽状态 ---
        recon_runs = db.query(UFAReconciliationRun).filter(
            UFAReconciliationRun.extract_run_id == result.extract_run_id
        ).all()
        recon_ids = [r.id for r in recon_runs]
        rule_rows = db.query(UFAReconciliationResult).filter(
            UFAReconciliationResult.run_id.in_(recon_ids),
            UFAReconciliationResult.rule_code.in_(TARGET_RULES),
        ).order_by(UFAReconciliationResult.rule_code).all() if recon_ids else []
        if not rule_rows:
            print("    （UFA-13/33/34 本期未执行，可能不在 scope）")
        for rr in rule_rows:
            print(f"    {rr.rule_code}: status={rr.status} "
                  f"left={rr.left_value} right={rr.right_value} diff={rr.diff_value}")
            if rr.status == "field_missing":
                failures += 1
                print(f"      ✗ 仍 field_missing: {rr.message}")

    print("\n" + "=" * 80)
    print("[汇总] 剩余 severity=info 的 audit_issue（应只剩非提取缺失类）:")
    for report_id, label in TARGETS:
        infos = db.query(AuditIssue).filter(
            AuditIssue.report_id == report_id,
            AuditIssue.severity == "info",
        ).all()
        print(f"  {label}: {len(infos)} 条")
        for iss in infos:
            print(f"    - {iss.title}")
        remaining_31 = [i for i in infos if "本期已实现收益" in (i.description or "")]
        if remaining_31:
            failures += 1
            print(f"    ✗ 仍有 {len(remaining_31)} 条本期已实现收益提取缺失")

    db.close()
    print(f"\n{'✓ 全部验证通过' if failures == 0 else f'✗ {failures} 项验证失败'}")
    return 0 if failures == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
