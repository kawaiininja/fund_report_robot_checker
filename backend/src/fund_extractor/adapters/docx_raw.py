"""Word (.docx) 报告适配器 — 解析 Word 表格为 RawTable

包含合并单元格网格化预处理（Grid Normalization）。
"""

from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterator

import docx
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

    def _normalize_grid(self, table) -> list[list[str]] | None:
        """合并单元格网格化：将 Word 表格展开为标准二维矩阵"""
        # 计算物理最大列数
        max_cols = 0
        for row in table.rows:
            max_cols = max(max_cols, len(row.cells))

        if max_cols == 0:
            return None

        rows_count = len(table.rows)
        # 用二维标记数组追踪已被合并填充的格子
        filled: list[list[bool]] = [[False] * max_cols for _ in range(rows_count)]
        grid: list[list[str]] = [[""] * max_cols for _ in range(rows_count)]

        for row_idx, row in enumerate(table.rows):
            col_idx = 0
            for cell in row.cells:
                # 跳过已被上方垂直合并填充的位置
                while col_idx < max_cols and filled[row_idx][col_idx]:
                    col_idx += 1
                if col_idx >= max_cols:
                    break

                text = cell.text or ""

                # 解析合并属性
                grid_span, v_merge = self._parse_merge_attrs(cell)
                for c in range(grid_span):
                    target_col = col_idx + c
                    if target_col < max_cols:
                        grid[row_idx][target_col] = text
                        filled[row_idx][target_col] = True

                # 垂直合并：往下填到第一个 vMerge=0 的行
                if v_merge:
                    for vr in range(row_idx + 1, rows_count):
                        v_text, v_span, v_next = self._get_vmerge_cell(table, vr, col_idx)
                        if v_span > 0:
                            for c in range(v_span):
                                tc = col_idx + c
                                if tc < max_cols:
                                    grid[vr][tc] = v_text
                                    filled[vr][tc] = True
                            if not v_next:
                                break
                        else:
                            break

                col_idx += grid_span

        return grid

    def _parse_merge_attrs(self, cell) -> tuple[int, bool]:
        """解析 gridSpan 和 vMerge 属性"""
        tc = cell._tc
        tcPr = tc.find("{http://schemas.openxmlformats.org/wordprocessingml/2006/main}tcPr")
        if tcPr is None:
            return 1, False

        grid_span = 1
        gs = tcPr.find("{http://schemas.openxmlformats.org/wordprocessingml/2006/main}gridSpan")
        if gs is not None:
            val = gs.get("{http://schemas.openxmlformats.org/wordprocessingml/2006/main}val")
            if val:
                grid_span = int(val)

        v_merge = False
        vm = tcPr.find("{http://schemas.openxmlformats.org/wordprocessingml/2006/main}vMerge")
        if vm is not None:
            val = vm.get("{http://schemas.openxmlformats.org/wordprocessingml/2006/main}val")
            v_merge = val != "0"  # 无 val 或 val!="0" 都表示继续合并

        return grid_span, v_merge

    def _get_vmerge_cell(self, table, row_idx: int, col_idx: int) -> tuple[str, int, bool]:
        """获取垂直合并的下一行单元格"""
        try:
            row = table.rows[row_idx]
            # 简单方案：匹配第 col_idx 个单元格（近似）
            if col_idx < len(row.cells):
                cell = row.cells[col_idx]
                text = cell.text or ""
                span, v_merge = self._parse_merge_attrs(cell)
                return text, span, v_merge
        except Exception:
            pass
        return "", 0, False
