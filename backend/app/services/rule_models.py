from typing import Any, Dict, List, Optional
from pydantic import BaseModel, Field, field_validator

def _parse_num(value: Any) -> Optional[float]:
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    s = str(value).strip()
    if s in ("-", "—", "N/A", "null", "None", ""):
        return None
    s = s.replace(",", "").replace("，", "").replace("%", "")
    try:
        return float(s)
    except ValueError:
        return None

class FinancialIndicatorClass(BaseModel):
    nav_per_share_end: Optional[float] = None
    nav_end: Optional[float] = None
    profit: Optional[float] = None
    realized_income: Optional[float] = None
    distributable_profit: Optional[float] = None
    retained_earnings: Optional[float] = None
    weighted_profit_per_share: Optional[float] = None
    distributable_profit_per_share: Optional[float] = None

    @field_validator('*', mode='before')
    def parse_numbers(cls, v):
        return _parse_num(v)

class ShareChangeClass(BaseModel):
    opening_shares: Optional[float] = None
    subscription_shares: Optional[float] = None
    redemption_shares: Optional[float] = None
    split_changes: Optional[float] = 0.0
    closing_shares: Optional[float] = None

    @field_validator('*', mode='before')
    def parse_numbers(cls, v):
        return _parse_num(v)

class NavPerformancePeriod(BaseModel):
    period: str = ""
    nav_growth_rate: Optional[float] = None
    benchmark_return: Optional[float] = None
    diff_1_3: Optional[float] = None
    nav_growth_std: Optional[float] = None
    benchmark_std: Optional[float] = None
    diff_2_4: Optional[float] = None

    @field_validator('nav_growth_rate', 'benchmark_return', 'diff_1_3', 'nav_growth_std', 'benchmark_std', 'diff_2_4', mode='before')
    def parse_numbers(cls, v):
        return _parse_num(v)

class Top10Stock(BaseModel):
    stock_name: str = ""
    nav_ratio: Optional[float] = None
    fair_value: Optional[float] = None

    @field_validator('nav_ratio', 'fair_value', mode='before')
    def parse_numbers(cls, v):
        return _parse_num(v)

class BalanceSheetData(BaseModel):
    total_assets: Optional[float] = None
    total_liabilities: Optional[float] = None
    total_equity: Optional[float] = None
    paid_in_capital: Optional[float] = None
    other_comprehensive_income: Optional[float] = None
    retained_earnings: Optional[float] = None
    trading_financial_assets: Optional[float] = None
    stock_investment: Optional[float] = None
    bond_investment: Optional[float] = None
    cash: Optional[float] = None
    settlement_provision: Optional[float] = None

    @field_validator("*", mode="before")
    def parse_numbers(cls, v):
        return _parse_num(v)


class IncomeStatementData(BaseModel):
    total_revenue: Optional[float] = None
    total_cost: Optional[float] = None
    total_profit: Optional[float] = None
    net_profit: Optional[float] = None
    income_tax: Optional[float] = None
    comprehensive_income: Optional[float] = None
    realized_income: Optional[float] = None
    fair_value_change: Optional[float] = None
    interest_income: Optional[float] = None
    investment_income: Optional[float] = None

    @field_validator("*", mode="before")
    def parse_numbers(cls, v):
        return _parse_num(v)


class EquityChangeData(BaseModel):
    opening_net_assets: Optional[float] = None
    closing_net_assets: Optional[float] = None
    comprehensive_income: Optional[float] = None
    subscription_net: Optional[float] = None
    redemption_net: Optional[float] = None
    distributed_profit: Optional[float] = None

    @field_validator("*", mode="before")
    def parse_numbers(cls, v):
        return _parse_num(v)


class PortfolioSummary(BaseModel):
    total_fair_value: Optional[float] = None
    stock_investment: Optional[float] = None
    bond_investment: Optional[float] = None
    fixed_income_total: Optional[float] = None
    items: Dict[str, Optional[float]] = Field(default_factory=dict)

    @field_validator("total_fair_value", "stock_investment", "bond_investment", "fixed_income_total", mode="before")
    def parse_numbers(cls, v):
        return _parse_num(v)


class HolderStructure(BaseModel):
    institutional_shares: Optional[float] = None
    individual_shares: Optional[float] = None
    total_shares: Optional[float] = None
    holder_count: Optional[float] = None
    institutional_ratio: Optional[float] = None

    @field_validator("*", mode="before")
    def parse_numbers(cls, v):
        return _parse_num(v)


class StandardizedExtractedData(BaseModel):
    report_info: Dict[str, Any] = Field(default_factory=dict)
    financial_indicators: Dict[str, FinancialIndicatorClass] = Field(default_factory=dict)
    share_changes: Dict[str, ShareChangeClass] = Field(default_factory=dict)
    nav_performance: Dict[str, List[NavPerformancePeriod]] = Field(default_factory=dict)
    top10_stocks: List[Top10Stock] = Field(default_factory=list)
    balance_sheet: BalanceSheetData = Field(default_factory=BalanceSheetData)
    income_statement: IncomeStatementData = Field(default_factory=IncomeStatementData)
    equity_changes: EquityChangeData = Field(default_factory=EquityChangeData)
    portfolio: PortfolioSummary = Field(default_factory=PortfolioSummary)
    holder_structure: Dict[str, HolderStructure] = Field(default_factory=dict)


# 别名
StandardizedReportData = StandardizedExtractedData

class IssueCandidate(BaseModel):
    """规则引擎检出的问题候选"""
    rule_code: str
    severity: str  # danger / warning / info / skip
    section_id: str
    title: str
    description: str
    node_id: str = ""
    page_number: int = 0
    diff_value: str = ""
    recon_detail: dict | None = None
    issue_source: str | None = None
    element_type: str | None = None
    l_rule_description: str | None = None
    quote: str | None = None
    highlight_pos: dict | None = None

class RuleContext(BaseModel):
    """规则执行上下文"""
    report_id: str = ""
    report_type: str = ""  # 季报/半年报/年报
    sections: List[Dict[str, Any]] = Field(default_factory=list)  # StructuredSection 的 dict 形式
    extracted_data: Optional[Dict[str, Any]] = None  # LLM 提取的结构化数据
    standardized_data: Optional[StandardizedExtractedData] = None
    ufa_store: Optional[Any] = None  # UFA 提取底稿 (Channel U)
    rule_scope: Optional[List[str]] = None  # 限定执行的规则类别
    disabled_rule_codes: Optional[List[str]] = None  # Rule 表禁用的 code
    db_fund_type: str = ""  # 从 DB fund.type 预查的基金类型（权威来源）

    class Config:
        arbitrary_types_allowed = True

    def __init__(self, **data):
        super().__init__(**data)
        if self.extracted_data and not self.standardized_data:
            try:
                self.standardized_data = StandardizedExtractedData(**self.extracted_data)
            except Exception as e:
                import logging
                logging.getLogger(__name__).warning(f"数据标准化失败: {e}")

    # ---- 便捷方法 ----
    def get_report_info(self) -> Dict[str, Any]:
        """获取报告分类信息 (Task1 提取)"""
        if self.standardized_data:
            return self.standardized_data.report_info
        if self.extracted_data:
            return self.extracted_data.get("report_info", {})
        return {}

    def get_fund_type(self) -> str:
        """推断基金类型，优先使用 DB 权威值，fallback 到名称/文本匹配"""
        if self.db_fund_type:
            return self._normalize_fund_type(self.db_fund_type)
        ri = self.get_report_info()
        fund_name = str(ri.get("fund_name", "") or ri.get("fund_short_name", ""))
        if "货币" in fund_name or "现金" in fund_name:
            return "money_market"
        if "ETF" in fund_name.upper() or "指数" in fund_name:
            return "index"
        if "债券" in fund_name or "纯债" in fund_name or "增强债" in fund_name or "信用债" in fund_name:
            return "bond"
        if "QDII" in fund_name or "港" in fund_name or "全球" in fund_name or "纳斯达克" in fund_name or "标普" in fund_name:
            return "qdii"
        for sec in self.sections:
            title = sec.get("title", "")
            text = sec.get("full_text", "")
            if "货币市场" in title or "摊余成本" in text and "万份" in text:
                return "money_market"
            if "ETF" in title and "基金" in title:
                return "index"
        return "equity"

    @staticmethod
    def _normalize_fund_type(db_type: str) -> str:
        """将 DB fund.type 中文值映射为规则引擎内部英文枚举。

        DB 值如 '货币型'/'债券型'/'混合型'/'股票型'/'商品基金（黄金）' 等，
        规则引擎内部用 money_market/bond/equity/index/qdii 等。
        """
        t = db_type.strip()
        if "货币" in t:
            return "money_market"
        if "债券" in t or "纯债" in t:
            return "bond"
        if "ETF" in t.upper() or "指数" in t:
            return "index"
        if "QDII" in t or "港" in t or "全球" in t:
            return "qdii"
        if "混合" in t:
            return "equity"  # 混合型归入 equity 通用类
        if "股票" in t:
            return "equity"
        if "商品" in t or "黄金" in t:
            return "equity"  # 商品基金无专属规则，归入通用
        return "equity"

    def get_effective_report_type(self) -> str:
        """获取有效的报告类型"""
        ri = self.get_report_info()
        rt = ri.get("report_type", "")
        if rt:
            return rt
        return self.report_type

    def find_section(self, keywords: List[str]) -> Optional[Dict[str, Any]]:
        """根据关键词查找章节"""
        for sec in self.sections:
            title = sec.get("title", "")
            for kw in keywords:
                if kw in title:
                    return sec
        return None

    def find_section_text(self, keywords: List[str]) -> str:
        """根据关键词查找章节文本"""
        sec = self.find_section(keywords)
        return sec.get("full_text", "") if sec else ""

    def find_all_sections(self, keywords: List[str]) -> List[Dict[str, Any]]:
        """根据关键词查找所有匹配章节"""
        results = []
        for sec in self.sections:
            title = sec.get("title", "")
            for kw in keywords:
                if kw in title:
                    results.append(sec)
                    break
        return results

    @property
    def report_data(self) -> Optional[StandardizedReportData]:
        return self.standardized_data

    def has_section(self, *keywords: str) -> bool:
        for sec in self.sections:
            title = sec.get("title", "")
            if any(kw in title for kw in keywords):
                return True
        return False

    def is_quarterly_report(self) -> bool:
        rt = self.get_effective_report_type().lower()
        return "季报" in rt or rt in ("q1", "q2", "q3", "q4")

    def is_annual_or_semi(self) -> bool:
        rt = self.get_effective_report_type().lower()
        return any(x in rt for x in ("年报", "半年报", "中报")) or rt in ("annual", "semi")

    def has_fund_type(self, *types: str) -> bool:
        return self.get_fund_type() in types

    def has_report_type(self, *types: str) -> bool:
        rt = self.get_effective_report_type().lower()
        return any(t.lower() in rt for t in types)

    def missing_fields(self, *fields: str) -> List[str]:
        missing: List[str] = []
        std = self.standardized_data
        if not std:
            return list(fields)
        for f in fields:
            parts = f.split(".")
            obj: Any = std
            for p in parts:
                if hasattr(obj, p):
                    obj = getattr(obj, p)
                else:
                    missing.append(f)
                    break
            else:
                if obj is None:
                    missing.append(f)
        return missing
