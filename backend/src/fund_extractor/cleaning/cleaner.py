"""Decimal 数据清洗

千分位逗号、括号负数、空值、百分比自动折算。
"""

from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation

# Column-name keywords used by DataCleaner (legacy; includes bare 「率」).
_PERCENT_KEYWORDS = ("比例", "百分比", "率", "权重", "净值增长率", "利润率")
# Stricter set for load-time healing — never match amount tables like 「利率风险敞口」.
_HEAL_PERCENT_KEYWORDS = (
    "占基金总资产的比例",
    "占基金资产净值的比例",
    "占基金资产净值比例",
    "比例（%）",
    "比例(%)",
    "百分比",
    "净值增长率",
    "收益率",
    "利润率",
    "增长率",
    "占比",
    "权重",
)
_AMOUNT_TABLE_BLOCKLIST = ("利率风险", "外汇风险", "流动性风险")
_THOUSAND_SEP = re.compile(r"(\d),(\d{3})")
_BRACKET_NEG = re.compile(r"\(([\d,.]+)\)")
_PERCENT_VAL = re.compile(r"([\d,.]+)\s*%")
_HUNDRED = Decimal("100")
# Relative tolerance when comparing raw percent text to stored numeric.
_SCALE_EPS = Decimal("0.0001")


def is_percent_field_text(*parts: str | None) -> bool:
    """True when hints clearly indicate a percent/rate (safe for healing)."""
    blob = " ".join(p for p in parts if p)
    if not blob:
        return False
    if any(bad in blob for bad in _AMOUNT_TABLE_BLOCKLIST):
        return False
    # Prefer explicit proportion/growth phrases; also accept bare 「比例」.
    if "比例" in blob or "百分比" in blob:
        return True
    return any(kw in blob for kw in _HEAL_PERCENT_KEYWORDS)


def parse_raw_number(raw: str | None) -> Decimal | None:
    """Parse display text to Decimal without percent scaling."""
    if not raw or not isinstance(raw, str):
        return None
    text = raw.strip()
    if not text or text in ("—", "-", "--", "---", "…"):
        return None
    if text.endswith("%"):
        text = _PERCENT_VAL.sub(r"\1", text)
        text = text.rstrip("%")
    text = _BRACKET_NEG.sub(r"-\1", text)
    text = text.replace(",", "")
    text = text.rstrip("份元个次")
    try:
        return Decimal(text)
    except InvalidOperation:
        return None


def heal_percent_numeric(
    raw_value: str | None,
    numeric_value: Decimal | None,
    *field_hints: str | None,
) -> Decimal | None:
    """Normalize legacy percent numerics to 0–1 scale.

    Newer extracts store 比例/增长率 as decimals (100.00 → 1.0). Older runs often
    kept the display percent (100.00). Cross-period compare then false-fails ~×100.
    Heal when the field looks percent-like and stored numeric still matches raw.
    """
    if numeric_value is None:
        return None
    if not is_percent_field_text(*field_hints):
        return numeric_value

    raw_num = parse_raw_number(raw_value)
    if raw_num is None:
        return numeric_value

    # Already converted: numeric ≈ raw/100 (e.g. raw 80.63 → 0.8063)
    converted = raw_num / _HUNDRED
    if _approx_equal(numeric_value, converted):
        return numeric_value

    # Legacy unconverted: numeric ≈ raw percent (e.g. both 80.63)
    if _approx_equal(numeric_value, raw_num):
        return converted

    return numeric_value


def _approx_equal(a: Decimal, b: Decimal) -> bool:
    diff = abs(a - b)
    scale = max(abs(a), abs(b), Decimal("1"))
    return diff <= scale * _SCALE_EPS


class DataCleaner:
    def __init__(self, percent_convert: bool = True):
        self.percent_convert = percent_convert

    def clean(self, raw: str, column_name: str | None = None) -> Decimal | None:
        """清洗单个值"""
        if not raw or not isinstance(raw, str):
            return None

        text = raw.strip()
        if not text or text in ("—", "-", "--", "---", "…", "…"):
            return None

        # 百分比
        is_percent = text.endswith("%")
        if is_percent and self.percent_convert:
            text = _PERCENT_VAL.sub(r"\1", text)
        elif is_percent:
            text = text.rstrip("%")

        # 括号负数
        text = _BRACKET_NEG.sub(r"-\1", text)

        # 千分位逗号
        text = text.replace(",", "")

        # 去除单位后缀
        text = text.rstrip("份元个次")

        try:
            value = Decimal(text)
        except InvalidOperation:
            return None

        # 百分比折算
        if is_percent and self.percent_convert:
            value = value / Decimal("100")

        # 列名关键词检测（方案 3.4 补充策略）
        if column_name and not is_percent:
            if "账面价值" not in column_name and "风险" not in column_name:
                if any(kw in column_name for kw in _PERCENT_KEYWORDS):
                    value = value / Decimal("100")

        return value
