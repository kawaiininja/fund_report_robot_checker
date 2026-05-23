"""从路径/文件名推断基金元数据。"""

from __future__ import annotations

import re
from pathlib import Path

from .normalize import extract_date_cn

FUND_TYPE_DIRS = {
    "QDII": "QDII",
    "主动权益类": "主动权益类",
    "债券型": "债券型",
    "债券型基金": "债券型",
    "被动指数型": "被动指数型",
    "货币型": "货币型",
}

REPORT_TYPE_PATTERNS = [
    (re.compile(r"_annual_|年度报告|年报", re.I), "年度报告"),
    (re.compile(r"_semi_|半年度报告|半年报", re.I), "半年度报告"),
    (re.compile(r"_q1|第1季度|一季度", re.I), "第1季度报告"),
    (re.compile(r"_q2|第2季度|二季度", re.I), "第2季度报告"),
    (re.compile(r"_q3|第3季度|三季度", re.I), "第3季度报告"),
    (re.compile(r"_q4|第4季度|四季度", re.I), "第4季度报告"),
]

QUARTERLY_TYPES = {"第1季度报告", "第2季度报告", "第3季度报告", "第4季度报告"}

CODE_FROM_NAME = re.compile(r"^(\d{6})")


def infer_fund_type_from_path(path: Path) -> str:
    parts = path.parts
    for part in parts:
        for key, ft in FUND_TYPE_DIRS.items():
            if key in part:
                return ft
    return ""


def infer_report_type(name: str) -> str:
    for pat, label in REPORT_TYPE_PATTERNS:
        if pat.search(name):
            return label
    return ""


def infer_fund_code(file_name: str, table_text: str = "") -> str:
    m = CODE_FROM_NAME.match(file_name)
    if m:
        return m.group(1)
    m2 = re.search(r"\b(\d{6})\b", table_text)
    return m2.group(1) if m2 else ""


def infer_share_class(fund_name: str) -> str:
    name = fund_name or ""
    for sc in ("A", "C", "E", "Y"):
        if f"混合{sc}" in name or f"货币{sc}" in name or f" {sc} " in name:
            return sc
    if "合并" in name:
        return "合并"
    return "总"


def infer_fund_type_from_name(fund_name: str) -> str:
    name = fund_name or ""
    if "QDII" in name.upper() or "全球" in name:
        return "QDII"
    if "债券" in name:
        return "债券型"
    if "指数" in name or "ETF" in name.upper():
        return "被动指数型"
    if "货币" in name:
        return "货币型"
    if any(k in name for k in ("混合", "股票", "权益")):
        return "主动权益类"
    return ""


def should_skip_quarterly_for_expense_holder(report_type: str) -> bool:
    return report_type in QUARTERLY_TYPES


def build_meta(file_path: Path, paragraphs: list[dict], tables: list[dict]) -> dict[str, str]:
    file_name = file_path.name
    fund_code = infer_fund_code(file_name)
    report_type = infer_report_type(file_name)
    fund_type = infer_fund_type_from_path(file_path)

    fund_name = ""
    report_date = ""
    if tables:
        t0 = tables[0]
        rows = t0.get("rows") or []
        headers = t0.get("headers") or []
        all_cells = " ".join(headers + [c for row in rows for c in row])
        if not fund_code:
            fund_code = infer_fund_code(file_name, all_cells)
        for row in rows[:5]:
            line = " ".join(row)
            if "基金名称" in line or "基金简称" in line:
                for i, cell in enumerate(row):
                    if "名称" in cell and i + 1 < len(row):
                        fund_name = row[i + 1].strip()
                        break
            if not report_date:
                report_date = extract_date_cn(line)

    if not fund_name:
        for p in paragraphs[:30]:
            t = p.get("text", "")
            if "基金" in t and len(t) < 80:
                fund_name = t
                break

    if not report_date:
        for p in paragraphs[:20]:
            d = extract_date_cn(p.get("text", ""))
            if d:
                report_date = d
                break

    if not fund_type and fund_name:
        fund_type = infer_fund_type_from_name(fund_name)

    return {
        "file_path": str(file_path),
        "file_name": file_name,
        "fund_code": fund_code,
        "fund_name": fund_name,
        "report_date": report_date,
        "fund_type": fund_type,
        "share_class": infer_share_class(fund_name),
        "report_type": report_type,
    }
