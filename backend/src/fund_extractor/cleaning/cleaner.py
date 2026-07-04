"""Decimal 数据清洗

千分位逗号、括号负数、空值、百分比自动折算。
"""

import re
from decimal import Decimal, InvalidOperation

_PERCENT_KEYWORDS = {"比例", "百分比", "率", "权重", "净值增长率", "利润率"}
_THOUSAND_SEP = re.compile(r"(\d),(\d{3})")
_BRACKET_NEG = re.compile(r"\(([\d,.]+)\)")
_PERCENT_VAL = re.compile(r"([\d,.]+)\s*%")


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
            if any(kw in column_name for kw in _PERCENT_KEYWORDS):
                value = value / Decimal("100")

        return value
