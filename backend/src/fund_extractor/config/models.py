"""数据模型 — Pydantic 定义"""

from enum import Enum
from pydantic import BaseModel, Field


class ReportType(str, Enum):
    ANNUAL = "年报"
    SEMI_ANNUAL = "中报"
    QUARTERLY = "季报"


class NamingRule(BaseModel):
    """命名规则：关键词组合 → 标准表名"""
    keywords: list[str] = Field(description="& 连接的多个关键词，全部命中即判定")
    table_names: list[str] = Field(description="命中后输出的标准名称，最多 6 个（对应份额一~六）")


class ExtractRule(BaseModel):
    """要素提取规则：列结构定位"""
    table_name: str = Field(description="标准表名")
    total_cols: str | int = Field(description="表格总列数，'X' 表示动态/不限")
    item_col: str = Field(default="A", description="项目名称所在列，A/B/C")
    data_start_col: str = Field(default="B", description="数据值起始列，B/C")
    item_start_row: int = Field(default=1, description="项目起始行，1-based")
    column_names: list[str] = Field(default_factory=list, description="各数据列的标准列名")
    split_col: str | None = Field(default=None, description="期间分割列")
    split_keyword: str | None = Field(default=None, description="分割关键词，如'上年度'")


class ExtractRule31(BaseModel):
    """3.1 主要会计数据和财务指标专用提取规则"""
    share_count: int = Field(ge=2, le=7, description="份额列数 N")
    total_cols: int = Field(description="3N 列")
    column_names: list[str] = Field(description="按 本年度(份额一)…前年度(份额六) 排列的列名")


class FundInfo(BaseModel):
    """基金基本信息"""
    fund_code: str
    fund_name: str
    fund_type: str | None = None  # 货币型 / 债券型 / …
    establish_date: str | None = None  # YYYY-MM-DD，用于跨期勾稽跳过


class FundTableInfo(BaseModel):
    """基金在某报告期的采集表格清单"""
    fund_code: str
    tables: list[str] = Field(description="逗号分隔的采集表名列表")
