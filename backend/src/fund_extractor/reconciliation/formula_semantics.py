"""Non-blocking / runtime formula semantic checks for reconciliation rules.

Detects common Excel misconfigurations that produce systematic false positives
when evaluated as Decimal equality.
"""

from __future__ import annotations

from typing import Any

# Comparing different code field types is a semantic error.
# Also used to gate string (non-Decimal) extraction/compare for identifiers.
CODE_FIELD_KEYWORDS = (
    "基金主代码",
    "交易代码",
    "基金代码",
    "下属分级基金的交易代码",
)
_CODE_FIELD_KEYWORDS = CODE_FIELD_KEYWORDS


def is_code_field_text(*parts: str | None) -> bool:
    """True when any label/UFA token refers to a fund/share trading code field."""
    blob = " ".join(p for p in parts if p)
    if not blob:
        return False
    return any(kw in blob for kw in CODE_FIELD_KEYWORDS)


def normalize_code_value(raw: str | None) -> str:
    """Normalize identifier text for equality: strip only, keep leading zeros."""
    return (raw or "").strip()

# Comparing different time windows is a semantic error.
_TIME_WINDOW_KEYWORDS = (
    "过去三个月",
    "过去六个月",
    "过去一年",
    "过去三年",
    "过去五年",
    "成立以来",
    "自基金合同生效起至今",
    "基金合同生效以来",
    "合同生效以来",
)

# Comparing unrelated volatility / return metrics is a semantic error.
_STD_METRIC_KEYWORDS = (
    "业绩比较基准收益率标准差",
    "份额净值增长率标准差",
    "累计净值增长率标准差",
)


def validate_formula_semantics(
    formula: str,
    rule_no: str = "",
    rule_sheet: str = "",
) -> list[dict[str, Any]]:
    """Return semantic warnings for a reconciliation formula.

    Checks:
    1. Left/right compare different code field types (主代码 vs 交易代码)
    2. Left/right use different time-window labels
    3. Left/right use different std-dev metric families
    """
    warnings: list[dict[str, Any]] = []
    if "=" not in formula:
        return warnings

    left, right = formula.split("=", 1)
    left, right = left.strip(), right.strip()

    left_codes = [kw for kw in _CODE_FIELD_KEYWORDS if kw in left]
    right_codes = [kw for kw in _CODE_FIELD_KEYWORDS if kw in right]
    if left_codes and right_codes and set(left_codes) != set(right_codes):
        warnings.append({
            "rule_no": rule_no,
            "rule_sheet": rule_sheet,
            "warning_type": "code_field_mismatch",
            "message": (
                f"公式左侧代码字段 {left_codes} 与右侧代码字段 {right_codes} 不同，"
                "等值比对可能产生误报"
            ),
        })

    left_windows = [kw for kw in _TIME_WINDOW_KEYWORDS if kw in left]
    right_windows = [kw for kw in _TIME_WINDOW_KEYWORDS if kw in right]
    if left_windows and right_windows and set(left_windows) != set(right_windows):
        warnings.append({
            "rule_no": rule_no,
            "rule_sheet": rule_sheet,
            "warning_type": "time_window_mismatch",
            "message": (
                f"公式左侧时间窗口 {left_windows} 与右侧时间窗口 {right_windows} 不同，"
                "等值比对无业务意义"
            ),
        })

    left_metrics = [kw for kw in _STD_METRIC_KEYWORDS if kw in left]
    right_metrics = [kw for kw in _STD_METRIC_KEYWORDS if kw in right]
    if left_metrics and right_metrics and set(left_metrics) != set(right_metrics):
        warnings.append({
            "rule_no": rule_no,
            "rule_sheet": rule_sheet,
            "warning_type": "metric_mismatch",
            "message": (
                f"公式左侧指标 {left_metrics} 与右侧指标 {right_metrics} 不同，"
                "等值比对无业务意义"
            ),
        })

    return warnings


def semantic_block_message(warnings: list[dict[str, Any]]) -> str:
    """Format warnings into a single runtime message."""
    if not warnings:
        return ""
    parts = [str(item.get("message") or item.get("warning_type") or "") for item in warnings]
    return "规则配置错误（语义校验）: " + "；".join(p for p in parts if p)


def is_component_subset_equation(formula: str) -> tuple[bool, str]:
    """Detect A = A其中:B style subset equalities.

    Returns (is_subset, side_with_其中) where side is 'left' or 'right'.
    """
    if "=" not in formula:
        return False, ""
    left, right = formula.split("=", 1)
    left_has = "其中" in left
    right_has = "其中" in right
    if left_has == right_has:
        return False, ""
    return True, "left" if left_has else "right"
