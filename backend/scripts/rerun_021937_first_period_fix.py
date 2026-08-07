"""重跑 021937 华安半导体 2025 中报+年报，验证首期报告修复（P1/P2/P4）。

修复内容（问题中心 49 条根因分析）：
- P1 引擎首期判定：引用 …_上年度/_前年度 期间列且基金成立日（2025-03-11）
  晚于所引上年度末的规则判 N/A 跳过，不再落 field_missing（消除 45 条
  「[提取缺失] 数据稽核」误报）；DbConfigLoader 接通 fund.established_date。
- P2 采集清单「无」判定：DOCX 正文块中表名紧随「无。」等空披露声明时不报
  缺失（消除 2 条 6.4.7.11.x 债券投资收益 warning）。
- P4 作用域消除：run_channel_u 收尾自动将本次未再检出的通道 U 旧问题单
  置「已消除」。

顺序：先中报后年报——年报跨期勾稽依赖最新中报提取运行。

用法：
    cd backend && /opt/anaconda3/bin/python3.12 scripts/rerun_021937_first_period_fix.py
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

_BACKEND = Path(__file__).resolve().parent.parent
if str(_BACKEND) not in sys.path:
    sys.path.insert(0, str(_BACKEND))

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.models import AuditIssue, Report

REPORTS = [
    ("1a25e45a-7dab-4fcf-9765-39d88547a8d7", "2025 中报"),
    ("47859581-da28-4aa4-a07e-b79f3e59c76f", "2025 年报"),
]

failures: list[str] = []


def check(ok: bool, label: str, detail: str = "") -> None:
    mark = "✓" if ok else "✗"
    print(f"    {mark} {label}" + (f" — {detail}" if detail and not ok else ""))
    if not ok:
        failures.append(f"{label} {detail}")


def _resolve_file(report: Report) -> Path | None:
    basename = os.path.basename(report.file_url or "")
    for candidate in (
        Path(settings.UPLOAD_DIR) / basename,
        Path(settings.UPLOAD_DIR) / "docs" / basename,
    ):
        if candidate.exists():
            return candidate
    return None


def main() -> int:
    engine = create_engine(settings.DATABASE_URL)
    db = Session(engine)

    from app.services.ufa.rules_manager import get_ufa_rules_manager

    snapshot = get_ufa_rules_manager().load_at_startup()
    print(f"[0] 规则快照: 当期={len(snapshot.get_reconciliation_rules('current'))} "
          f"跨期={len(snapshot.get_reconciliation_rules('cross'))}")

    # 首期判定依赖 establish_date：确认注册表已接通
    registry = snapshot.fund_registry
    fund_info = registry.get_fund("021937")
    check(
        fund_info is not None and fund_info.establish_date == "2025-03-11",
        "注册表 021937 establish_date=2025-03-11",
        f"got {getattr(fund_info, 'establish_date', None)}",
    )

    from app.services.channel_u_service import run_channel_u

    for report_id, label in REPORTS:
        print(f"\n[{label}] report_id={report_id}")
        report = db.query(Report).filter(Report.id == report_id).first()
        if not report:
            check(False, f"{label} 报告存在", "未找到")
            continue
        file_path = _resolve_file(report)
        if not file_path:
            check(False, f"{label} 源文件存在", report.file_url)
            continue
        print(f"    文件: {file_path}")

        pending_before = db.query(AuditIssue).filter(
            AuditIssue.report_id == report.id,
            AuditIssue.status == "待处理",
        ).count()

        try:
            result = run_channel_u(db=db, report=report, file_path=str(file_path))
            db.commit()
        except Exception as exc:
            db.rollback()
            import traceback

            traceback.print_exc()
            check(False, f"{label} Channel U 执行", str(exc))
            continue
        if result is None:
            check(False, f"{label} Channel U 返回非空", "None（非 DOCX？）")
            continue

        summary = result.summary
        print(f"    规则: total={summary.get('rules_total')} "
              f"failed={summary.get('rules_failed')} "
              f"skipped={summary.get('rules_skipped')} "
              f"status={summary.get('status')}")
        print(f"    本次产出问题候选: {len(result.issues)}")

        prior_year_issues = [
            i for i in result.issues
            if i.title.startswith("[提取缺失] 数据稽核")
        ]
        collection_issues = [
            i for i in result.issues if "应采集表未找到" in i.title
        ]
        check(
            not prior_year_issues,
            f"{label} 无上年度类「提取缺失 数据稽核」问题",
            f"{len(prior_year_issues)} 条: {[i.title for i in prior_year_issues[:3]]}",
        )
        check(
            not collection_issues,
            f"{label} 无「应采集表未找到」问题",
            f"{len(collection_issues)} 条: {[i.title for i in collection_issues[:3]]}",
        )

        pending_after = db.query(AuditIssue).filter(
            AuditIssue.report_id == report.id,
            AuditIssue.status == "待处理",
        ).count()
        eliminated = db.query(AuditIssue).filter(
            AuditIssue.report_id == report.id,
            AuditIssue.status == "已消除",
        ).count()
        print(f"    待处理: {pending_before} → {pending_after}；已消除累计 {eliminated}")
        check(pending_after == 0, f"{label} 待处理问题清零", f"剩余 {pending_after}")

    print()
    if failures:
        print(f"✗ {len(failures)} 项未通过:")
        for f in failures:
            print(f"  - {f}")
        return 1
    print("✓ 全部验证通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
