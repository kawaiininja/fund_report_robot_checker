#!/usr/bin/env python3
"""诊断脚本：分析 UFA 对账结果中零值的真实归属。

用途：
  1. 扫描数据库中所有 UFAReconciliationResult，统计零值分布
  2. 根据 extra JSONB 中的 missing_fields / placeholder_fields 判断零值来源
  3. 对历史数据（无 extra 跟踪信息）标记为 unknown
  4. 输出汇总报告，指导人工复核

用法：
  cd backend && python scripts/diagnose_zero_value_origin.py
  cd backend && python scripts/diagnose_zero_value_origin.py --report-id <uuid>
  cd backend && python scripts/diagnose_zero_value_origin.py --scope current
"""
from __future__ import annotations

import argparse
import sys
from collections import Counter
from decimal import Decimal, InvalidOperation

# 确保可以导入 app 和 fund_extractor
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from app.core.database import SessionLocal
from app.models.models import UFAReconciliationResult, UFAReconciliationRun


def is_zero(value: str | None) -> bool:
    if value is None:
        return False
    try:
        return Decimal(value) == 0
    except (InvalidOperation, ValueError):
        return False


def classify_origin(
    left: str | None,
    right: str | None,
    missing_fields: list[str],
    placeholder_fields: list[str],
) -> str:
    has_missing = bool(missing_fields)
    has_placeholder = bool(placeholder_fields)

    if not has_missing and not has_placeholder:
        return "real"

    if has_missing:
        return "extraction_failed"

    return "has_placeholder"


def extract_extra_fields(extra: dict | None) -> tuple[list[str], list[str]]:
    if not extra or not isinstance(extra, dict):
        return [], []
    missing = extra.get("missing_fields", [])
    placeholder = extra.get("placeholder_fields", [])
    if not isinstance(missing, list):
        missing = []
    if not isinstance(placeholder, list):
        placeholder = []
    return [str(v) for v in missing], [str(v) for v in placeholder]


def run_diagnostic(db, report_id: str | None = None, scope: str | None = None):
    query = db.query(UFAReconciliationResult).join(
        UFAReconciliationRun,
        UFAReconciliationResult.run_id == UFAReconciliationRun.id,
    )

    if report_id:
        query = query.filter(UFAReconciliationRun.report_id == report_id)
    if scope:
        query = query.filter(UFAReconciliationRun.scope == scope)

    results = query.order_by(UFAReconciliationResult.rule_code).all()

    if not results:
        print("未找到 UFA 对账结果。")
        return

    total = len(results)
    zero_left = 0
    zero_right = 0
    zero_both = 0
    origin_counter: Counter[str] = Counter()
    zero_origin_counter: Counter[str] = Counter()
    legacy_count = 0
    suspicious_rows: list[dict] = []

    for r in results:
        missing_fields, placeholder_fields = extract_extra_fields(r.extra)
        origin = classify_origin(r.left_value, r.right_value, missing_fields, placeholder_fields)
        origin_counter[origin] += 1

        has_extra = r.extra is not None and isinstance(r.extra, dict)
        if not has_extra:
            legacy_count += 1

        left_zero = is_zero(r.left_value)
        right_zero = is_zero(r.right_value)

        if left_zero:
            zero_left += 1
        if right_zero:
            zero_right += 1
        if left_zero and right_zero:
            zero_both += 1
            zero_origin_counter[origin] += 1
            if origin != "real":
                suspicious_rows.append({
                    "rule_code": r.rule_code,
                    "rule_name": r.rule_name,
                    "formula": r.formula[:80] + "..." if len(r.formula) > 80 else r.formula,
                    "status": r.status,
                    "left_value": r.left_value,
                    "right_value": r.right_value,
                    "origin": origin,
                    "missing_fields": missing_fields,
                    "placeholder_fields": placeholder_fields,
                    "message": (r.message or "")[:100],
                })

    print("=" * 72)
    print("UFA 对账零值来源诊断报告")
    print("=" * 72)
    print(f"总记录数: {total}")
    print(f"左值为零: {zero_left} ({zero_left * 100 // total if total else 0}%)")
    print(f"右值为零: {zero_right} ({zero_right * 100 // total if total else 0}%)")
    print(f"两侧均为零: {zero_both} ({zero_both * 100 // total if total else 0}%)")
    print(f"历史数据(无 extra 跟踪): {legacy_count}")
    print()

    print("--- 全部记录的值来源分布 ---")
    for origin, count in origin_counter.most_common():
        print(f"  {origin}: {count}")
    print()

    if zero_both > 0:
        print("--- 双零记录的值来源分布 ---")
        for origin, count in zero_origin_counter.most_common():
            print(f"  {origin}: {count}")
        print()

    if suspicious_rows:
        print(f"--- 可疑零值记录(非 real 来源的双零): {len(suspicious_rows)} 条 ---")
        for i, row in enumerate(suspicious_rows[:20], 1):
            print(f"\n  [{i}] {row['rule_code']} | {row['rule_name']}")
            print(f"      公式: {row['formula']}")
            print(f"      状态: {row['status']} | 来源: {row['origin']}")
            print(f"      左值: {row['left_value']} | 右值: {row['right_value']}")
            if row['missing_fields']:
                print(f"      缺失字段: {', '.join(row['missing_fields'][:5])}")
            if row['placeholder_fields']:
                print(f"      占位字段: {', '.join(row['placeholder_fields'][:5])}")
            if row['message']:
                print(f"      消息: {row['message']}")
        if len(suspicious_rows) > 20:
            print(f"\n  ... 还有 {len(suspicious_rows) - 20} 条未显示")
    else:
        print("无双零可疑记录。")

    print()
    print("=" * 72)
    print("结论:")
    if legacy_count > 0:
        print(f"  ⚠ {legacy_count} 条历史记录无 extra 跟踪信息，需重新运行对账才能区分零值来源。")
    if zero_origin_counter.get("extraction_failed", 0) > 0:
        print(f"  ⚠ {zero_origin_counter['extraction_failed']} 条双零记录源于提取缺失，非真实业务零值。")
    if zero_origin_counter.get("has_placeholder", 0) > 0:
        print(f"  ⚠ {zero_origin_counter['has_placeholder']} 条双零记录含占位字段，零值可能非真实。")
    if zero_origin_counter.get("real", 0) > 0:
        print(f"  ✓ {zero_origin_counter['real']} 条双零记录为真实业务零值。")
    print("=" * 72)


def main():
    parser = argparse.ArgumentParser(description="诊断 UFA 对账零值来源")
    parser.add_argument("--report-id", default=None, help="指定报告 ID")
    parser.add_argument("--scope", default=None, choices=["current", "cross", "audit"], help="指定对账范围")
    args = parser.parse_args()

    db = SessionLocal()
    try:
        run_diagnostic(db, report_id=args.report_id, scope=args.scope)
    finally:
        db.close()


if __name__ == "__main__":
    main()
