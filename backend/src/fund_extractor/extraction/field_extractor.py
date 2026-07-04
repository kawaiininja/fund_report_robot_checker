"""要素提取主引擎

根据提取规则从 RawTable 中按行列定位提取结构化字段。
支持 period_splitter、special_tables(3.1)、share 解析、sub_table 标识。
"""

from ..config.extraction_rules import ExtractionRules
from ..cleaning.cleaner import DataCleaner
from ..ufa.address import ExtractedField
from ..ufa.mapper import build_ufa_key
from .period_splitter import PeriodSplitter
from .special_tables import SpecialTables31


class FieldExtractor:
    COL_LETTERS = {chr(65 + i): i for i in range(26)}  # A→0, B→1, ...

    def __init__(
        self,
        extraction_rules: ExtractionRules,
        cleaner: DataCleaner | None = None,
        fund_share_count: int = 2,
    ):
        self.extraction_rules = extraction_rules
        self.cleaner = cleaner or DataCleaner()
        self.period_splitter = PeriodSplitter()
        self.special_31 = SpecialTables31(extraction_rules, fund_share_count)
        self.fund_share_count = fund_share_count

    def extract(
        self,
        report_type: str,
        table_name: str,
        share: str | None,
        sub_table: str | None,
        row_range: tuple[int, int],
        col_range: tuple[int, int],
        grid: list[list[str | None]],
        table_index: int = 0,
    ) -> list[ExtractedField]:
        """主提取入口"""
        rule = self.extraction_rules.get_rule(report_type, table_name)
        if not rule:
            return []

        item_col = self._col_index(rule.item_col)
        data_start = self._col_index(rule.data_start_col)
        item_start = rule.item_start_row - 1  # 1-based → 0-based

        # period_splitter
        segments = None
        if rule.split_col and rule.split_keyword:
            split_col = self._col_index(rule.split_col)
            segments = self.period_splitter.split(
                grid, split_col, rule.split_keyword,
                item_col=item_col,
            )

        if not segments:
            segments = [(0, len(grid), "本年度")]

        fields: list[ExtractedField] = []
        for seg_start, seg_end, period in segments:
            fields.extend(
                self._extract_segment(
                    grid, seg_start, seg_end,
                    item_col, data_start, item_start,
                    table_name, share, sub_table, period,
                    rule.column_names, table_index,
                    include_segment_period=bool(rule.split_col and rule.split_keyword),
                )
            )

        return fields

    def extract_31(
        self,
        headers: list[list[str]],
        data: list[list[str | None]],
        table_index: int = 0,
    ) -> list[ExtractedField]:
        """3.1 表专用提取"""
        if len(headers) < 2 and data:
            headers = headers + [data[0]]
            data = data[1:]

        periods, shares, col_names = self.special_31.parse_two_row_header(headers)
        if not periods or not shares:
            return []

        fields = []
        item_col = 0  # A列
        item_start = 0  # 双行表头后从 row 0 开始（headers 已分离）

        for row_idx, row in enumerate(data):
            item = (row[item_col] or "").strip() if item_col < len(row) else ""
            if not item or item.startswith("3.1."):
                continue

            for col_idx in range(1, len(row)):
                text = (row[col_idx] or "").strip() if col_idx < len(row) else ""
                if not text:
                    continue

                period = periods[col_idx - 1] if col_idx - 1 < len(periods) else ""
                share = shares[col_idx - 1] if col_idx - 1 < len(shares) else None
                col_name = col_names[col_idx - 1] if col_idx - 1 < len(col_names) else ""

                numeric = self.cleaner.clean(text, col_name)
                raw = text

                ufa = build_ufa_key(
                    table_name="3.1 主要会计数据和财务指标",
                    item=item,
                    period=period,
                    share=share,
                )

                fields.append(ExtractedField(
                    table_name="3.1 主要会计数据和财务指标",
                    share=share,
                    item=item,
                    period=period,
                    column_name=col_name,
                    raw_value=raw,
                    numeric_value=numeric,
                    ufa=ufa,
                    source_table_index=table_index,
                    source_row=row_idx,
                    source_col=col_idx,
                ))

        return fields

    def _extract_segment(
        self, grid, seg_start, seg_end,
        item_col, data_start, item_start,
        table_name, share, sub_table, period,
        column_names, table_index,
        include_segment_period=False,
    ) -> list[ExtractedField]:
        fields = []
        for row_idx in range(seg_start, seg_end):
            if row_idx < item_start:
                continue
            row = grid[row_idx] if row_idx < len(grid) else []
            item = (row[item_col] or "").strip() if item_col < len(row) else ""
            if not item:
                continue

            max_data_cols = len(row) - data_start
            for c in range(max_data_cols):
                col_idx = data_start + c
                text = (row[col_idx] or "").strip() if col_idx < len(row) else ""
                if not text:
                    continue

                col_name = column_names[c] if c < len(column_names) else ""
                numeric = self.cleaner.clean(text, col_name)
                period_key = self._period_key(
                    segment_period=period,
                    column_name=col_name,
                    col_idx=col_idx,
                    has_multiple_data_cols=max_data_cols > 1,
                    include_segment_period=include_segment_period,
                )
                ufa = build_ufa_key(table_name, item, period_key, share, sub_table)

                fields.append(ExtractedField(
                    table_name=table_name,
                    share=share,
                    sub_table=sub_table,
                    item=item,
                    period=period_key,
                    column_name=col_name,
                    raw_value=text,
                    numeric_value=numeric,
                    ufa=ufa,
                    source_table_index=table_index,
                    source_row=row_idx,
                    source_col=col_idx,
                ))

        return fields

    def _col_index(self, col_letter: str) -> int:
        return self.COL_LETTERS.get(col_letter.upper(), 0)

    def _period_key(
        self,
        segment_period: str,
        column_name: str,
        col_idx: int,
        has_multiple_data_cols: bool,
        include_segment_period: bool,
    ) -> str:
        """Choose the UFA period segment from rule columns, not loop state.

        Most rule sheets encode the formula-address suffix in 列名N. For split
        tables, the segment label is retained to prevent current/prior sections
        with identical row and column labels from collapsing into one key.
        """
        if column_name and include_segment_period:
            return f"{segment_period}_{column_name}"
        if column_name:
            return column_name
        if has_multiple_data_cols:
            return f"{segment_period}_列{col_idx + 1}"
        return segment_period
