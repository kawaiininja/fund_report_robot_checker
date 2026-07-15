"""通用数值扫描提取器

对规则引擎未覆盖的单元格做兜底提取：扫描表格全部网格，
识别可清洗为 Decimal 的数值，用行/列标签构建 UFA 键。
"""

from ..cleaning.cleaner import DataCleaner
from ..reconciliation.formula_semantics import is_code_field_text
from ..ufa.address import ExtractedField
from ..ufa.mapper import build_ufa_key


class GenericNumericExtractor:
    """扫描表格全部单元格，提取未被规则引擎覆盖的数值。"""

    def __init__(self, cleaner: DataCleaner | None = None):
        self.cleaner = cleaner or DataCleaner()

    def extract_table(
        self,
        table_name: str,
        grid: list[list[str | None]],
        table_index: int,
        *,
        share: str | None = None,
        sub_table: str | None = None,
        header_row: int = 0,
        skip_cells: set[tuple[int, int, int]] | None = None,
    ) -> list[ExtractedField]:
        """从 grid 中提取 skip_cells 未覆盖的数值单元格。"""
        if not grid:
            return []

        skip = skip_cells or set()
        col_labels = self._column_labels(grid, header_row)
        fields: list[ExtractedField] = []

        for row_idx, row in enumerate(grid):
            if row_idx <= header_row:
                continue
            row_label = self._row_label(row)
            for col_idx, cell in enumerate(row):
                if (table_index, row_idx, col_idx) in skip:
                    continue
                text = (cell or "").strip()
                if not text:
                    continue
                col_name = col_labels[col_idx] if col_idx < len(col_labels) else f"列{col_idx + 1}"
                item = row_label or f"行{row_idx + 1}"
                period = col_name or f"列{col_idx + 1}"
                ufa = build_ufa_key(table_name, item, period, share, sub_table)
                is_code = is_code_field_text(item, col_name, ufa)
                numeric = None if is_code else self.cleaner.clean(text, col_name)
                if numeric is None and not is_code:
                    continue

                fields.append(ExtractedField(
                    table_name=table_name,
                    share=share,
                    sub_table=sub_table,
                    item=item,
                    period=period,
                    column_name=col_name,
                    raw_value=text,
                    numeric_value=numeric,
                    ufa=ufa,
                    source_table_index=table_index,
                    source_row=row_idx,
                    source_col=col_idx,
                ))

        return fields

    def _column_labels(self, grid: list[list[str | None]], header_row: int) -> list[str]:
        if header_row >= len(grid):
            return []
        header = grid[header_row]
        labels: list[str] = []
        for col_idx, cell in enumerate(header):
            text = (cell or "").strip()
            labels.append(text or f"列{col_idx + 1}")
        return labels

    def _row_label(self, row: list[str | None]) -> str:
        for cell in row:
            text = (cell or "").strip()
            if not text:
                continue
            if self.cleaner.clean(text) is not None:
                continue
            return text
        return ""
