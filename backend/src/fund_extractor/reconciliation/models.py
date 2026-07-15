"""Models returned by the Phase 6 evaluator."""

from dataclasses import dataclass, field
from decimal import Decimal


@dataclass(frozen=True)
class ReconciliationResult:
    formula: str
    status: str
    # Decimal for numeric rules; str for identifier (code) equality
    left_value: Decimal | str | None = None
    right_value: Decimal | str | None = None
    diff_value: Decimal | str | None = None
    missing_fields: list[str] = field(default_factory=list)
    message: str = ""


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
    remark: str = ""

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

