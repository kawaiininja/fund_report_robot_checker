"""表格命名引擎 — 命名 + 份额展开 + -2 后缀处理"""

from dataclasses import dataclass
import re

from ..config.naming_rules import NamingRules
from ..config.models import NamingRule
from ..ufa.mapper import extract_share, strip_share


@dataclass
class NamedTable:
    table_index: int
    rule: NamingRule
    standard_name: str           # 单个标准表名（如 "7.1 资产负债表"）
    share: str | None = None     # 如 "（份额一）"
    sub_table: str | None = None  # 如 "-2"


SUB_TABLE_PATTERN = re.compile(r"-([23])\s*$")


class TableNamer:
    """将命中的规则展开为 NamedTable 列表

    处理：
    - 份额展开（表格名称1~6 → 每个份额一条 NamedTable）
    - -2/-3 后缀（保留 sub_table 标识）
    - 多份额过滤（复用 2.1 实际份额列表，丢弃不存在的份额）
    """

    def __init__(self, naming_rules: NamingRules, actual_shares: list[str] | None = None):
        self.rules = naming_rules
        self.actual_shares = actual_shares or []

    def expand(self, table_index: int, rule: NamingRule) -> list[NamedTable]:
        results = []
        for name in rule.table_names:
            share = self._extract_share(name)
            sub = self._extract_sub_table(name)
            standard_name = self._standardize_name(name)

            # 多份额过滤
            if share and self.actual_shares:
                if share not in self.actual_shares:
                    continue

            results.append(
                NamedTable(
                    table_index=table_index,
                    rule=rule,
                    standard_name=standard_name,
                    share=share,
                    sub_table=sub,
                )
            )
        return results

    def _extract_share(self, name: str) -> str | None:
        return extract_share(name)

    def _extract_sub_table(self, name: str) -> str | None:
        """提取 -2/-3 分表后缀"""
        # 匹配表名末尾的 -2 或 -3
        m = SUB_TABLE_PATTERN.search(name)
        return f"-{m.group(1)}" if m else None

    def _standardize_name(self, name: str) -> str:
        """Return the canonical table name used for rule lookup and UFA keys."""
        without_sub_table = SUB_TABLE_PATTERN.sub("", name).strip()
        return strip_share(without_sub_table)
