"""要素提取主引擎

根据提取规则从 RawTable 中按行列定位提取结构化字段。
支持 period_splitter、special_tables(3.1)、share 解析、sub_table 标识。
"""

from ..config.extraction_rules import ExtractionRules
from ..cleaning.cleaner import DataCleaner
from ..reconciliation.formula_semantics import is_code_field_text
from ..ufa.address import ExtractedField
from ..ufa.mapper import build_ufa_key
from .period_splitter import PeriodSplitter
from .special_tables import SpecialTables31

# Map generic column names (列N) to semantic names for tables where
# the extraction rules Excel does not define column_names for all data columns.
# Key: table name pattern (matched via substring).  Value: {列N: semantic_name}.
COLUMN_NAME_OVERRIDES: dict[str, dict[str, str]] = {
    "3.2.1": {
        "列7": "业绩表现标准差差额",
    },
}


def _resolve_column_name(
    table_name: str,
    col_name: str,
    col_idx: int,
    has_multiple_data_cols: bool,
) -> str:
    """Resolve generic column names (列N) to semantic names for known tables.

    When the extraction rules Excel defines fewer column_names than actual
    data columns, _period_key() generates generic names like 列7.  This
    function maps those generic names to the expected semantic names so
    reconciliation formulas can reference extracted fields correctly.
    """
    if col_name or not has_multiple_data_cols:
        return col_name
    generic = f"列{col_idx + 1}"
    for pattern, overrides in COLUMN_NAME_OVERRIDES.items():
        if pattern in table_name:
            return overrides.get(generic, col_name)
    return col_name


class FieldExtractor:
    COL_LETTERS = {chr(65 + i): i for i in range(26)}  # A→0, B→1, ...

    def __init__(
        self,
        extraction_rules: ExtractionRules,
        cleaner: DataCleaner | None = None,
        fund_share_count: int = 2,
        report_type: str = "年报",
    ):
        self.extraction_rules = extraction_rules
        self.cleaner = cleaner or DataCleaner()
        self.period_splitter = PeriodSplitter()
        self.special_31 = SpecialTables31(extraction_rules, fund_share_count, report_type=report_type)
        self.fund_share_count = fund_share_count
        self.report_type = report_type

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
        # 按实际表格列数选择规则：同一表名可能配多条规则（如单/多份额类别的
        # 份额变动表），需按 actual_cols 选最匹配的，否则单份额类别表会用
        # 多份额类别规则（item_start_row=2）把 row 0 数据当表头跳过。
        actual_cols = max((len(r) for r in grid), default=0)
        getter = getattr(self.extraction_rules, "get_rule_for_columns", None)
        if callable(getter):
            rule = getter(report_type, table_name, actual_cols)
        else:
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

        # For split tables whose physical width exceeds the rule's total_cols,
        # treat the leading extra columns as item hierarchy (e.g. 7.4.7.2 where
        # columns A and B together form the item label). This mirrors the source
        # merge_ab_columns behaviour but is driven by the column-count mismatch.
        #
        # HEURISTIC: the difference between actual_cols and total_cols is only
        # interpreted as item-hierarchy columns when the swallowed columns are
        # mostly populated with text labels in data rows. This protects against
        # false positives caused by trailing empty cells or data-column
        # expansion. A future rules-schema improvement would be an explicit
        # ``item_end_col`` configuration, removing the need for this heuristic.
        extra_item_cols = self._extra_item_columns(
            grid, rule, item_col, data_start, item_start
        )
        effective_data_start = data_start + extra_item_cols

        fields: list[ExtractedField] = []
        for seg_start, seg_end, period in segments:
            fields.extend(
                self._extract_segment(
                    grid, seg_start, seg_end,
                    item_col, effective_data_start, item_start,
                    table_name, share, sub_table, period,
                    rule.column_names, table_index,
                    include_segment_period=bool(rule.split_col and rule.split_keyword),
                    extra_item_cols=extra_item_cols,
                )
            )

        return fields

    def extract_31(
        self,
        headers: list[list[str]],
        data: list[list[str | None]],
        table_index: int = 0,
        header_offset: int = 0,
    ) -> list[ExtractedField]:
        """3.1 表专用提取"""
        # Track where the actual data starts in the full grid. If we borrow the
        # first data row as a second header row, the data shifts down by one.
        data_start_row = header_offset
        # 借表头是为了拿份额名行（份额一/二…）。仅多数据列（多份额类别）且缺
        # 第二行表头时才借。单数据列（单份额类别，如中报/季报 3.1 表）无份额名行，
        # 不借——否则会把首行真实数据（如本期已实现收益）当表头吃掉，该单元格
        # 随后被 generic_extractor 用源文字列名兜底提取，与公式期望的
        # 「本期（份额一）」不匹配（issue ebf8a36d）。
        # 多列同样可能无份额名行：单份额类别年报 3.1 表为单行表头 + 3 个年度
        # 数据列，首行仍是真实数据（本期已实现收益）。故借之前校验候选行像
        # 份额名行（含非数值文本，如「A类」/份额名称），纯数值行不借——否则
        # 该行会被 generic 兜底成绝对年份键（…_2025年），与公式期望的
        # 「（份额一）_…_本年度」不匹配（华安安平年报 UFA-13/33/34 提取缺失）。
        data_col_count = max(len(headers[0]) - 1, 0) if headers else 0
        if len(headers) < 2 and data and data_col_count > 1:
            candidate_cells = [(c or "").strip() for c in data[0][1:]]
            looks_like_share_row = any(
                cell
                and cell not in ("-", "—", "–", "－")
                and self.cleaner.clean(cell) is None
                for cell in candidate_cells
            )
            if looks_like_share_row:
                headers = headers + [data[0]]
                data = data[1:]
                data_start_row = header_offset + 1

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

                raw = text
                ufa = build_ufa_key(
                    table_name="3.1 主要会计数据和财务指标",
                    item=item,
                    period=period,
                    share=share,
                )
                if is_code_field_text(item, col_name, ufa):
                    numeric = None
                else:
                    numeric = self.cleaner.clean(text, col_name)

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
                    source_row=data_start_row + row_idx,
                    source_col=col_idx,
                ))

        return fields

    # Rows that are section/column headers, not extractable line items.
    _HEADER_ITEMS = frozenset({"项目", "科目", "栏目"})

    def _extract_segment(
        self, grid, seg_start, seg_end,
        item_col, data_start, item_start,
        table_name, share, sub_table, period,
        column_names, table_index,
        include_segment_period=False,
        extra_item_cols=0,
    ) -> list[ExtractedField]:
        fields = []
        effective_column_names = list(column_names)
        is_money_fund_7472 = False
        if any(sec in table_name for sec in ("7.4.7.2", "6.4.7.2", "7.4.8.2")) and "交易性金融资产" in table_name:
            has_money_fund_header = any(
                any(cell and any(kw in cell for kw in ("按实际利率计算的账面价值", "影子定价", "偏离金额", "偏离度"))
                    for cell in r)
                for r in grid[seg_start:seg_end]
            ) or any(
                any(cell and any(kw in cell for kw in ("按实际利率计算的账面价值", "影子定价", "偏离金额", "偏离度"))
                    for cell in r)
                for r in grid[:min(3, len(grid))]
            )
            if has_money_fund_header:
                effective_column_names = ["按实际利率计算的账面价值", "影子定价", "偏离金额", "偏离度"]
                is_money_fund_7472 = True

        col_name_set = {c for c in effective_column_names if c}
        for row_idx in range(seg_start, seg_end):
            if row_idx < item_start:
                continue
            row = grid[row_idx] if row_idx < len(grid) else []
            raw_item = (row[item_col] or "").strip() if item_col < len(row) else ""
            item = self._resolve_item(row, item_col, data_start, extra_item_cols=extra_item_cols)
            if not item:
                continue
            # Skip repeated column-header rows inside later period segments
            # (e.g. 7.4.7.2 上年度 block starts with 项目/成本/…).
            # Use the raw item-column cell so merged hierarchy labels such as
            # "项目成本" do not bypass the header filter.
            if raw_item in self._HEADER_ITEMS or item in col_name_set or (is_money_fund_7472 and ("账面价值" in raw_item or "影子定价" in raw_item)):
                continue

            max_data_cols = len(row) - data_start
            for c in range(max_data_cols):
                col_idx = data_start + c
                text = (row[col_idx] or "").strip() if col_idx < len(row) else ""
                if not text:
                    continue

                col_name = _resolve_column_name(
                    table_name,
                    effective_column_names[c] if c < len(effective_column_names) else "",
                    col_idx,
                    max_data_cols > 1,
                )
                period_key = self._period_key(
                    segment_period=period,
                    column_name=col_name,
                    col_idx=col_idx,
                    has_multiple_data_cols=max_data_cols > 1,
                    include_segment_period=include_segment_period,
                )
                ufa = build_ufa_key(table_name, item, period_key, share, sub_table)
                if is_code_field_text(item, col_name, ufa):
                    numeric = None
                else:
                    numeric = self.cleaner.clean(text, col_name)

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

                # For money fund 7.4.7.2, "按实际利率计算的账面价值" (c=0) is the fair-value equivalent
                # that ties to balance sheet 7.1 交易性金融资产. Emit fair value alias field for formula compatibility.
                if is_money_fund_7472 and c == 0:
                    fv_period_key = self._period_key(
                        segment_period=period,
                        column_name="公允价值",
                        col_idx=col_idx,
                        has_multiple_data_cols=max_data_cols > 1,
                        include_segment_period=include_segment_period,
                    )
                    fv_ufa = build_ufa_key(table_name, item, fv_period_key, share, sub_table)
                    fields.append(ExtractedField(
                        table_name=table_name,
                        share=share,
                        sub_table=sub_table,
                        item=item,
                        period=fv_period_key,
                        column_name="公允价值",
                        raw_value=text,
                        numeric_value=numeric,
                        ufa=fv_ufa,
                        source_table_index=table_index,
                        source_row=row_idx,
                        source_col=col_idx,
                    ))

        return fields

    def _resolve_item(
        self,
        row: list[str | None],
        item_col: int,
        data_start: int,
        extra_item_cols: int = 0,
    ) -> str:
        """Resolve hierarchical note rows (e.g. 债券 / 合计 → 债券合计).

        When 数据起始列 leaves an intermediate column between the item column
        and numeric data, that cell is a subcategory label used by formulas
        such as ``债券合计_公允价值本年度``.

        For split tables whose physical width exceeds the rule's total_cols,
        ``extra_item_cols`` leading columns after ``item_col`` are concatenated
        directly (no underscore) to match the source merge_ab_columns semantics
        for tables like 7.4.7.2.
        """
        item = (row[item_col] or "").strip() if item_col < len(row) else ""
        if not item:
            return ""
        if extra_item_cols > 0:
            parts = [item]
            for i in range(1, extra_item_cols + 1):
                sub_col = item_col + i
                if sub_col >= len(row):
                    break
                sub = (row[sub_col] or "").strip()
                if sub and sub not in parts:
                    parts.append(sub)
            return "".join(parts)
        if data_start <= item_col + 1:
            return item
        sub_col = item_col + 1
        if sub_col >= len(row) or sub_col >= data_start:
            return item
        sub = (row[sub_col] or "").strip()
        if not sub or sub == item:
            return item
        if sub in {"合计", "小计"}:
            return f"{item}{sub}"
        return f"{item}_{sub}"

    def _extra_item_columns(
        self,
        grid: list[list[str | None]],
        rule,
        item_col: int,
        data_start: int,
        item_start: int,
    ) -> int:
        """Return how many columns immediately after item_col should be merged into the item.

        Only applied to split tables (rule.split_col + rule.split_keyword) where
        the parsed table is wider than the rule's total_cols. The difference is
        treated as leading item-hierarchy columns, which shifts the effective
        data_start rightwards without changing source_col reporting.

        HEURISTIC GUARDRAIL: the extra columns are only accepted when the cells
        between ``item_col`` and the shifted ``data_start`` are predominantly
        non-empty text in data rows (rows >= item_start). This avoids false
        positives from trailing empty cells or expanded numeric data columns.
        In the future the rules schema should expose an explicit ``item_end_col``
        so this inference becomes unnecessary.
        """
        if not (rule.split_col and rule.split_keyword):
            return 0
        total_cols = rule.total_cols
        if not isinstance(total_cols, int):
            return 0
        actual_cols = max((len(row) for row in grid), default=0)
        if actual_cols <= total_cols:
            return 0
        extra = actual_cols - total_cols
        # Ensure at least one data column remains after shifting data_start.
        if data_start + extra >= actual_cols:
            return 0

        # Validate that the candidate hierarchy columns are text labels in data
        # rows, not empty padding or numeric data columns.
        data_rows = grid[item_start:] if item_start < len(grid) else []
        if not data_rows:
            return 0
        total_data_rows = len(data_rows)
        # Threshold: more than half of the data rows must have text in every
        # candidate hierarchy column, and the majority of those populated cells
        # must be non-numeric (i.e. textual labels, not data values).
        min_populated_rows = (total_data_rows // 2) + 1
        for candidate_col in range(item_col + 1, data_start + extra):
            populated = 0
            numeric = 0
            for row in data_rows:
                if candidate_col >= len(row):
                    continue
                cell = (row[candidate_col] or "").strip()
                if not cell:
                    continue
                populated += 1
                if self._is_numeric_text(cell):
                    numeric += 1
            if populated < min_populated_rows:
                return 0
            if populated and numeric / populated > 0.5:
                return 0
        return extra

    @staticmethod
    def _is_numeric_text(text: str) -> bool:
        """Return True when *text* looks like a numeric data value.

        Used by the item-hierarchy heuristic to distinguish textual labels
        (e.g. 交易所市场) from numeric data columns. Percent signs, commas and
        decimals are accepted so values like ``1,234.56`` or ``10%`` are still
        recognised as numeric.
        """
        cleaned = text.replace(",", "").replace("%", "").replace(" ", "").strip()
        if not cleaned:
            return False
        try:
            float(cleaned)
            return True
        except ValueError:
            return False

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
        tables, the segment label is appended to the column name to match the
        source key convention (e.g. ``成本本年度`` / ``公允价值上年度``).
        """
        if column_name and include_segment_period:
            return f"{column_name}{segment_period}"
        if column_name:
            return column_name
        if has_multiple_data_cols:
            return f"列{col_idx + 1}{segment_period}"
        return segment_period
