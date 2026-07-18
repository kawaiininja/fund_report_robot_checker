"""账务数据提取规则 — 字段与源 load_account_rules 的 dict key 一一对应。"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class AccountRule:
    file_keyword: str
    sheet_keyword: str = ""
    table_name: str = ""
    header_rows: int = 1
    project_col: str = "A"
    data_start_col: str = "B"
    col_count: str = "X"
    col_names: list[str] = field(default_factory=list)
    share_handling: str = "无"
    fund_code_source: str = "文件名"
    fund_code_regex: str = r"(\d{6})"
    annual_table: str = ""
    mid_table: str = ""
    quarter_table: str = ""
    extract_mode: str = "逐行"
