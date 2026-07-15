"""期间分段引擎

在分割列（或同行其他单元格）中遇到分割关键词时切换期间标签。

部分附注表（如 7.4.7.2）把「上年度末」写在数据区表头而非分割列，
因此在分割列未命中时回退到整行扫描。
"""


class PeriodSplitter:
    @staticmethod
    def split(
        data: list[list[str | None]],
        split_col: int,
        split_keyword: str,
        item_col: int = 0,
        default_period: str = "本年度",
        next_period: str = "上年度",
    ) -> list[tuple[int, int, str]]:
        """返回 [(start_row, end_row, period_label), ...]"""
        segments: list[tuple[int, int, str]] = []
        current_start = 0
        current_period = default_period

        for row_idx, row in enumerate(data):
            if PeriodSplitter._row_has_keyword(row, split_col, split_keyword):
                segments.append((current_start, row_idx, current_period))
                current_start = row_idx + 1
                current_period = next_period

        segments.append((current_start, len(data), current_period))
        return segments

    @staticmethod
    def _row_has_keyword(
        row: list[str | None],
        split_col: int,
        split_keyword: str,
    ) -> bool:
        if not split_keyword:
            return False
        if split_col < len(row):
            cell = (row[split_col] or "").strip()
            if cell and split_keyword in cell:
                return True
        # Fallback: stacked dual-period headers put the keyword in data cells
        for idx, raw in enumerate(row):
            if idx == split_col:
                continue
            cell = (raw or "").strip()
            if cell and split_keyword in cell:
                return True
        return False
