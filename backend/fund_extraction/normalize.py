"""数值与文本清洗（对齐 docs/数据提取规则.md §2.2, §7）。"""

from __future__ import annotations

import re

AMOUNT_RE = re.compile(r"[-+]?\d{1,3}(?:,\d{3})*\.\d{2}|-?\d+\.\d{2}")
PERCENT_RE = re.compile(r"[-+]?\d+\.\d{2}%")
HOLDER_COUNT_RE = re.compile(r"^\d{1,3}(?:,\d{3})*$")
DATE_CN_RE = re.compile(r"(\d{4})\s*年\s*(\d{1,2})\s*月\s*(\d{1,2})\s*日")


def clean_cell(text: str) -> str:
    if not text:
        return ""
    return re.sub(r"\s+", " ", str(text).replace("\t", " ").replace("\n", " ")).strip()


def normalize_amount(value: str) -> str:
    """去千分位、统一为可比较字符串。"""
    v = clean_cell(value)
    if not v:
        return ""
    v = v.replace(",", "").replace("份", "").replace("元", "").strip()
    m = AMOUNT_RE.search(v)
    return m.group(0).replace(",", "") if m else v


def normalize_percent(value: str) -> str:
    v = clean_cell(value)
    if not v:
        return ""
    m = PERCENT_RE.search(v)
    return m.group(0) if m else v


def values_equal(a: str, b: str, *, numeric: bool = False) -> bool:
    if not a and not b:
        return True
    if not a or not b:
        return False
    if numeric:
        return normalize_amount(a) == normalize_amount(b)
    return clean_cell(a) == clean_cell(b)


def extract_amount(text: str) -> str:
    m = AMOUNT_RE.search(clean_cell(text))
    return m.group(0) if m else ""


def extract_percent(text: str) -> str:
    m = PERCENT_RE.search(clean_cell(text))
    return m.group(0) if m else ""


def extract_date_cn(text: str) -> str:
    m = DATE_CN_RE.search(text or "")
    if not m:
        return ""
    y, mo, d = m.groups()
    return f"{y}-{int(mo):02d}-{int(d):02d}"


def is_pure_holder_count(text: str) -> bool:
    t = clean_cell(text).replace(",", "")
    return bool(t and HOLDER_COUNT_RE.match(clean_cell(text).replace(" ", "")))


def is_header_cell(first_text: str) -> bool:
    """表头行：以汉字/项目/空开头且无独立数字户数。"""
    t = clean_cell(first_text)
    if not t:
        return True
    if "合计" in t:
        return False
    if is_pure_holder_count(t):
        return False
    if re.match(r"^[\u4e00-\u9fff（）()、，。：:；\s]+$", t):
        return True
    if t in ("项目", "份额级别", "持有人户数（户）"):
        return True
    return False
