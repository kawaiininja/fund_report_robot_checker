"""提取统计 — docs §9"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .meta import should_skip_quarterly_for_expense_holder
from .models import DocumentExtractionResult


def compute_stats(
    documents: list[DocumentExtractionResult],
    conflicts: list[dict],
) -> dict[str, Any]:
    total = len(documents)
    basic_ok = sum(1 for d in documents if d.basic_info and d.basic_info.fund_code)
    fin_count = sum(len(d.financial_indicators) for d in documents)
    nav_count = sum(len(d.nav_performance) for d in documents)
    port_count = sum(len(d.portfolio) for d in documents)
    share_docs = [d for d in documents if d.share_changes]
    share_full = 0
    for d in share_docs:
        if not d.share_changes:
            continue
        sc = d.share_changes[0]
        fields = [sc.begin_share, sc.end_share, sc.subscription_share, sc.redemption_share]
        if all(fields):
            share_full += 1

    expense_count = sum(len(d.fund_expenses) for d in documents)
    holder_count = sum(len(d.holder_info) for d in documents)
    quarterly_skipped = sum(
        1
        for d in documents
        if d.basic_info and should_skip_quarterly_for_expense_holder(d.basic_info.report_type)
    )

    conflict_count = len(conflicts)

    return {
        "total_documents": total,
        "basic_info_success": basic_ok,
        "basic_info_rate": round(basic_ok / total, 4) if total else 0,
        "financial_rows": fin_count,
        "nav_performance_rows": nav_count,
        "portfolio_rows": port_count,
        "share_change_documents": len(share_docs),
        "share_change_full_fields": share_full,
        "share_change_full_rate": round(share_full / len(share_docs), 4) if share_docs else 0,
        "fund_expense_rows": expense_count,
        "holder_info_rows": holder_count,
        "quarterly_expense_holder_skipped": quarterly_skipped,
        "conflict_count": conflict_count,
        "categories": {
            "basic_info": basic_ok,
            "financial_indicators": fin_count,
            "nav_performance": nav_count,
            "portfolio": port_count,
            "share_changes": len(share_docs),
            "fund_expenses": expense_count,
            "holder_info": holder_count,
        },
    }


def write_stats_report(stats: dict[str, Any], output_dir: Path) -> tuple[Path, Path]:
    output_dir.mkdir(parents=True, exist_ok=True)
    json_path = output_dir / "extraction_stats.json"
    md_path = output_dir / "extraction_stats.md"
    json_path.write_text(json.dumps(stats, ensure_ascii=False, indent=2), encoding="utf-8")

    lines = [
        "# 提取统计报告",
        "",
        f"- 文档总数: {stats['total_documents']}",
        f"- 基本情况成功: {stats['basic_info_success']} ({stats['basic_info_rate']:.1%})",
        f"- 财务指标行数: {stats['financial_rows']}",
        f"- 净值表现行数: {stats['nav_performance_rows']}",
        f"- 投资组合行数: {stats['portfolio_rows']}",
        f"- 份额变动文档数: {stats['share_change_documents']}",
        f"- 份额四字段完整: {stats['share_change_full_fields']} ({stats['share_change_full_rate']:.1%})",
        f"- 基金费用行数: {stats['fund_expense_rows']}",
        f"- 持有人行数: {stats['holder_info_rows']}",
        f"- 季度报告跳过(费用/持有人): {stats['quarterly_expense_holder_skipped']}",
        f"- 冲突数: {stats['conflict_count']}",
    ]
    md_path.write_text("\n".join(lines), encoding="utf-8")
    return json_path, md_path
