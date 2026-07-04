"""报告解析器接口"""

from pathlib import Path
from typing import Iterator, Protocol


class RawTable(Protocol):
    source_file: str
    table_index: int
    table_name: str | None
    header_row: int
    rows: int
    cols: int
    headers: list[list[str]]
    data: list[list[str | None]]
    text_blob: str


class BaseReportParser(Protocol):
    def load_tables(self, source: Path) -> Iterator[RawTable]:
        """加载报告中的所有表格"""
        ...
