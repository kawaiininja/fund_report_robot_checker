"""Canonical data models for fund report extraction."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class BasicInfo:
    file_path: str = ""
    file_name: str = ""
    fund_code: str = ""
    fund_name: str = ""
    report_date: str = ""
    fund_type: str = ""
    share_class: str = ""
    report_type: str = ""

    def to_dict(self) -> dict[str, str]:
        return {
            "file_path": self.file_path,
            "file_name": self.file_name,
            "fund_code": self.fund_code,
            "fund_name": self.fund_name,
            "report_date": self.report_date,
            "fund_type": self.fund_type,
            "share_class": self.share_class,
            "report_type": self.report_type,
        }


@dataclass
class FinancialRow:
    fund_code: str = ""
    fund_name: str = ""
    report_date: str = ""
    share_class: str = ""
    indicator_name: str = ""
    amounts: str = ""
    percentages: str = ""

    def to_dict(self) -> dict[str, str]:
        return {
            "fund_code": self.fund_code,
            "fund_name": self.fund_name,
            "report_date": self.report_date,
            "share_class": self.share_class,
            "indicator_name": self.indicator_name,
            "amounts": self.amounts,
            "percentages": self.percentages,
        }


@dataclass
class NavPerformanceRow:
    fund_code: str = ""
    fund_name: str = ""
    report_date: str = ""
    share_class: str = ""
    period: str = ""
    nav_growth_rate: str = ""
    nav_growth_rate_std: str = ""
    benchmark_return: str = ""
    benchmark_return_std: str = ""
    difference_1: str = ""
    difference_2: str = ""

    def to_dict(self) -> dict[str, str]:
        return {
            "fund_code": self.fund_code,
            "fund_name": self.fund_name,
            "report_date": self.report_date,
            "share_class": self.share_class,
            "period": self.period,
            "nav_growth_rate": self.nav_growth_rate,
            "nav_growth_rate_std": self.nav_growth_rate_std,
            "benchmark_return": self.benchmark_return,
            "benchmark_return_std": self.benchmark_return_std,
            "difference_1": self.difference_1,
            "difference_2": self.difference_2,
        }


@dataclass
class PortfolioRow:
    fund_code: str = ""
    fund_name: str = ""
    report_date: str = ""
    share_class: str = ""
    table_index: int = 0
    item: str = ""
    amount: str = ""
    percentage: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "fund_code": self.fund_code,
            "fund_name": self.fund_name,
            "report_date": self.report_date,
            "share_class": self.share_class,
            "table_index": self.table_index,
            "item": self.item,
            "amount": self.amount,
            "percentage": self.percentage,
        }


@dataclass
class ShareChangeRow:
    fund_code: str = ""
    fund_name: str = ""
    report_date: str = ""
    share_class: str = ""
    begin_share: str = ""
    end_share: str = ""
    subscription_share: str = ""
    redemption_share: str = ""
    change_amount: str = ""

    def to_dict(self) -> dict[str, str]:
        return {
            "fund_code": self.fund_code,
            "fund_name": self.fund_name,
            "report_date": self.report_date,
            "share_class": self.share_class,
            "begin_share": self.begin_share,
            "end_share": self.end_share,
            "subscription_share": self.subscription_share,
            "redemption_share": self.redemption_share,
            "change_amount": self.change_amount,
        }


@dataclass
class FundExpenseRow:
    fund_code: str = ""
    fund_name: str = ""
    report_date: str = ""
    share_class: str = ""
    report_type: str = ""
    expense_type: str = ""
    amount: str = ""
    amount_prev: str = ""
    period: str = ""

    def to_dict(self) -> dict[str, str]:
        return {
            "fund_code": self.fund_code,
            "fund_name": self.fund_name,
            "report_date": self.report_date,
            "share_class": self.share_class,
            "report_type": self.report_type,
            "expense_type": self.expense_type,
            "amount": self.amount,
            "amount_prev": self.amount_prev,
            "period": self.period,
        }


@dataclass
class HolderInfoRow:
    fund_code: str = ""
    fund_name: str = ""
    report_date: str = ""
    share_class: str = ""
    holder_count: str = ""
    avg_share_per_holder: str = ""
    institution_share: str = ""
    institution_ratio: str = ""
    individual_share: str = ""
    individual_ratio: str = ""

    def to_dict(self) -> dict[str, str]:
        return {
            "fund_code": self.fund_code,
            "fund_name": self.fund_name,
            "report_date": self.report_date,
            "share_class": self.share_class,
            "holder_count": self.holder_count,
            "avg_share_per_holder": self.avg_share_per_holder,
            "institution_share": self.institution_share,
            "institution_ratio": self.institution_ratio,
            "individual_share": self.individual_share,
            "individual_ratio": self.individual_ratio,
        }


@dataclass
class DocumentExtractionResult:
    """Single document extraction (rule or llm or merged)."""

    file_path: str
    source: str = "rule"  # rule | llm | merged
    basic_info: BasicInfo | None = None
    financial_indicators: list[FinancialRow] = field(default_factory=list)
    nav_performance: list[NavPerformanceRow] = field(default_factory=list)
    portfolio: list[PortfolioRow] = field(default_factory=list)
    share_changes: list[ShareChangeRow] = field(default_factory=list)
    fund_expenses: list[FundExpenseRow] = field(default_factory=list)
    holder_info: list[HolderInfoRow] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "file_path": self.file_path,
            "source": self.source,
            "basic_info": self.basic_info.to_dict() if self.basic_info else None,
            "financial_indicators": [r.to_dict() for r in self.financial_indicators],
            "nav_performance": [r.to_dict() for r in self.nav_performance],
            "portfolio": [r.to_dict() for r in self.portfolio],
            "share_changes": [r.to_dict() for r in self.share_changes],
            "fund_expenses": [r.to_dict() for r in self.fund_expenses],
            "holder_info": [r.to_dict() for r in self.holder_info],
            "errors": self.errors,
        }


@dataclass
class ExtractionBatchResult:
    """Batch run aggregate."""

    documents: list[DocumentExtractionResult] = field(default_factory=list)
    conflicts: list[dict[str, Any]] = field(default_factory=list)
    stats: dict[str, Any] = field(default_factory=dict)
