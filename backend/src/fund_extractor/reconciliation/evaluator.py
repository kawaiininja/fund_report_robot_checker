"""Decimal evaluator for reconciliation formula ASTs."""

from decimal import Decimal, ROUND_HALF_UP, InvalidOperation
import re

from ..observability.errors import ErrorCode, ReconStatus
from ..ufa.store import UFAStore
from .formula_ast import BinaryOp, Equation, Expression, FieldRef, FormulaParseError, FunctionCall, Number
from .formula_cache import FormulaAstCache
from .formula_parser import FormulaParser
from .formula_semantics import (
    is_code_field_text,
    is_component_subset_equation,
    normalize_code_value,
)
from .models import ReconciliationResult


class FormulaEvaluationError(ValueError):
    """Raised for non-field runtime failures such as division by zero."""


class FormulaEvaluator:
    def __init__(
        self,
        tolerance: Decimal | str = Decimal("0.01"),
        ast_cache: FormulaAstCache | None = None,
    ):
        self.tolerance = Decimal(str(tolerance))
        self.ast_cache = ast_cache
        self.parser = ast_cache.parser if ast_cache is not None else FormulaParser()

    def evaluate_formula(self, formula: str, store: UFAStore) -> ReconciliationResult:
        if self.ast_cache is not None:
            cached = self.ast_cache.lookup(formula)
            if cached.error is not None:
                return ReconciliationResult(
                    formula=formula,
                    status="formula_parse_failed",
                    message=str(cached.error),
                )
            if cached.equation is not None:
                return self.evaluate_equation(cached.equation, store)

        try:
            equation = self.parser.parse(formula)
        except FormulaParseError as exc:
            return ReconciliationResult(
                formula=formula,
                status="formula_parse_failed",
                message=str(exc),
            )
        return self.evaluate_equation(equation, store)

    def evaluate_equation(self, equation: Equation, store: UFAStore) -> ReconciliationResult:
        code_result = self._try_code_string_equality(equation, store)
        if code_result is not None:
            return code_result

        missing: list[str] = []
        blank: list[str] = []
        try:
            left = self._eval(equation.left, store, missing, blank)
            right = self._eval(equation.right, store, missing, blank)
        except FormulaEvaluationError as exc:
            if str(exc) == ErrorCode.E_SUBTABLE_AMBIGUOUS.value:
                return ReconciliationResult(
                    formula=equation.source,
                    status=ReconStatus.SUB_TABLE_AMBIGUOUS.value,
                    missing_fields=self._dedupe(missing),
                    message=ErrorCode.E_SUBTABLE_AMBIGUOUS.value,
                )
            return ReconciliationResult(
                formula=equation.source,
                status="evaluation_failed",
                missing_fields=missing,
                message=str(exc),
            )

        if missing:
            return ReconciliationResult(
                formula=equation.source,
                status="field_missing",
                left_value=left,
                right_value=right,
                missing_fields=self._dedupe(missing),
            )

        # Blank ("—"/"") coerced to 0 on one side only → treat as extraction gap,
        # not a numeric mismatch (e.g. 股票公允价值本年度 blank while 股票投资有值).
        if blank and ((left == 0 and right != 0) or (right == 0 and left != 0)):
            return ReconciliationResult(
                formula=equation.source,
                status="field_missing",
                left_value=left,
                right_value=right,
                missing_fields=self._dedupe(blank),
                message="一侧字段为空（非数值零），按提取缺失处理",
            )

        diff = left - right
        status = "pass" if abs(diff) <= self.tolerance else "failed"
        if status == "failed":
            alt_left = self._try_31_fund_level_sum(equation.left, store, missing)
            if alt_left is not None:
                alt_diff = alt_left - right
                if abs(alt_diff) <= self.tolerance:
                    left = alt_left
                    diff = alt_diff
                    status = "pass"

        # 应付交易费用 = 其中：交易所市场 → component ⊆ total
        if status == "failed":
            is_subset, component_side = is_component_subset_equation(equation.source)
            if is_subset:
                component = left if component_side == "left" else right
                total = right if component_side == "left" else left
                if component >= 0 and total + self.tolerance >= component:
                    status = "pass"
                    diff = total - component
                    return ReconciliationResult(
                        formula=equation.source,
                        status=status,
                        left_value=left,
                        right_value=right,
                        diff_value=diff,
                        message="子集口径：含「其中」一侧不超过另一侧，视为通过",
                    )

        return ReconciliationResult(
            formula=equation.source,
            status=status,
            left_value=left,
            right_value=right,
            diff_value=diff,
        )

    def _try_code_string_equality(
        self,
        equation: Equation,
        store: UFAStore,
    ) -> ReconciliationResult | None:
        """Compare fund/share codes as strings so leading zeros are preserved."""
        if not isinstance(equation.left, FieldRef) or not isinstance(equation.right, FieldRef):
            return None
        left_token = equation.left.token
        right_token = equation.right.token
        if not (
            is_code_field_text(left_token)
            and is_code_field_text(right_token)
        ):
            return None

        missing: list[str] = []
        left_raw = store.get_raw_by_formula_token(left_token)
        right_raw = store.get_raw_by_formula_token(right_token)
        if left_raw is None or not str(left_raw).strip():
            missing.append(left_token)
        if right_raw is None or not str(right_raw).strip():
            missing.append(right_token)
        if missing:
            return ReconciliationResult(
                formula=equation.source,
                status="field_missing",
                left_value=normalize_code_value(left_raw),
                right_value=normalize_code_value(right_raw),
                missing_fields=self._dedupe(missing),
                message="代码字段缺失，按字符串比对跳过数值清洗",
            )

        left_s = normalize_code_value(left_raw)
        right_s = normalize_code_value(right_raw)
        status = "pass" if left_s == right_s else "failed"
        return ReconciliationResult(
            formula=equation.source,
            status=status,
            left_value=left_s,
            right_value=right_s,
            diff_value="" if status == "pass" else f"{left_s} ≠ {right_s}",
            message="代码字段按字符串等比对（保留前导零）",
        )

    def _is_table_extracted(self, token: str, store: UFAStore) -> bool:
        """Check if the table for a missing token was successfully extracted in the current run."""
        # Cross-period prefixed fields must not fall back to 0 when history is absent.
        cross_prefixes = (
            "去年报", "前年报", "中报", "一季报", "二季报", "三季报", "四季报",
            "去年年报", "前年年报", "4季度报", "3季度报", "2季度报", "1季度报",
        )
        if any(token.startswith(f"{prefix}_") for prefix in cross_prefixes):
            return False
        parts = token.split("_")
        if not parts:
            return False
        prefix = ""
        table_name = parts[0]
        if parts[0] in store.PREFIX_MAP.values() or parts[0] in store.PREFIX_MAP.keys():
            if len(parts) > 1:
                prefix = parts[0] + "_"
                table_name = parts[1]
            else:
                return False
        table_key = prefix + table_name
        for key in store._field_keys:
            if key.startswith(table_key + "_") or key == table_key:
                return True
        return False

    def _eval(
        self,
        expr: Expression,
        store: UFAStore,
        missing: list[str],
        blank: list[str] | None = None,
    ) -> Decimal:
        if blank is None:
            blank = []
        if isinstance(expr, Number):
            return expr.value
        if isinstance(expr, FieldRef):
            if store.has_sub_table_ambiguity(expr.token):
                missing.append(expr.token)
                raise FormulaEvaluationError(ErrorCode.E_SUBTABLE_AMBIGUOUS.value)
            value = store.get_by_formula_token(expr.token)
            if value is None:
                alias_token = self._subordinate_share_total_alias(expr.token)
                if alias_token is not None:
                    value = store.get_by_formula_token(alias_token)
            if value is None:
                if store.has_field(expr.token):
                    if store.is_blank_numeric_field(expr.token):
                        blank.append(expr.token)
                        return Decimal("0")
                    missing.append(expr.token)
                    return Decimal("0")
                if self._is_table_extracted(expr.token, store):
                    return Decimal("0")
                missing.append(expr.token)
                return Decimal("0")
            return value
        if isinstance(expr, BinaryOp):
            missing_before = len(missing)
            left = self._eval(expr.left, store, missing, blank)
            right = self._eval(expr.right, store, missing, blank)
            if expr.op == "+":
                return left + right
            if expr.op == "-":
                return left - right
            if expr.op == "/":
                if len(missing) > missing_before:
                    return Decimal("0")
                if right == 0:
                    raise FormulaEvaluationError("division by zero")
                return left / right
            raise FormulaEvaluationError(f"unsupported operator: {expr.op}")
        if isinstance(expr, FunctionCall):
            return self._eval_function(expr, store, missing, blank)
        raise FormulaEvaluationError(f"unsupported expression: {expr!r}")

    def _eval_function(
        self,
        expr: FunctionCall,
        store: UFAStore,
        missing: list[str],
        blank: list[str] | None = None,
    ) -> Decimal:
        if blank is None:
            blank = []
        name = expr.name.upper()
        if name == "ROUND":
            value = self._eval(expr.args[0], store, missing, blank)
            places = self._eval(expr.args[1], store, missing, blank)
            try:
                quant = Decimal("1").scaleb(-int(places))
                return value.quantize(quant, rounding=ROUND_HALF_UP)
            except (InvalidOperation, ValueError) as exc:
                raise FormulaEvaluationError("invalid ROUND precision") from exc

        if name == "SUM":
            return self._eval_sum(expr.args[0], store, missing, blank)

        if name == "MIN":
            values = [self._eval(arg, store, missing, blank) for arg in expr.args]
            return min(values)

        raise FormulaEvaluationError(f"unsupported function: {expr.name}")

    _FORMULA_SHARE_SUFFIX = re.compile(
        r"(?:本年度|上年度|前年度)（份额[一二三四五六]）$"
    )

    def _eval_sum(
        self,
        expr: Expression,
        store: UFAStore,
        missing: list[str],
        blank: list[str] | None = None,
    ) -> Decimal:
        if blank is None:
            blank = []
        if isinstance(expr, FieldRef):
            if store.has_sub_table_ambiguity(expr.token):
                missing.append(expr.token)
                raise FormulaEvaluationError(ErrorCode.E_SUBTABLE_AMBIGUOUS.value)

            exact = store.get_by_formula_token(expr.token)
            if exact is None:
                alias_token = self._subordinate_share_total_alias(expr.token)
                if alias_token is not None:
                    exact = store.get_by_formula_token(alias_token)
            if exact is not None:
                share_values = self._share_sibling_values(expr.token, store)
                if share_values:
                    return sum(share_values, Decimal("0"))
                return exact
            if store.has_field(expr.token):
                if store.is_blank_numeric_field(expr.token):
                    blank.append(expr.token)
                    return Decimal("0")
                missing.append(expr.token)
                return Decimal("0")

            prefix_values = [
                field.numeric_value
                for field in store.fields
                if field.numeric_value is not None
                and field.ufa.startswith(f"{expr.token}_")
                and not field.ufa.startswith(f"{expr.token}_sub")
                and field.sub_table is None
            ]
            if prefix_values:
                return sum(prefix_values, Decimal("0"))

            if self._is_table_extracted(expr.token, store):
                return Decimal("0")

            missing.append(expr.token)
            return Decimal("0")

        return self._eval(expr, store, missing, blank)

    @staticmethod
    def _subordinate_share_total_alias(token: str) -> str | None:
        """Single-share funds often omit 下属分级总额; fall back to 基金份额总额."""
        marker = "报告期末下属分级基金的份额总额"
        if marker not in token:
            return None
        return token.replace(marker, "报告期末基金份额总额", 1)

    def _try_31_fund_level_sum(
        self,
        expr: Expression,
        store: UFAStore,
        missing: list[str],
    ) -> Decimal | None:
        """When sum(3.1…_本年度（份额X）) fails on single share, retry all-share total."""
        if not isinstance(expr, FunctionCall) or expr.name.upper() != "SUM":
            return None
        inner = expr.args[0]
        if not isinstance(inner, FieldRef):
            return None
        if not self._FORMULA_SHARE_SUFFIX.search(inner.token):
            return None
        share_values = self._share_sibling_values(inner.token, store, allow_31_suffix=True)
        if len(share_values) <= 1:
            return None
        return sum(share_values, Decimal("0"))

    def _share_sibling_values(
        self,
        token: str,
        store: UFAStore,
        *,
        allow_31_suffix: bool = False,
    ) -> list[Decimal]:
        if not allow_31_suffix and self._FORMULA_SHARE_SUFFIX.search(token):
            return []

        values_by_ufa: dict[str, Decimal] = {}
        for candidate in {token, store.formula_alias(token)}:
            share_match = re.search(r"（份额[一二三四五六]）", candidate)
            if not share_match:
                continue

            prefix = candidate[:share_match.start()]
            suffix = candidate[share_match.end():]
            for field in store.fields:
                if field.numeric_value is None:
                    continue
                if field.ufa.startswith(f"{prefix}（份额") and field.ufa.endswith(suffix):
                    values_by_ufa[field.ufa] = field.numeric_value

        values = list(values_by_ufa.values())
        return values if len(values) > 1 else []

    def _dedupe(self, values: list[str]) -> list[str]:
        result: list[str] = []
        for value in values:
            if value not in result:
                result.append(value)
        return result

