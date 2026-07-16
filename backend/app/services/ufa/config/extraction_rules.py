"""要素提取规则 + 3.1 专项规则 + 表格命名规则（关键词）"""

from pathlib import Path

import pandas as pd

from .models import ExtractRule, ExtractRule31, NamingRule, ReportType


class TableNamingRules:
    """表格命名规则：根据表格内容关键词匹配标准表名。

    消费 ``表格提取规则表.xlsx`` 中的 ``表格命名规则（关键词）`` sheet。
    合并后的单 sheet 含 ``报告类型`` 列（年报/中报/季报/审计报告），
    每行格式：``报告类型`` + ``表格内容关键词``（& 连接的多个关键词）→ ``表格名称1``~``表格名称6``。
    """

    # 合并后的单 sheet 名称
    _SHEET_NAME = "表格命名规则（关键词）"

    # 报告类型文本 → 查找键（ReportType 枚举或字符串）
    # "审计报告" 不属于 ReportType 枚举（仅用于基金定期报告流水线），
    # 但命名规则需支持，故用字符串键存储。
    _REPORT_TYPE_MAP = {
        "年报": ReportType.ANNUAL,
        "中报": ReportType.SEMI_ANNUAL,
        "季报": ReportType.QUARTERLY,
        "审计报告": "审计报告",
    }

    # Supported workbook filenames (primary → fallback).
    _WORKBOOK_NAMES = ("表格提取规则表.xlsx", "data_extract_rules.xlsx")

    def __init__(self, config_dir: Path):
        self.config_dir = Path(config_dir)
        # 键为 ReportType 枚举或字符串（"审计报告"）
        self._rules: dict[ReportType | str, list[NamingRule]] = {}

    def _find_workbook(self) -> Path | None:
        for name in self._WORKBOOK_NAMES:
            path = self.config_dir / name
            if path.exists():
                return path
        return None

    def load(self) -> None:
        raise NotImplementedError(
            "Excel loading removed — use DbConfigLoader from app.services.ufa.db_config_loader"
        )

    def _load_from_excel_deprecated(self) -> None:
        xlsx_path = self._find_workbook()
        if xlsx_path is None:
            return

        try:
            df = pd.read_excel(xlsx_path, sheet_name=self._SHEET_NAME, dtype=str)
        except Exception:
            return

        for rt_str, report_type_key in self._REPORT_TYPE_MAP.items():
            rt_df = df[df["报告类型"].astype(str).str.strip() == rt_str]
            rules: list[NamingRule] = []
            for _, row in rt_df.iterrows():
                keywords_raw = str(row.get("表格内容关键词", "")).strip()
                if not keywords_raw or keywords_raw == "nan":
                    continue
                keywords = [k.strip() for k in keywords_raw.split("&") if k.strip()]
                if not keywords:
                    continue
                table_names: list[str] = []
                for i in range(1, 7):
                    col = f"表格名称{i}"
                    val = str(row.get(col, "")).strip()
                    if val and val != "nan":
                        table_names.append(val)
                if table_names:
                    rules.append(NamingRule(keywords=keywords, table_names=table_names))
            self._rules[report_type_key] = rules

    def get_rules(self, report_type: ReportType | str) -> list[NamingRule]:
        return self._rules.get(report_type, [])

    def match(self, report_type: ReportType | str, table_text: str) -> list[str]:
        """根据表格全文匹配标准表名，返回所有命中的表名列表（含份额变体）。"""
        if not table_text:
            return []
        results: list[str] = []
        for rule in self.get_rules(report_type):
            if all(kw in table_text for kw in rule.keywords):
                results.extend(rule.table_names)
        return results

    @property
    def total_rules(self) -> int:
        return sum(len(rules) for rules in self._rules.values())


class ExtractionRules:

    _WORKBOOK_NAMES = ("表格提取规则表.xlsx", "data_extract_rules.xlsx")

    def __init__(self, config_dir: Path):
        self.config_dir = Path(config_dir)
        self.rule_map: dict[str, dict[str, ExtractRule]] = {}
        self.rule_31: dict[int, ExtractRule31] = {}
        self.naming_rules: TableNamingRules | None = None

    def _find_workbook(self) -> Path:
        for name in self._WORKBOOK_NAMES:
            path = self.config_dir / name
            if path.exists():
                return path
        raise FileNotFoundError(
            f"表格提取规则表.xlsx 或 data_extract_rules.xlsx 未找到: {self.config_dir}"
        )

    def load(self) -> None:
        raise NotImplementedError(
            "Excel loading removed — use DbConfigLoader from app.services.ufa.db_config_loader"
        )

    def _load_from_excel_deprecated(self) -> None:
        xlsx_path = self._find_workbook()

        # 合并后的单 sheet："表格要素提取规则"，含"报告类型"列（年报/中报/季报/审计报告）
        sheet_name = "表格要素提取规则"
        report_types = ["年报", "中报", "季报", "审计报告"]

        try:
            df = pd.read_excel(xlsx_path, sheet_name=sheet_name, dtype=str)
        except Exception as e:
            raise RuntimeError(f"加载要素规则失败 [{sheet_name}]: {e}") from e

        for report_type in report_types:
            rt_df = df[df["报告类型"].astype(str).str.strip() == report_type]
            if not rt_df.empty:
                self._parse_extraction_sheet(rt_df, report_type)

        self._load_rule_31(xlsx_path)
        self.naming_rules = TableNamingRules(self.config_dir)
        self.naming_rules.load()

    def get_rule(self, report_type: str, table_name: str) -> ExtractRule | None:
        return self.rule_map.get(report_type, {}).get(table_name)

    def get_rule_31(self, share_count: int) -> ExtractRule31 | None:
        return self.rule_31.get(share_count)

    @property
    def table_count(self) -> int:
        return sum(len(rules) for rules in self.rule_map.values())

    def _parse_extraction_sheet(self, df: pd.DataFrame, report_type: str) -> None:
        rules: dict[str, ExtractRule] = {}
        for _, row in df.iterrows():
            table_name = str(row.get("表格名称", "")).strip()
            if not table_name or table_name == "nan":
                continue

            total_cols_raw = str(row.get("表格总列数", "X")).strip()
            try:
                total_cols: str | int = int(total_cols_raw)
            except ValueError:
                total_cols = total_cols_raw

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

            rules[table_name] = ExtractRule(
                table_name=table_name,
                total_cols=total_cols,
                item_col=str(row.get("项目所在列", "A")).strip(),
                data_start_col=str(row.get("数据起始列", "B")).strip(),
                item_start_row=item_start_row,
                column_names=column_names,
                split_col=split_col,
                split_keyword=split_keyword,
            )

        self.rule_map[report_type] = rules

    def _load_rule_31(self, xlsx_path: Path) -> None:
        try:
            df = pd.read_excel(xlsx_path, sheet_name="3.1 主要会计数据和财务指标提取规则", dtype=str)
        except Exception:
            return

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
