"""Models returned by the Phase 6 evaluator."""

from dataclasses import dataclass, field
from decimal import Decimal


_QUARTER_TOKENS: dict[int, tuple[str, ...]] = {
    1: ("一季报", "1季度报"),
    2: ("二季报", "2季度报"),
    3: ("三季报", "3季度报"),
    4: ("四季报", "4季度报"),
}


@dataclass
class ReconciliationResult:
    formula: str
    status: str
    # Decimal for numeric rules; str for identifier (code) equality
    left_value: Decimal | str | None = None
    right_value: Decimal | str | None = None
    diff_value: Decimal | str | None = None
    missing_fields: list[str] = field(default_factory=list)
    message: str = ""
    # Fields where the token was absent from the store but the parent table
    # *was* extracted — the evaluator returns Decimal("0") as a placeholder.
    # Distinguishes real business zeros from extraction-gap zeros.
    placeholder_fields: list[str] = field(default_factory=list)
    # field_missing 归因结果（None=未经归因或正常保留的真缺口）：
    # disclosed_empty / source_not_disclosed（已改写 skipped）/
    # prefix_unmapped / raw_text_empty / token_empty / resolver_error /
    # section_not_located（保守保留原因）。
    attribution_reason: str | None = None


@dataclass(frozen=True)
class ReconciliationRule:
    formula: str
    rule_sheet: str = ""
    rule_no: str = ""
    raw_formula: str = ""
    problem_type: str = ""
    severity: str = ""
    skip_new_fund: bool = False
    skip_cross: bool = False
    applicable_fund_types: list[str] = field(default_factory=list)
    excluded_fund_types: list[str] = field(default_factory=list)
    applicable_fund_codes: list[str] = field(default_factory=list)
    excluded_fund_codes: list[str] = field(default_factory=list)
    applicable_report_types: list[str] = field(default_factory=list)
    remark: str = ""

    def is_applicable_for_report(self, report_type: str, quarter: int | None = None) -> bool:
        """True when the rule may run on the given report type / quarter.

        Empty list = applicable to all. 一季报/二季报/三季报/四季报 additionally
        match a 季报 report of the corresponding quarter.
        """
        if not self.applicable_report_types:
            return True
        rt = (report_type or "").strip()
        candidates = {rt}
        if quarter is not None:
            candidates.update(_QUARTER_TOKENS.get(quarter, ()))
        return any(t.strip() in candidates for t in self.applicable_report_types)

    def is_critical_101_skip(self) -> bool:
        """Skip critical #101 per DEVELOPMENT_PLAN §3.5."""
        if str(self.rule_no).strip() != "101":
            return False
        return (self.severity or "").lower() == "critical"

    def is_applicable(
        self,
        fund_code: str,
        fund_type: str = "",
        is_new_fund: bool = False,
    ) -> bool:
        if self.skip_new_fund and is_new_fund:
            return False
        if self.applicable_fund_codes and fund_code not in self.applicable_fund_codes:
            return False
        if fund_code in self.excluded_fund_codes:
            return False
        if self.applicable_fund_types and fund_type not in self.applicable_fund_types:
            return False
        if fund_type and fund_type in self.excluded_fund_types:
            return False
        return True


@dataclass(frozen=True)
class ReconciliationSummary:
    recon_run_id: str
    extract_run_id: str
    rules_total: int
    rules_passed: int
    rules_failed: int
    rules_skipped: int
    status: str
    # field_missing 归因计数（resolver 未启用时为 None）：
    # {"field_missing_total", "attributed_skipped", "retained"}
    attribution: dict | None = None

