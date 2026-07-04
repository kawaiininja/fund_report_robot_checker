"""报告级解析编排"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class RawTable:
    source_file: str = ""
    table_index: int = 0
    table_name: str | None = None
    header_row: int = 0
    rows: int = 0
    cols: int = 0
    headers: list[list[str]] = field(default_factory=list)
    data: list[list[str | None]] = field(default_factory=list)
    text_blob: str = ""

    @property
    def all_cells(self) -> list[list[str | None]]:
        return self.headers + self.data


class ReportParser:
    """报告解析编排器：加载 → 检测 → 合并续表 → 命名"""

    def __init__(self, adapter, table_detector=None, table_namer=None, fund_registry=None):
        self.adapter = adapter
        self.table_detector = table_detector
        self.table_namer = table_namer
        self.fund_registry = fund_registry

    def parse(self, source: Path) -> list[RawTable]:
        tables = list(self.adapter.load_tables(source))
        if not tables:
            return []

        # 续表合并
        if self.table_detector:
            tables = self._merge_continuations(tables)

        return tables

    def _merge_continuations(self, tables: list[RawTable]) -> list[RawTable]:
        merged = []
        for t in tables:
            if merged and self.table_detector.is_continuation(merged[-1], t):
                self.table_detector.merge_continuation(merged[-1], t)
            else:
                merged.append(t)
        return merged
