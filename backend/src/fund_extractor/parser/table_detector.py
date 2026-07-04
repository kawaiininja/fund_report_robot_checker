"""表格边界检测 + 表头识别 + 续表合并"""

from .report_parser import RawTable


class TableDetector:
    """表头识别与续表检测"""

    @staticmethod
    def detect_header(grid: list[list[str]]) -> int:
        """前 5 行取非空单元格数最多的行作为表头行"""
        max_ne = 0
        header_row = 0
        max_rows = min(5, len(grid))
        for r in range(max_rows):
            ne = sum(1 for cell in grid[r] if cell.strip())
            if ne > max_ne:
                max_ne = ne
                header_row = r
        return header_row

    @staticmethod
    def is_continuation(prev_table: RawTable, current: RawTable) -> bool:
        """判断 current 是否为 prev 的续表"""
        if prev_table.cols != current.cols:
            return False
        # 检查首行是否含续表标识
        if current.data:
            first_row_text = " ".join(c or "" for c in current.data[0])
            continuation_markers = ["（续）", "(续)", "续表", "续上表"]
            return any(m in first_row_text for m in continuation_markers)
        return False

    @staticmethod
    def merge_continuation(prev_table: RawTable, current: RawTable) -> None:
        """将续表的数据行追加到前表，并刷新 text_blob 供关键词匹配。"""
        prev_table.data.extend(current.data)
        prev_table.rows = len(prev_table.headers) + len(prev_table.data)
        prev_table.text_blob = TableDetector._build_text_blob(prev_table)

    @staticmethod
    def _build_text_blob(table: RawTable) -> str:
        parts: list[str] = []
        for row in table.all_cells:
            for cell in row:
                if cell is None:
                    continue
                text = str(cell).strip()
                if text:
                    parts.append(text)
        return " ".join(parts)
