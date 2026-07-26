"""统计分析响应 DTO"""

from pydantic import BaseModel, Field


class AnalyticsDeltasOut(BaseModel):
    reports_delta_pct: float = 0.0
    auto_pass_delta_pp: float = 0.0
    duration_delta_sec: float = 0.0
    agree_delta_pp: float = 0.0


class AnalyticsSummaryOut(BaseModel):
    total_reports: int
    total_issues: int
    total_rules: int
    period_reports: int
    period_issues: int
    period_danger_count: int
    period_danger_handled: int
    auto_pass_rate: float
    avg_duration: str
    human_machine_confirm_rate: float
    human_machine_agree: float = Field(
        deprecated=True,
        description="已废弃，请使用 human_machine_confirm_rate",
    )
    saved_hours: int
    intercept_rate: float
    perf_rating: str
    analyst_equiv: float
    deltas: AnalyticsDeltasOut
    danger_rate: float
    danger_count: int = Field(
        deprecated=True,
        description="全库 danger 总数，请使用 period_danger_count 展示周期指标",
    )


class TrendPointOut(BaseModel):
    date: str
    count: int
    auto_pass: int


class TrendOut(BaseModel):
    days: int | None
    period: str
    data: list[TrendPointOut]


class CostSavingsOut(BaseModel):
    saved_hours: int
    saved_amount_wan: float
    speedup_pct: int
    non_danger_ratio_pct: float
    return_reduction_pct: float = Field(
        deprecated=True,
        description="已废弃，请使用 non_danger_ratio_pct",
    )
    hourly_rate: int
    manual_hours_per_report: float


class RobotDimensionOut(BaseModel):
    label: str
    value: int = Field(
        description="雷达得分（按 issue_source/通道）：该通道问题占比越低分越高，下限 50"
    )


class RobotPerformanceOut(BaseModel):
    dimensions: list[RobotDimensionOut]


class IssueSeverityStackOut(BaseModel):
    type: str
    danger: int = 0
    warning: int = 0
    info: int = 0


class IssueDistributionOut(BaseModel):
    distribution: dict[str, int]
    stacked_by_source: list[IssueSeverityStackOut]


class RulePerformanceItemOut(BaseModel):
    rule_id: str
    rule_code: str
    rule_name: str
    hits: int


class RulePerformanceOut(BaseModel):
    top_rules: list[RulePerformanceItemOut]


class GrowthTimelineEventOut(BaseModel):
    date: str
    event: str
    type: str


class GrowthTimelineOut(BaseModel):
    events: list[GrowthTimelineEventOut]


class HeatmapOut(BaseModel):
    matrix: list[list[int]]
