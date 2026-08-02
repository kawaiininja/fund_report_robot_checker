"""Non-blocking / runtime formula semantic checks for reconciliation rules.

Detects common Excel misconfigurations that produce systematic false positives
when evaluated as Decimal equality.
"""

from __future__ import annotations

import re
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

_NON_PRIMARY_SHARE_RE = re.compile(r"（份额[二三四五六]）")
_TRADING_CODE_KEYWORDS = frozenset({"交易代码", "下属分级基金的交易代码"})
_MAIN_CODE_COMPATIBLE_KEYWORDS = _TRADING_CODE_KEYWORDS | {"基金主代码"}


def _is_main_code_vs_primary_trading_code(
    left: str,
    right: str,
    left_codes: list[str],
    right_codes: list[str],
) -> bool:
    """True when the mismatch is 基金主代码 ↔ 主份额交易代码 — a meaningful invariant.

    基金主代码本质上就是主份额（份额一）的交易代码，跨字段等值比对有业务意义
    （UFA-555/557/559/561）。交易代码一侧指向份额二~六时与主代码必然不等，
    仍属配置错误，不放行。
    """
    if not (set(left_codes) | set(right_codes)) <= _MAIN_CODE_COMPATIBLE_KEYWORDS:
        return False
    all_codes = left_codes + right_codes
    if "基金主代码" not in all_codes or not any(c in _TRADING_CODE_KEYWORDS for c in all_codes):
        return False
    for side, codes in ((left, left_codes), (right, right_codes)):
        if any(c in _TRADING_CODE_KEYWORDS for c in codes) and _NON_PRIMARY_SHARE_RE.search(side):
            return False
    return True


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
    "过去一个月",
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
# Std-dev labels are checked first; return labels ignore tokens already claimed
# by their “…标准差” form (e.g. 业绩比较基准收益率标准差 must not also count as 收益率).
_STD_METRIC_KEYWORDS = (
    "业绩比较基准收益率标准差",
    "份额净值增长率标准差",
    "累计净值增长率标准差",
)

_RETURN_METRIC_KEYWORDS = (
    "业绩比较基准收益率",
    "份额净值增长率",
    "累计净值增长率",
)


def _extract_metric_labels(text: str) -> list[str]:
    """Return distinct metric labels on one formula side (std preferred over return)."""
    labels: list[str] = []
    for kw in _STD_METRIC_KEYWORDS:
        if kw in text:
            labels.append(kw)
    claimed = set(labels)
    for kw in _RETURN_METRIC_KEYWORDS:
        if f"{kw}标准差" in text:
            continue
        if kw in text and kw not in claimed:
            labels.append(kw)
    return labels

# Comparing different share classes (份额一 vs 份额二) is a semantic error,
# except:
# - intentional 基金主代码 ↔ 主份额交易代码 invariants
# - same field path across share columns (e.g. 报告期末基金份额总额 份额一=份额二)
_SHARE_CLASS_RE = re.compile(r"（份额[一二三四五六]）")


def _strip_share_markers(text: str) -> str:
    """Remove share-class tokens so fund-total column consistency can be compared."""
    return _SHARE_CLASS_RE.sub("", text).replace("__", "_").rstrip("_")


def _same_field_path_ignoring_share(left: str, right: str) -> bool:
    """True when left/right differ only by share-class markers (UFA-250/256)."""
    return _strip_share_markers(left) == _strip_share_markers(right)


def _is_return_diff_equation(left: str, right: str) -> bool:
    """豁免"业绩表现差额 = 份额净值增长率 - 业绩比较基准收益率"钩稽模式。

    左侧是收益率/标准差之差（A - B），右侧字段名含"业绩表现差额"或
    "业绩表现标准差差额"。这类规则是基金报告"超额收益"的标准钩稽，
    左右指标表面不同但业务上一致，不应判为 metric_mismatch。
    """
    if "业绩表现差额" not in right and "业绩表现标准差差额" not in right:
        return False
    if "-" not in left:
        return False
    has_fund_metric = any(kw in left for kw in ("份额净值增长率", "累计净值增长率"))
    has_bench_metric = "业绩比较基准收益率" in left
    return has_fund_metric and has_bench_metric


def _is_total_vs_subordinate_sum(left: str, right: str) -> bool:
    """豁免"父级总额 = SUM(子级份额)"钩稽模式。

    例：左 `..._报告期末基金份额总额_（份额一）`，
        右 `SUM(..._报告期末下属分级基金的份额总额_（份额一）, ..._报告期末下属分级基金的份额总额_（份额二）)`。
    左侧 stem 等于右侧 SUM 参数 stem 去掉"下属分级"的形式，且 SUM 内所有参数
    strip 份额标记后指向同一字段。此类规则左右份额数量本就不同，属合法钩稽。
    """
    right_stripped = right.strip()
    if not right_stripped.upper().startswith("SUM(") or not right_stripped.endswith(")"):
        return False
    inner = right_stripped[right_stripped.find("(") + 1:-1]
    parts = [p.strip() for p in inner.split(",") if p.strip()]
    if not parts:
        return False
    stems = {_strip_share_markers(p) for p in parts}
    if len(stems) != 1:
        return False
    subordinate_stem = next(iter(stems))
    left_stem = _strip_share_markers(left)
    # 子级 "..._下属分级基金的份额总额" 对应 父级 "..._基金份额总额"
    return left_stem == subordinate_stem.replace("下属分级基金的", "基金")


def validate_formula_semantics(
    formula: str,
    rule_no: str = "",
    rule_sheet: str = "",
) -> list[dict[str, Any]]:
    """Return semantic warnings for a reconciliation formula.

    Checks:
    1. Left/right compare different code field types (主代码 vs 交易代码)
    2. Left/right use different time-window labels
    3. Left/right use different metric families (收益率 vs 标准差, or
       distinct std-dev families)
    4. Left/right reference different share classes (份额一 vs 份额二),
       unless they are the same field path (column-consistency) or the
       main-code ↔ primary trading-code invariant
    """
    warnings: list[dict[str, Any]] = []
    if "=" not in formula:
        return warnings

    left, right = formula.split("=", 1)
    left, right = left.strip(), right.strip()

    left_codes = [kw for kw in _CODE_FIELD_KEYWORDS if kw in left]
    right_codes = [kw for kw in _CODE_FIELD_KEYWORDS if kw in right]
    if left_codes and right_codes and set(left_codes) != set(right_codes):
        if not _is_main_code_vs_primary_trading_code(left, right, left_codes, right_codes):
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
    # 含除法的公式是比率推导（如 (1+本期累计)/(1+上期累计)-1 = 过去六个月 的
    # 复利连续性勾稽），两侧窗口不同正是其业务含义，不做窗口一致性校验。
    is_ratio_equation = "/" in formula
    if not is_ratio_equation and left_windows and right_windows and set(left_windows) != set(right_windows):
        warnings.append({
            "rule_no": rule_no,
            "rule_sheet": rule_sheet,
            "warning_type": "time_window_mismatch",
            "message": (
                f"公式左侧时间窗口 {left_windows} 与右侧时间窗口 {right_windows} 不同，"
                "等值比对无业务意义"
            ),
        })

    left_metrics = _extract_metric_labels(left)
    right_metrics = _extract_metric_labels(right)
    if (
        left_metrics
        and right_metrics
        and set(left_metrics) != set(right_metrics)
        and not _is_return_diff_equation(left, right)
    ):
        warnings.append({
            "rule_no": rule_no,
            "rule_sheet": rule_sheet,
            "warning_type": "metric_mismatch",
            "message": (
                f"公式左侧指标 {left_metrics} 与右侧指标 {right_metrics} 不同，"
                "等值比对无业务意义"
            ),
        })

    left_shares = _SHARE_CLASS_RE.findall(left)
    right_shares = _SHARE_CLASS_RE.findall(right)
    if left_shares and right_shares and set(left_shares) != set(right_shares):
        # Exempt: 主代码 ≡ 主份额交易代码; same field across share columns (UFA-250/256).
        if (
            not _is_main_code_vs_primary_trading_code(
                left, right, left_codes, right_codes
            )
            and not _same_field_path_ignoring_share(left, right)
            and not _is_total_vs_subordinate_sum(left, right)
        ):
            warnings.append({
                "rule_no": rule_no,
                "rule_sheet": rule_sheet,
                "warning_type": "share_class_mismatch",
                "message": (
                    f"公式左侧份额 {sorted(set(left_shares))} 与右侧份额 "
                    f"{sorted(set(right_shares))} 不同，等值比对无业务意义"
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
