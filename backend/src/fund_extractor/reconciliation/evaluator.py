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


# Blank ("-"/"—"/空) used as divisor — disclosure N/A, not a numeric zero.
_DISCLOSURE_BLANK_DIVISOR = "disclosure blank as divisor"


class FormulaEvaluator:
    # Keep in sync with ReconciliationEngine.CROSS_PERIOD_PREFIXES / PREFIX_ALIASES
    # and UFAStore.PREFIX_MAP. Used to detect cross-period formulas and to avoid
    # treating historical absence as a current-table hit.
    _CROSS_PERIOD_PREFIXES = (
        "去年报",
        "前年报",
        "中报",
        "一季报",
        "二季报",
        "三季报",
        "四季报",
        "去年年报",
        "前年年报",
        "4季度报",
        "3季度报",
        "2季度报",
        "1季度报",
    )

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
        placeholder: list[str] = []
        try:
            left = self._eval(equation.left, store, missing, blank, placeholder)
            right = self._eval(equation.right, store, missing, blank, placeholder)
        except FormulaEvaluationError as exc:
            msg = str(exc)
            if msg == ErrorCode.E_SUBTABLE_AMBIGUOUS.value:
                return ReconciliationResult(
                    formula=equation.source,
                    status=ReconStatus.SUB_TABLE_AMBIGUOUS.value,
                    missing_fields=self._dedupe(missing),
                    message=ErrorCode.E_SUBTABLE_AMBIGUOUS.value,
                )
            # R1: blank ("-") as divisor → skipped (not evaluation_failed).
            if msg == _DISCLOSURE_BLANK_DIVISOR:
                return ReconciliationResult(
                    formula=equation.source,
                    status=ReconStatus.SKIPPED.value,
                    missing_fields=self._dedupe(missing),
                    placeholder_fields=self._dedupe(placeholder),
                    message="披露空值（-）作除数，不适用勾稽",
                )
            return ReconciliationResult(
                formula=equation.source,
                status="evaluation_failed",
                missing_fields=missing,
                placeholder_fields=self._dedupe(placeholder),
                message=msg,
            )

        if missing:
            return ReconciliationResult(
                formula=equation.source,
                status="field_missing",
                left_value=left,
                right_value=right,
                missing_fields=self._dedupe(missing),
                placeholder_fields=self._dedupe(placeholder),
            )

        # Blank ("—"/"") coerced to 0. Scheme A′:
        # - N/A-window blanks (滚动窗 / 上年度) with guards → skipped
        # - Cross-period one-sided blank → skipped (existing)
        # - Other current-period one-sided blank → field_missing
        if blank:
            na_skip = self._try_skip_na_window_blanks(
                equation.source, left, right, blank, store, placeholder
            )
            if na_skip is not None:
                return na_skip
            if (left == 0 and right != 0) or (right == 0 and left != 0):
                if self._formula_has_cross_period_ref(equation.source):
                    return ReconciliationResult(
                        formula=equation.source,
                        status=ReconStatus.SKIPPED.value,
                        left_value=left,
                        right_value=right,
                        placeholder_fields=self._dedupe(placeholder),
                        message="跨期一侧为披露空值（-），不适用等值比对",
                    )
                return ReconciliationResult(
                    formula=equation.source,
                    status="field_missing",
                    left_value=left,
                    right_value=right,
                    missing_fields=self._dedupe(blank),
                    placeholder_fields=self._dedupe(placeholder),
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
                        placeholder_fields=self._dedupe(placeholder),
                    )

        return ReconciliationResult(
            formula=equation.source,
            status=status,
            left_value=left,
            right_value=right,
            diff_value=diff,
            placeholder_fields=self._dedupe(placeholder),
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

    _SHARE_IN_TABLE_RE = re.compile(r"[（(]份额[一二三四五六][）)]")
    _SHARE_LABEL_RE = re.compile(r"（份额([一二三四五六])）")

    # Keep in sync with ReconciliationEngine._ROLLING_WINDOW_KEYWORDS.
    _ROLLING_WINDOW_KEYWORDS = (
        "过去一个月",
        "过去三个月",
        "过去六个月",
        "过去一年",
        "过去三年",
        "过去五年",
    )
    # Balance-sheet date columns — not N/A-window for R2.
    _PRIOR_YEAR_END_RE = re.compile(r"(上年度末|前年度末|上年末)")
    # 上年度 / 前年度 not followed by 末 (period column, not 上年度末).
    _PRIOR_YEAR_COL_RE = re.compile(r"(上年度|前年度)(?!末)")

    _BEGINNING_SHARES_MARKERS = ("本报告期期初基金份额总额",)

    @classmethod
    def _formula_has_cross_period_ref(cls, formula: str) -> bool:
        """True when the formula references another report via a period prefix."""
        return any(f"{prefix}_" in formula for prefix in cls._CROSS_PERIOD_PREFIXES)

    @classmethod
    def _is_rolling_window_token(cls, token: str) -> bool:
        return any(kw in token for kw in cls._ROLLING_WINDOW_KEYWORDS)

    @classmethod
    def _is_prior_year_token(cls, token: str) -> bool:
        if not cls._PRIOR_YEAR_COL_RE.search(token):
            return False
        # Pure 上年度末-only tokens are stock dates, not prior-year flow columns.
        if cls._PRIOR_YEAR_END_RE.search(token) and not cls._PRIOR_YEAR_COL_RE.search(
            cls._PRIOR_YEAR_END_RE.sub("", token)
        ):
            return False
        return True

    @classmethod
    def _is_na_window_token(cls, token: str) -> bool:
        return cls._is_rolling_window_token(token) or cls._is_prior_year_token(token)

    @classmethod
    def _share_label(cls, token: str) -> str | None:
        match = cls._SHARE_LABEL_RE.search(token)
        return f"份额{match.group(1)}" if match else None

    def _share_beginning_shares_blank(self, share: str, store: UFAStore) -> bool:
        """True when 本报告期期初基金份额总额 for this share is disclosed as blank."""
        marker_share = f"（{share}）"
        for field in store.fields:
            if marker_share not in field.ufa:
                continue
            if not any(m in field.ufa for m in self._BEGINNING_SHARES_MARKERS):
                continue
            return store.is_blank_numeric_field(field.ufa)
        return False

    def _share_has_current_nonblank(self, share: str, store: UFAStore) -> bool:
        """True when the share has any non-blank current-period numeric field."""
        marker_share = f"（{share}）"
        current_markers = ("本年度", "本期", "本期末", "自基金合同生效起至今")
        for field in store.fields:
            if marker_share not in field.ufa:
                continue
            if not any(m in field.ufa for m in current_markers):
                continue
            if field.numeric_value is not None:
                return True
            if store.has_field(field.ufa) and not store.is_blank_numeric_field(field.ufa):
                return True
        return False

    def _blank_is_disclosure_na(self, token: str, store: UFAStore) -> bool:
        """Guard: N/A-window blank is disclosure skip-worthy (not bare word match)."""
        if self._is_rolling_window_token(token):
            share = self._share_label(token)
            if share is None:
                return True
            return self._share_has_current_nonblank(share, store)
        if self._is_prior_year_token(token):
            share = self._share_label(token)
            if share is None:
                return False
            # New-share heuristic: beginning shares also disclosed as "-".
            return self._share_beginning_shares_blank(share, store)
        return False

    def _try_skip_na_window_blanks(
        self,
        formula: str,
        left: Decimal,
        right: Decimal,
        blank: list[str],
        store: UFAStore,
        placeholder: list[str],
    ) -> ReconciliationResult | None:
        """R2/R5: skip when blank tokens are disclosure N/A windows."""
        na_tokens = [t for t in blank if self._is_na_window_token(t)]
        if not na_tokens:
            return None

        both_zero = left == 0 and right == 0
        one_sided = (left == 0 and right != 0) or (right == 0 and left != 0)

        # R5: bilateral blank on N/A-window tokens → skipped (avoid 0=0 pass).
        if both_zero:
            return ReconciliationResult(
                formula=formula,
                status=ReconStatus.SKIPPED.value,
                left_value=left,
                right_value=right,
                placeholder_fields=self._dedupe(placeholder),
                message="披露空值（-）窗口双侧为空，不适用等值比对",
            )

        if one_sided and any(self._blank_is_disclosure_na(t, store) for t in na_tokens):
            return ReconciliationResult(
                formula=formula,
                status=ReconStatus.SKIPPED.value,
                left_value=left,
                right_value=right,
                placeholder_fields=self._dedupe(placeholder),
                message="披露空值（-）窗口不适用等值比对",
            )
        return None

    def _is_table_extracted(self, token: str, store: UFAStore) -> bool:
        """Check if the table for a missing token was successfully extracted in the current run."""
        # Cross-period prefixed fields must not fall back to 0 when history is absent.
        if any(token.startswith(f"{prefix}_") for prefix in self._CROSS_PERIOD_PREFIXES):
            return False
        parts = token.split("_")
        if not parts:
            return False
        table_name = parts[0]
        if parts[0] in store.PREFIX_MAP.values() or parts[0] in store.PREFIX_MAP.keys():
            if len(parts) > 1:
                table_name = parts[1]
            else:
                return False
        for candidate in self._table_name_lookup_candidates(table_name):
            for key in store._field_keys:
                if key.startswith(candidate + "_") or key == candidate:
                    return True
        return False

    def _table_name_lookup_candidates(self, table_name: str) -> list[str]:
        """Share-stripped + annual→midyear/quarter chapter variants of a table head."""
        from fund_extractor.utils.chapter_mapping import ANNUAL_TO_SEMI, ANNUAL_TO_QUARTERLY

        bases = [table_name]
        stripped = self._SHARE_IN_TABLE_RE.sub("", table_name).strip()
        if stripped and stripped not in bases:
            bases.append(stripped)
        out: list[str] = []
        seen: set[str] = set()
        for base in bases:
            for candidate in (base,):
                if candidate and candidate not in seen:
                    seen.add(candidate)
                    out.append(candidate)
            for mapping in (ANNUAL_TO_SEMI, ANNUAL_TO_QUARTERLY):
                for annual_prefix, target_prefix in mapping.items():
                    if base.startswith(annual_prefix):
                        remapped = target_prefix + base[len(annual_prefix) :]
                        if remapped and remapped not in seen:
                            seen.add(remapped)
                            out.append(remapped)
                        break
        return out

    def _eval(
        self,
        expr: Expression,
        store: UFAStore,
        missing: list[str],
        blank: list[str] | None = None,
        placeholder: list[str] | None = None,
    ) -> Decimal:
        if blank is None:
            blank = []
        if placeholder is None:
            placeholder = []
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
                    placeholder.append(expr.token)
                    return Decimal("0")
                missing.append(expr.token)
                return Decimal("0")
            return value
        if isinstance(expr, BinaryOp):
            missing_before = len(missing)
            left = self._eval(expr.left, store, missing, blank, placeholder)
            blank_before_right = len(blank)
            right = self._eval(expr.right, store, missing, blank, placeholder)
            if expr.op == "+":
                return left + right
            if expr.op == "-":
                return left - right
            if expr.op == "/":
                if len(missing) > missing_before:
                    return Decimal("0")
                if right == 0:
                    # R1: blank disclosure ("-") as divisor → skip at equation level.
                    # Placeholder / true numeric 0 still raise division by zero (R4).
                    if len(blank) > blank_before_right:
                        raise FormulaEvaluationError(_DISCLOSURE_BLANK_DIVISOR)
                    raise FormulaEvaluationError("division by zero")
                return left / right
            raise FormulaEvaluationError(f"unsupported operator: {expr.op}")
        if isinstance(expr, FunctionCall):
            return self._eval_function(expr, store, missing, blank, placeholder)
        raise FormulaEvaluationError(f"unsupported expression: {expr!r}")

    def _eval_function(
        self,
        expr: FunctionCall,
        store: UFAStore,
        missing: list[str],
        blank: list[str] | None = None,
        placeholder: list[str] | None = None,
    ) -> Decimal:
        if blank is None:
            blank = []
        if placeholder is None:
            placeholder = []
        name = expr.name.upper()
        if name == "ROUND":
            value = self._eval(expr.args[0], store, missing, blank, placeholder)
            places = self._eval(expr.args[1], store, missing, blank, placeholder)
            try:
                quant = Decimal("1").scaleb(-int(places))
                return value.quantize(quant, rounding=ROUND_HALF_UP)
            except (InvalidOperation, ValueError) as exc:
                raise FormulaEvaluationError("invalid ROUND precision") from exc

        if name == "SUM":
            # 单参数：保留"自动兄弟份额求和"语义（_eval_sum 内部按份额前缀聚合所有兄弟字段）。
            # 多参数：用户显式列出求和项，逐项精确求值后相加；不再走兄弟求和，避免重复计数。
            if len(expr.args) == 1:
                return self._eval_sum(expr.args[0], store, missing, blank, placeholder)
            return sum(
                (self._eval(arg, store, missing, blank, placeholder) for arg in expr.args),
                Decimal("0"),
            )

        if name == "MIN":
            values = [self._eval(arg, store, missing, blank, placeholder) for arg in expr.args]
            return min(values)

        if name == "NZ":
            # 缺失按 0：参数引用的字段/表不存在时计 0 且不记入 missing
            # （可选组成部分场景，如 UFA-271 的港股通合计——无港股通投资的
            # 基金没有该表，不应判 field_missing 跳过整条规则）。
            # 仅吞掉本参数产生的缺失；公式其他位置的缺失仍正常上报。
            nz_missing: list[str] = []
            nz_blank: list[str] = []
            return self._eval(expr.args[0], store, nz_missing, nz_blank, placeholder)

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
        placeholder: list[str] | None = None,
    ) -> Decimal:
        if blank is None:
            blank = []
        if placeholder is None:
            placeholder = []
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
                placeholder.append(expr.token)
                return Decimal("0")

            missing.append(expr.token)
            return Decimal("0")

        return self._eval(expr, store, missing, blank, placeholder)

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

    # 期间前缀（去年报_/中报_/四季报_/4季度报_…）：_with_self_period_aliases 会把
    # 当前侧字段同时挂上 canonical（4季度报_）与 alias（四季报_）两份前缀别名。
    # _share_sibling_values 按 field.ufa 原样聚合会把这两份别名各计一次（季报双计），
    # 故先剥离期间前缀得到规范 key 再去重；同一逻辑份额字段多份别名只保留一份数值。
    _PERIOD_PREFIX_RE = re.compile(
        r"^(?:去年报|前年报|中报|一季报|二季报|三季报|四季报|"
        r"去年年报|前年年报|4季度报|3季度报|2季度报|1季度报)_"
    )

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
                    # 剥离期间前缀后再去重：canonical/alias 双前缀别名与无前缀原字段
                    # 指向同一逻辑份额字段，应合并为一份数值，避免季报双计。
                    key = self._PERIOD_PREFIX_RE.sub("", field.ufa, count=1)
                    values_by_ufa[key] = field.numeric_value

        values = list(values_by_ufa.values())
        return values if len(values) > 1 else []

    def _dedupe(self, values: list[str]) -> list[str]:
        result: list[str] = []
        for value in values:
            if value not in result:
                result.append(value)
        return result

