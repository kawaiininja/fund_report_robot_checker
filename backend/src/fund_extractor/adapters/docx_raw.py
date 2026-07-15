"""Word (.docx) 报告适配器 — 解析 Word 表格为 RawTable

包含合并单元格网格化预处理（Grid Normalization）。
"""

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterator

import docx
from docx.table import _Cell
from lxml import etree


@dataclass
class RawTable:
    source_file: str
    table_index: int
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


class DocxRawAdapter:
    """Word 报告解析器，含网格化预处理"""

    def __init__(self, detect_header: bool = True):
        self.detect_header = detect_header

    def load_tables(self, source: Path) -> Iterator[RawTable]:
        doc = docx.Document(str(source))
        for idx, table in enumerate(doc.tables):
            grid = self._normalize_grid(table)
            if grid is None:
                continue

            rows_count = len(grid)
            cols_count = len(grid[0]) if grid else 0
            if rows_count < 1 or cols_count < 2:
                continue  # 跳过非数据表

            # 表头识别：前 5 行取非空最多的行
            header_row = 0
            if self.detect_header:
                max_ne = 0
                for r in range(min(5, rows_count)):
                    ne = sum(1 for cell in grid[r] if cell.strip())
                    if ne > max_ne:
                        max_ne = ne
                        header_row = r

            # 切分 headers 和 data
            headers = [[cell for cell in row] for row in grid[: header_row + 1]]
            data = [[cell if cell.strip() else None for cell in row] for row in grid[header_row + 1 :]]

            text_parts = []
            for row in grid:
                text_parts.extend(cell for cell in row if cell.strip())
            text_blob = " ".join(text_parts)

            yield RawTable(
                source_file=str(source),
                table_index=idx,
                header_row=header_row,
                rows=rows_count,
                cols=cols_count,
                headers=headers,
                data=data,
                text_blob=text_blob,
            )

    def load_paragraphs(self, source: Path) -> list[str]:
        """提取文档中所有段落纯文本（按文档顺序）。"""
        doc = docx.Document(str(source))
        return [p.text for p in doc.paragraphs]

    _W_NS = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"

    def _normalize_grid(self, table) -> list[list[str]] | None:
        """合并单元格网格化：将 Word 表格展开为标准二维矩阵

        直接基于 Word XML 迭代，正确处理 gridSpan（水平合并）和
        vMerge（垂直合并），避免 python-docx 的 row.cells 对垂直合并
        单元格的归并导致列错位。
        """
        ns = self._W_NS
        tbl = table._tbl
        rows = tbl.findall(f"{ns}tr")
        rows_count = len(rows)
        if rows_count == 0:
            return None

        # 用 tblGrid 计算物理最大列数
        tbl_grid = tbl.find(f"{ns}tblGrid")
        if tbl_grid is not None:
            max_cols = len(tbl_grid.findall(f"{ns}gridCol"))
        else:
            max_cols = 0
            for row in rows:
                cols = 0
                for tc in row.findall(f"{ns}tc"):
                    cols += self._xml_grid_span(tc)
                max_cols = max(max_cols, cols)
        if max_cols == 0:
            return None

        grid: list[list[str]] = [[""] * max_cols for _ in range(rows_count)]

        for row_idx, row in enumerate(rows):
            col_idx = 0
            for tc in row.findall(f"{ns}tc"):
                if col_idx >= max_cols:
                    break
                text = _Cell(tc, table).text
                grid_span = self._xml_grid_span(tc)
                v_merge = self._xml_vmerge(tc)

                if v_merge == "continue" and row_idx > 0:
                    # Vertical merge continuation: copy from the cell directly above
                    for c in range(grid_span):
                        if col_idx + c < max_cols:
                            grid[row_idx][col_idx + c] = grid[row_idx - 1][col_idx + c]
                else:
                    for c in range(grid_span):
                        if col_idx + c < max_cols:
                            grid[row_idx][col_idx + c] = text

                col_idx += grid_span

        return grid

    def _xml_grid_span(self, tc) -> int:
        """解析 <w:tc> 的 gridSpan 属性"""
        ns = self._W_NS
        tcPr = tc.find(f"{ns}tcPr")
        if tcPr is None:
            return 1
        gs = tcPr.find(f"{ns}gridSpan")
        if gs is None:
            return 1
        val = gs.get(f"{ns}val")
        return int(val) if val else 1

    def _xml_vmerge(self, tc) -> str | None:
        """解析 <w:tc> 的 vMerge 属性

        返回 None（无 vMerge）、"restart"、"continue" 或 "0"。
        """
        ns = self._W_NS
        tcPr = tc.find(f"{ns}tcPr")
        if tcPr is None:
            return None
        vm = tcPr.find(f"{ns}vMerge")
        if vm is None:
            return None
        val = vm.get(f"{ns}val")
        if val is None:
            return "continue"
        return val

    def _xml_cell_at_col(self, row, col_idx: int) -> tuple[Any, int]:
        """在 XML <w:tr> 中找到覆盖指定列的 <w:tc>"""
        ns = self._W_NS
        current_col = 0
        for tc in row.findall(f"{ns}tc"):
            span = self._xml_grid_span(tc)
            if current_col <= col_idx < current_col + span:
                return tc, span
            current_col += span
        return None, 0
