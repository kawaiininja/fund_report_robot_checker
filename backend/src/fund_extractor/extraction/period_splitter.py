"""期间分段引擎

在分割列中遇到分割关键词时切换期间标签。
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
            if split_col < len(row):
                cell = (row[split_col] or "").strip()
                if cell and split_keyword in cell:
                    segments.append((current_start, row_idx, current_period))
                    current_start = row_idx + 1
                    current_period = next_period

        segments.append((current_start, len(data), current_period))
        return segments
