"""基金白名单 + 采集清单"""

from pathlib import Path
from collections import defaultdict

import pandas as pd

from .models import FundInfo, ReportType
from ..utils.chapter_mapping import normalize_collected_table


class FundRegistry:
    def __init__(self, config_dir: Path):
        self.config_dir = Path(config_dir)

        self.funds: dict[str, FundInfo] = {}
        self.fund_tables: dict[str, dict[ReportType, list[str]]] = defaultdict(dict)
        # 归一化后用于范围校验的集合
        self._normalized_tables: dict[str, dict[ReportType, set[str]]] = defaultdict(dict)

    def load(self) -> None:
        xlsx_path = self.config_dir / "基金信息表.xlsx"
        if not xlsx_path.exists():
            raise FileNotFoundError(f"基金信息表.xlsx 未找到: {xlsx_path}")

        df_funds = pd.read_excel(xlsx_path, sheet_name="基金类别信息", dtype={"基金代码": str})
        establish_cols = ("成立日期", "基金成立日期", "成立日")
        for _, row in df_funds.iterrows():
            code = str(row["基金代码"]).strip()
            name = str(row["基金名称"]).strip()
            if code and code != "nan":
                establish_date = None
                for col in establish_cols:
                    if col in row.index:
                        raw = str(row.get(col, "")).strip()
                        if raw and raw != "nan":
                            establish_date = self._normalize_establish_date(raw)
                            break
                self.funds[code] = FundInfo(
                    fund_code=code,
                    fund_name=name,
                    fund_type=(
                        str(row["基金类型"]).strip()
                        if "基金类型" in row.index
                        and str(row.get("基金类型", "")).strip() not in {"", "nan"}
                        else None
                    ),
                    establish_date=establish_date,
                )

        xls = pd.ExcelFile(xlsx_path)
        if "基金表格信息" in xls.sheet_names:
            try:
                df = pd.read_excel(xlsx_path, sheet_name="基金表格信息", dtype={"基金代码": str})
                for _, row in df.iterrows():
                    code = str(row.get("基金代码", "")).strip()
                    r_type_str = str(row.get("报告类型", "")).strip()
                    r_type = None
                    for rt in ReportType:
                        if rt.value == r_type_str:
                            r_type = rt
                            break
                    tables_str = str(row.get("采集到的sheet名称", ""))
                    if code and code != "nan" and r_type and tables_str and tables_str != "nan":
                        tables = [t.strip() for t in tables_str.split(",") if t.strip()]
                        self.fund_tables[code][r_type] = tables
                        normalized = {
                            normalize_collected_table(t, r_type.value) for t in tables
                        }
                        self._normalized_tables[code][r_type] = normalized
            except Exception:
                pass
        else:
            sheet_map = {
                "基金表格信息-年报": ReportType.ANNUAL,
                "基金表格信息-中报": ReportType.SEMI_ANNUAL,
                "基金表格信息-季报": ReportType.QUARTERLY,
            }
            for sheet_name, report_type in sheet_map.items():
                try:
                    df = pd.read_excel(xlsx_path, sheet_name=sheet_name, dtype={"基金代码": str})
                    for _, row in df.iterrows():
                        code = str(row["基金代码"]).strip()
                        tables_str = str(row.get("采集到的sheet名称", ""))
                        if code and code != "nan" and tables_str and tables_str != "nan":
                            tables = [t.strip() for t in tables_str.split(",") if t.strip()]
                            self.fund_tables[code][report_type] = tables
                            normalized = {
                                normalize_collected_table(t, report_type.value) for t in tables
                            }
                            self._normalized_tables[code][report_type] = normalized
                except Exception:
                    pass

    def get_fund(self, fund_code: str) -> FundInfo | None:
        return self.funds.get(fund_code)

    def get_tables(self, fund_code: str, report_type: ReportType) -> list[str]:
        return self.fund_tables.get(fund_code, {}).get(report_type, [])

    def has_fund(self, fund_code: str) -> bool:
        return fund_code in self.funds

    def is_in_scope(self, fund_code: str, report_type: ReportType, normalized_name: str) -> bool:
        """范围校验：归一化表名是否在采集清单中（含 chapter_mapping 归一化）"""
        return normalized_name in self._normalized_tables.get(fund_code, {}).get(report_type, set())

    @property
    def fund_count(self) -> int:
        return len(self.funds)

    @property
    def table_info_count(self) -> int:
        return len(self.fund_tables)

    @staticmethod
    def _normalize_establish_date(value: str) -> str | None:
        text = value.strip().replace("/", "-")
        if len(text) >= 10 and text[4] == "-" and text[7] == "-":
            return text[:10]
        digits = "".join(ch for ch in text if ch.isdigit())
        if len(digits) >= 8:
            return f"{digits[:4]}-{digits[4:6]}-{digits[6:8]}"
        if len(digits) == 4:
            return f"{digits}-01-01"
        return None
