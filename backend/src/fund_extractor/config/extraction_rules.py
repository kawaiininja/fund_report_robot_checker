"""要素提取规则 + 3.1 专项规则"""

from pathlib import Path

import pandas as pd

from .models import ExtractRule, ExtractRule31


class ExtractionRules:
    def __init__(self, config_dir: Path):
        self.config_dir = Path(config_dir)
        # (report_type, table_name) → list[ExtractRule]
        # 同一表名可配多条规则（如份额变动表的单份额类别 total_cols=2 与
        # 多份额类别 total_cols='X'），按实际表格列数在 get_rule_for_columns 选择。
        self.rule_map: dict[str, dict[str, list[ExtractRule]]] = {}
        # 3.1 专项规则: 份额列数 N → ExtractRule31
        self.rule_31: dict[int, ExtractRule31] = {}

    def load(self) -> None:
        xlsx_path = self.config_dir / "表格提取规则表.xlsx"
        if not xlsx_path.exists():
            raise FileNotFoundError(f"表格提取规则表.xlsx 未找到: {xlsx_path}")

        xls = pd.ExcelFile(xlsx_path)
        if "表格要素提取规则" in xls.sheet_names:
            try:
                df = pd.read_excel(xlsx_path, sheet_name="表格要素提取规则", dtype=str)
                for report_type in ["年报", "中报", "季报"]:
                    df_filtered = df[df["报告类型"] == report_type]
                    self._parse_extraction_sheet(df_filtered, report_type)
            except Exception as e:
                raise RuntimeError(f"加载要素规则失败 [表格要素提取规则]: {e}") from e
        else:
            sheet_map = {
                "表格要素提取规则-年报": "年报",
                "表格要素提取规则-中报": "中报",
                "表格要素提取规则-季报": "季报",
            }

            for sheet_name, report_type in sheet_map.items():
                try:
                    df = pd.read_excel(xlsx_path, sheet_name=sheet_name, dtype=str)
                    self._parse_extraction_sheet(df, report_type)
                except Exception as e:
                    raise RuntimeError(f"加载要素规则失败 [{sheet_name}]: {e}") from e

        # 加载 3.1 专项规则
        self._load_rule_31(xlsx_path)

    def get_rule(self, report_type: str, table_name: str) -> ExtractRule | None:
        """返回该表的第一条规则（向后兼容）。

        当同一表名配了多条规则时（如单/多份额类别的份额变动表），应改用
        ``get_rule_for_columns`` 按实际表格列数选择，否则会固定取第一条
        而忽略列数更匹配的另一条。
        """
        rules = self.rule_map.get(report_type, {}).get(table_name)
        return rules[0] if rules else None

    def get_rule_for_columns(
        self,
        report_type: str,
        table_name: str,
        actual_cols: int,
    ) -> ExtractRule | None:
        """按实际表格列数选择最匹配的提取规则。

        同一表名可能配多条规则：单份额类别表（total_cols=2, item_start_row=1,
        无表头行）与多份额类别表（total_cols='X', item_start_row=2, row 0 为
        列名表头）。若不加区分地用后者，会把单份额类别表的 row 0（数据行）
        当表头跳过，导致 ``报告期期初基金份额总额`` 等首行字段丢失
        （见 issue c96025c4）。

        选择策略：
        1. 仅有 0/1 条规则 → 直接返回；
        2. 优先返回 ``total_cols`` 为 int 且等于 actual_cols 的规则；
        3. 否则返回 ``total_cols`` 为 'X'（动态）的规则；
        4. 兜底返回第一条。
        """
        rules = self.rule_map.get(report_type, {}).get(table_name)
        if not rules:
            return None
        if len(rules) == 1:
            return rules[0]
        for r in rules:
            if isinstance(r.total_cols, int) and r.total_cols == actual_cols:
                return r
        for r in rules:
            if not isinstance(r.total_cols, int):
                return r
        return rules[0]

    def get_table_names(self, report_type: str) -> set[str]:
        """Return all table names that have an extraction rule for report_type."""
        return set(self.rule_map.get(report_type, {}).keys())

    def get_rule_31(self, share_count: int) -> ExtractRule31 | None:
        return self.rule_31.get(share_count)

    # ---- 内部 ----

    def _parse_extraction_sheet(self, df: pd.DataFrame, report_type: str) -> None:
        rules: dict[str, list[ExtractRule]] = {}
        for _, row in df.iterrows():
            table_name = str(row.get("表格名称", "")).strip()
            if not table_name or table_name == "nan":
                continue

            total_cols_raw = str(row.get("表格总列数", "X")).strip()
            try:
                total_cols: str | int = int(total_cols_raw)
            except ValueError:
                total_cols = total_cols_raw  # "X" 表示动态

            column_names = []
            for i in range(1, 19):
                col = f"列名{i}"
                val = str(row.get(col, "")).strip()
                if val and val != "nan":
                    column_names.append(val)

            item_start_row_raw = str(row.get("项目起始行", "1")).strip()
            try:
                item_start_row = int(item_start_row_raw)
            except ValueError:
                item_start_row = 1

            split_col_raw = str(row.get("分割列", "")).strip()
            split_col = split_col_raw if split_col_raw and split_col_raw != "nan" else None

            split_keyword_raw = str(row.get("分割关键词", "")).strip()
            split_keyword = split_keyword_raw if split_keyword_raw and split_keyword_raw != "nan" else None

            rule = ExtractRule(
                table_name=table_name,
                total_cols=total_cols,
                item_col=str(row.get("项目所在列", "A")).strip(),
                data_start_col=str(row.get("数据起始列", "B")).strip(),
                item_start_row=item_start_row,
                column_names=column_names,
                split_col=split_col,
                split_keyword=split_keyword,
            )
            rules.setdefault(table_name, []).append(rule)

        self.rule_map[report_type] = rules

    def _load_rule_31(self, xlsx_path: Path) -> None:
        try:
            df = pd.read_excel(xlsx_path, sheet_name="3.1 主要会计数据和财务指标提取规则", dtype=str)
        except Exception:
            return  # Sheet 不存在

        for _, row in df.iterrows():
            try:
                share_count = int(str(row.get("2.1 基金基本情况列数", "0")))
            except ValueError:
                continue

            column_names = []
            for i in range(1, 22):
                col = f"列名{i}"
                val = str(row.get(col, "")).strip()
                if val and val != "nan":
                    column_names.append(val)

            if share_count >= 2 and column_names:
                self.rule_31[share_count] = ExtractRule31(
                    share_count=share_count,
                    total_cols=len(column_names),
                    column_names=column_names,
                )
