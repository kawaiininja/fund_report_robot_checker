"""JSON/CSV 导出器"""

import json
import csv
import re
import sqlite3
from pathlib import Path


# 项目名清洗：去除前导章节号编号与末尾列号后缀，使输出更接近勾稽规则表风格
_ITEM_NUMBER_PREFIX = re.compile(r"^\d+(?:\.\d+)*\.?\s*")
_COL_SUFFIX = re.compile(r"_列\d+$")


def _recon_prefix(report_type: str | None, period: str | None) -> str:
    """生成与勾稽规则表一致的报告类型前缀。"""
    rt = (report_type or "").strip()
    p = (period or "").strip().upper()
    if rt == "年报":
        return ""
    if rt == "中报":
        return "中报_"
    if rt == "季报":
        if "Q1" in p:
            return "一季报_"
        if "Q2" in p:
            return "二季报_"
        if "Q3" in p:
            return "三季报_"
        if "Q4" in p:
            return "四季报_"
    return ""


def _clean_project_name(ufa_address: str) -> str:
    """清洗 ufa_address，去除项目名中的前导编号和末尾列号后缀。"""
    name = _COL_SUFFIX.sub("", ufa_address)
    parts = name.split("_")
    cleaned_parts = [_ITEM_NUMBER_PREFIX.sub("", p) for p in parts]
    return "_".join(cleaned_parts)


def _format_recon_name(
    table_name: str,
    project: str,
    period_label: str,
    share_label: str | None,
    sub_table: str | None,
    report_type: str | None = None,
    period: str | None = None,
) -> str:
    """Format a field name in 勾稽规则表 style.

    Convention observed in 勾稽规则表：
    - 3.1 主要会计数据和财务指标: table_item_period(share)
    - Most other tables with per-share data: table(share)_item_period
    - Tables without share data: table_item_period
    - 季报/中报规则通常带有一季报_/二季报_/.../中报_前缀
    """
    share = share_label or ""
    item_period = (period_label or "").strip()

    if table_name == "3.1 主要会计数据和财务指标":
        # e.g. 3.1 主要会计数据和财务指标_本期利润_本期（份额二）
        if share and not item_period.endswith(share):
            item_period = f"{item_period}{share}"
            share = ""
        parts = [table_name, project, item_period]
    elif share:
        # e.g. 6.4.7.8 未分配利润（份额二）_本期利润_未分配利润合计
        parts = [f"{table_name}{share}", project, item_period]
    else:
        parts = [table_name, project, item_period]

    name = "_".join(p for p in parts if p)
    if sub_table:
        name += f"_sub{sub_table}"
    prefix = _recon_prefix(report_type, period)
    if prefix and name:
        name = prefix + name
    return name


def export_json(db_path: Path, run_id: str, output_path: Path) -> None:
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    rows = conn.execute(
        "SELECT ufa_address, table_name, project, period_label, share_label, raw_value, numeric_value FROM field_value WHERE run_id=?",
        (run_id,),
    ).fetchall()
    conn.close()

    data = [dict(r) for r in rows]
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with open(output_path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def export_csv(db_path: Path, run_id: str, output_path: Path) -> None:
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    rows = conn.execute(
        "SELECT ufa_address, table_name, project, period_label, share_label, raw_value, numeric_value FROM field_value WHERE run_id=?",
        (run_id,),
    ).fetchall()
    conn.close()

    output_path.parent.mkdir(parents=True, exist_ok=True)
    with open(output_path, "w", encoding="utf-8", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["ufa_address", "table_name", "project", "period", "share", "raw_value", "numeric_value"])
        for r in rows:
            writer.writerow([r["ufa_address"], r["table_name"], r["project"], r["period_label"], r["share_label"], r["raw_value"], r["numeric_value"]])


def export_project_value_csv(db_path: Path, run_id: str, output_path: Path, clean_names: bool = False, recon_style: bool = False) -> None:
    """导出为“项目名+数值”两列格式，项目名与勾稽规则表风格一致。

    仅保留成功清洗为数值的记录。

    Args:
        clean_names: 为 True 时清洗项目名，去除前导编号与末尾列号后缀。
        recon_style: 为 True 时在项目名前追加报告类型前缀（一季报_/二季报_/三季报_/四季报_/中报_）。
    """
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    meta = conn.execute(
        "SELECT report_type, period FROM extraction_run WHERE run_id=?", (run_id,)
    ).fetchone()
    report_type = meta["report_type"] if meta else None
    period = meta["period"] if meta else None
    rows = conn.execute(
        """SELECT table_name, project, period_label, share_label, sub_table, ufa_address, numeric_value
           FROM field_value WHERE run_id=? AND numeric_value IS NOT NULL""",
        (run_id,),
    ).fetchall()
    conn.close()

    output_path.parent.mkdir(parents=True, exist_ok=True)
    with open(output_path, "w", encoding="utf-8", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["项目名", "数值"])
        for r in rows:
            if clean_names:
                name = _clean_project_name(r["ufa_address"])
            else:
                name = _format_recon_name(
                    r["table_name"],
                    r["project"],
                    r["period_label"],
                    r["share_label"],
                    r["sub_table"],
                    report_type=report_type if recon_style else None,
                    period=period if recon_style else None,
                )
            writer.writerow([name, r["numeric_value"]])


def export_all_simple_csv(db_path: Path, output_path: Path, clean_names: bool = False, recon_style: bool = False) -> None:
    """导出数据库中所有提取 run 的数值结果为合并的“项目名+数值”CSV。

    输出列：基金代码、项目名（勾稽规则表风格）、数值。
    仅保留成功清洗为数值的记录。

    Args:
        clean_names: 为 True 时清洗项目名，去除前导编号与末尾列号后缀。
        recon_style: 为 True 时在项目名前追加报告类型前缀（一季报_/二季报_/三季报_/四季报_/中报_）。
    """
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    rows = conn.execute(
        """
        SELECT r.fund_code, r.report_type, r.period, v.table_name, v.project, v.period_label,
               v.share_label, v.sub_table, v.ufa_address, v.numeric_value
        FROM field_value v
        JOIN extraction_run r ON v.run_id = r.run_id
        WHERE v.numeric_value IS NOT NULL
        ORDER BY r.fund_code, v.ufa_address
        """
    ).fetchall()
    conn.close()

    output_path.parent.mkdir(parents=True, exist_ok=True)
    with open(output_path, "w", encoding="utf-8", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["基金代码", "项目名", "数值"])
        for r in rows:
            if clean_names:
                name = _clean_project_name(r["ufa_address"])
            else:
                name = _format_recon_name(
                    r["table_name"],
                    r["project"],
                    r["period_label"],
                    r["share_label"],
                    r["sub_table"],
                    report_type=r["report_type"] if recon_style else None,
                    period=r["period"] if recon_style else None,
                )
            writer.writerow([r["fund_code"], name, r["numeric_value"]])


def inspect_run(db_path: Path, run_id: str) -> dict:
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    run = conn.execute("SELECT * FROM extraction_run WHERE run_id=?", (run_id,)).fetchone()
    events = conn.execute("SELECT * FROM extraction_event WHERE run_id=? ORDER BY id", (run_id,)).fetchall()
    conn.close()

    if not run:
        return {"error": f"run_id {run_id} not found"}
    return {
        "run": dict(run),
        "events": [dict(e) for e in events],
    }


def export_reconciliation_json(db_path: Path, recon_run_id: str, output_path: Path) -> None:
    data = inspect_reconciliation(db_path, recon_run_id)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with open(output_path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2, default=str)


def export_reconciliation_csv(db_path: Path, recon_run_id: str, output_path: Path) -> None:
    data = inspect_reconciliation(db_path, recon_run_id)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with open(output_path, "w", encoding="utf-8", newline="") as f:
        writer = csv.writer(f)
        writer.writerow([
            "rule_sheet",
            "rule_no",
            "formula",
            "status",
            "left_value",
            "right_value",
            "diff_value",
            "missing_fields",
            "message",
        ])
        for row in data.get("results", []):
            writer.writerow([
                row["rule_sheet"],
                row["rule_no"],
                row["formula"],
                row["status"],
                row["left_value"],
                row["right_value"],
                row["diff_value"],
                row["missing_fields"],
                row["message"],
            ])


def inspect_reconciliation(db_path: Path, recon_run_id: str) -> dict:
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    run = conn.execute(
        "SELECT * FROM reconciliation_run WHERE recon_run_id=?",
        (recon_run_id,),
    ).fetchone()
    results = conn.execute(
        "SELECT * FROM reconciliation_result WHERE recon_run_id=? ORDER BY id",
        (recon_run_id,),
    ).fetchall()
    extract = None
    if run:
        extract = conn.execute(
            "SELECT * FROM extraction_run WHERE run_id=?",
            (run["extract_run_id"],),
        ).fetchone()
    conn.close()

    if not run:
        return {"error": f"recon_run_id {recon_run_id} not found"}
    return {
        "run": dict(run),
        "extract": dict(extract) if extract else {},
        "results": [dict(r) for r in results],
    }


def export_reconciliation_markdown(
    db_path: Path,
    recon_run_id: str,
    output_path: Path,
    fund_name: str = "",
) -> None:
    """Generate a human-readable Markdown reconciliation report from SQLite."""
    data = inspect_reconciliation(db_path, recon_run_id)
    if "error" in data:
        raise KeyError(data["error"])

    run = data["run"]
    extract = data.get("extract", {})
    results = data.get("results", [])

    fund_code = extract.get("fund_code", "")
    report_type = extract.get("report_type", "")
    period = extract.get("period", "")
    display_name = fund_name or fund_code

    passed = [r for r in results if r["status"] == "pass"]
    failed = [
        r for r in results
        if r["status"] in {"failed", "evaluation_failed", "sub_table_ambiguous"}
    ]
    missing = [r for r in results if r["status"] == "field_missing"]
    errors = [r for r in results if r["status"] == "formula_parse_failed"]
    skipped = [r for r in results if r["status"] == "skipped"]

    md: list[str] = []
    md.append(f"# 基金勾稽校验报告 — {display_name} ({fund_code})")
    md.append("")
    md.append("## 一、校验概要")
    md.append("")
    md.append("| 指标 | 数值 | 备注 |")
    md.append("| --- | --- | --- |")
    md.append(f"| **基金代码** | {fund_code} | |")
    if fund_name:
        md.append(f"| **基金名称** | {fund_name} | |")
    md.append(f"| **报告类型** | {report_type} | |")
    md.append(f"| **报告期** | {period} | |")
    md.append(f"| **勾稽范围** | {run.get('scope', '')} | |")
    md.append(f"| **勾稽状态** | {run.get('status', '')} | |")
    md.append(f"| **总规则数** | {run.get('rules_total', len(results))} | |")
    md.append(f"| **通过** | {run.get('rules_passed', len(passed))} | |")
    md.append(f"| **未通过** | {run.get('rules_failed', len(failed))} | |")
    md.append(f"| **字段缺失** | {len(missing)} | |")
    md.append(f"| **解析失败** | {len(errors)} | |")
    md.append(f"| **忽略/跳过** | {run.get('rules_skipped', len(skipped) + len(missing) + len(errors))} | |")
    md.append("")

    if failed:
        md.append(f"## 未通过校验 ({len(failed)} 条)")
        md.append("")
        md.append("| Sheet | 序号 | 公式 | 左值 | 右值 | 差值 | 详情 |")
        md.append("| --- | --- | --- | --- | --- | --- | --- |")
        for item in failed:
            md.append(
                f"| {item.get('rule_sheet') or ''} | {item.get('rule_no') or ''} | "
                f"`{item.get('formula', '')}` | {item.get('left_value') or ''} | "
                f"{item.get('right_value') or ''} | {item.get('diff_value') or ''} | "
                f"{item.get('message') or ''} |"
            )
        md.append("")

    if missing:
        md.append(f"## 字段缺失校验 ({len(missing)} 条)")
        md.append("")
        md.append("| Sheet | 序号 | 公式 | 缺失字段 | 详情 |")
        md.append("| --- | --- | --- | --- | --- |")
        for item in missing:
            md.append(
                f"| {item.get('rule_sheet') or ''} | {item.get('rule_no') or ''} | "
                f"`{item.get('formula', '')}` | {item.get('missing_fields') or ''} | "
                f"{item.get('message') or ''} |"
            )
        md.append("")

    if errors:
        md.append(f"## 公式解析失败 ({len(errors)} 条)")
        md.append("")
        md.append("| Sheet | 序号 | 公式 | 错误详情 |")
        md.append("| --- | --- | --- | --- |")
        for item in errors:
            md.append(
                f"| {item.get('rule_sheet') or ''} | {item.get('rule_no') or ''} | "
                f"`{item.get('formula', '')}` | {item.get('message') or ''} |"
            )
        md.append("")

    if passed:
        md.append(f"## 已通过校验 ({len(passed)} 条)")
        md.append("")
        md.append("| Sheet | 序号 | 公式 | 左值 | 右值 |")
        md.append("| --- | --- | --- | --- | --- |")
        for item in passed[:100]:
            md.append(
                f"| {item.get('rule_sheet') or ''} | {item.get('rule_no') or ''} | "
                f"`{item.get('formula', '')}` | {item.get('left_value') or ''} | "
                f"{item.get('right_value') or ''} |"
            )
        if len(passed) > 100:
            md.append("| ... | ... | ... | ... | 仅显示前 100 条通过记录 |")
        md.append("")

    if skipped:
        md.append(f"## 已忽略校验 ({len(skipped)} 条)")
        md.append("")
        md.append("| Sheet | 序号 | 公式 | 忽略原因 |")
        md.append("| --- | --- | --- | --- |")
        for item in skipped[:50]:
            md.append(
                f"| {item.get('rule_sheet') or ''} | {item.get('rule_no') or ''} | "
                f"`{item.get('formula', '')}` | {item.get('message') or ''} |"
            )
        if len(skipped) > 50:
            md.append("| ... | ... | ... | 仅显示前 50 条忽略记录 |")
        md.append("")

    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text("\n".join(md), encoding="utf-8")
