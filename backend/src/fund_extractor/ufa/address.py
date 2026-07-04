"""UFA 四段式地址模型

AGENTS.md §四: [报告前缀:] <表名> [_份额] _ <项目> _ <期间>
"""

from dataclasses import dataclass, field
from decimal import Decimal


@dataclass
class ExtractedField:
    table_name: str
    share: str | None = None
    sub_table: str | None = None
    item: str = ""
    period: str = ""
    column_name: str | None = None
    raw_value: str = ""
    numeric_value: Decimal | None = None
    ufa: str = ""
    source_table_index: int = 0
    source_row: int = 0
    source_col: int = 0


class UFA:
    """四段式地址"""

    def __init__(
        self,
        table_name: str,
        item: str,
        period: str,
        share: str | None = None,
        report_prefix: str | None = None,
    ):
        self.report_prefix = report_prefix
        self.table_name = table_name
        self.share = share
        self.item = item
        self.period = period

    def to_key(self) -> str:
        """生成扁平 UFA 键"""
        parts = []
        if self.report_prefix:
            parts.append(self.report_prefix)
        parts.append(self.table_name)
        if self.share:
            parts.append(self.share)
        parts.append(self.item)
        parts.append(self.period)
        return "_".join(parts)

    def __repr__(self) -> str:
        return self.to_key()
