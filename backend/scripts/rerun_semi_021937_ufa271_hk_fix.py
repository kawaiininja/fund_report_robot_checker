"""重跑 021937 华安半导体 2025 中报（report 1a25e45a）验证三项修复。

修复内容（issue 14e3addc 根因分析）：
1. UFA-271 公式右端加 NZ(港股通合计)：7.1 股票口径含港股通，原公式只比境内合计，
   凡持有港股通的基金必误报（本报告：境内 8,947,174.00 + 港股通 1,006,245.63
   = 9,953,419.63 精确闭合）。
2. 港股通行业表提取串址：命名规则「行业类别&公允价值&占比」同时命中境内表与
   港股通 GICS 表（_TEXT_ALIASES 把「公允价值（人民币）」归一为「公允价值（元）」
   后两表关键词完全一致），每张表被冠以两个标准名重复提取；且 7.2.3 要素规则
   错配为 4 列 B/C（实际港股通表 3 列，项目列 A）。已拆分命名规则
   （境内=代码&行业类别…；港股通=…&非日常生活消费品&通信服务）并改要素规则为 3/A/B。
3. rule_code 跨 sheet 撞名：当期/跨期各有 271 号规则，落库都是 UFA-271；
   跨期规则改为 UFA-K{no} 前缀。

验证点：
- 港股通表字段以 7.2.3 地址提取且列对齐（信息技术=1,006,245.63，合计=1,006,245.63）
- 境内表（table 45）不再产生 7.2.3 地址；港股通表（table 46）不再产生 7.2.1 地址
- UFA-271 状态 pass
- 跨期结果 rule_code 均为 UFA-K*，当期为 UFA-*（无 K）
- audit_issue 不再包含 UFA-271 问题单

用法：
    cd backend && /opt/anaconda3/bin/python3.12 scripts/rerun_semi_021937_ufa271_hk_fix.py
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

TARGET_REPORT_ID = "1a25e45a-7dab-4fcf-9765-39d88547a8d7"  # 021937 2025 中报
HK_TABLE = "7.2.3报告期末按行业分类的投资组合（港股通积极投资）"
DOMESTIC_TABLE = "7.2.1 报告期末按行业分类的境内股票投资组合"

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
    print(f"    规则: total={result.summary.get('rules_total')} "
          f"pass={result.summary.get('rules_passed')} "
          f"failed={result.summary.get('rules_failed')} "
          f"skipped={result.summary.get('rules_skipped')}")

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

    # ---- 验证 ----
    print("\n[5] 验证：港股通表提取（Task 3）")
    fields = db.query(UFAFieldValue).filter(
        UFAFieldValue.run_id == result.extract_run_id
    ).all()
    hk_fields = [f for f in fields if f.ufa_address.startswith(HK_TABLE)]
    hk_total = [f for f in hk_fields if f.label == "合计" and "公允价值" in f.ufa_address]
    hk_it = [f for f in hk_fields if f.label == "信息技术" and "公允价值" in f.ufa_address]
    check(len(hk_fields) > 0, "港股通表以 7.2.3 地址提取", "无 7.2.3 字段")
    check(
        len(hk_total) == 1 and str(hk_total[0].numeric_value) == "1006245.630000",
        "港股通合计=1,006,245.63 且列对齐",
        f"got {[(f.raw_value, str(f.numeric_value)) for f in hk_total]}",
    )
    check(
        len(hk_it) == 1 and str(hk_it[0].numeric_value) == "1006245.630000",
        "港股通信息技术=1,006,245.63",
        f"got {[(f.raw_value, str(f.numeric_value)) for f in hk_it]}",
    )
    stray_domestic = [f for f in hk_fields if f.source_table_index == 45]
    check(not stray_domestic, "境内表（table 45）不再产生 7.2.3 地址",
          f"{len(stray_domestic)} 条")
    domestic_on_46 = [
        f for f in fields
        if f.ufa_address.startswith(DOMESTIC_TABLE) and f.source_table_index == 46
    ]
    check(not domestic_on_46, "港股通表（table 46）不再产生 7.2.1 地址",
          f"{len(domestic_on_46)} 条")

    print("\n[6] 验证：UFA-271 勾稽通过（Task 1）")
    recon_runs = db.query(UFAReconciliationRun).filter(
        UFAReconciliationRun.extract_run_id == result.extract_run_id
    ).all()
    all_results = [
        r for rr in recon_runs
        for r in db.query(UFAReconciliationResult).filter(
            UFAReconciliationResult.run_id == rr.id).all()
    ]
    r271 = [r for r in all_results if r.rule_code == "UFA-271" and "NZ(" in r.formula]
    check(len(r271) == 1, "UFA-271 使用新公式（含 NZ）",
          f"matched {len(r271)} rows")
    if r271:
        row = r271[0]
        check(row.status == "pass", "UFA-271 状态 pass",
              f"status={row.status} left={row.left_value} right={row.right_value} msg={row.message}")
        print(f"    左值={row.left_value} 右值={row.right_value} 状态={row.status}")

    print("\n[7] 验证：rule_code 前缀（Task 2）")
    cross_codes = {r.rule_code for rr in recon_runs if rr.scope == "cross"
                   for r in all_results if r.run_id == rr.id}
    current_codes = {r.rule_code for rr in recon_runs if rr.scope == "current"
                     for r in all_results if r.run_id == rr.id}
    bad_cross = [c for c in cross_codes if c.startswith("UFA-") and not c.startswith("UFA-K")
                 and c not in {"UFA-UNKNOWN"}]
    bad_current = [c for c in current_codes if c.startswith("UFA-K")]
    check(not bad_cross, "跨期结果 rule_code 均为 UFA-K*", f"bad={bad_cross[:5]}")
    check(not bad_current, "当期结果 rule_code 无 K 前缀", f"bad={bad_current[:5]}")
    dup = cross_codes & current_codes
    check(not dup, "当期/跨期 rule_code 无交集", f"dup={list(dup)[:5]}")

    print("\n[8] 验证：问题单不再包含 UFA-271")
    issues = db.query(AuditIssue).filter(
        AuditIssue.report_id == report.id,
        AuditIssue.issue_source == "data_validator",
    ).all()
    i271 = [i for i in issues if (i.highlight_pos or {}).get("recon", {}).get("ruleCode") == "UFA-271"]
    check(not i271, "audit_issue 无 UFA-271 问题单",
          f"仍有 {len(i271)} 条: {[str(i.id)[:8] for i in i271]}")
    status_counter = Counter(r.status for r in all_results)
    print(f"    勾稽结果状态分布: {dict(status_counter)}")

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
