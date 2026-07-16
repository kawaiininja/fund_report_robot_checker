"""Phase 6D orchestration for reconciliation runs."""

import logging
from datetime import date
from decimal import Decimal
from pathlib import Path
from collections.abc import Iterable
from typing import Protocol, runtime_checkable
import re

from ..config.fund_registry import FundRegistry
from ..config.reconciliation_rules import ReconciliationRules
from ..observability.errors import ErrorCode, ReconStatus
from ..output.sqlite_sink import SQLiteSink
from ..ufa.store import UFAStore
from .data_loader import ExtractionRunMeta, SQLiteReconciliationDataLoader
from .evaluator import FormulaEvaluator
from .formula_ast import BinaryOp, FieldRef, FunctionCall, Number
from .formula_cache import FormulaAstCache
from .formula_parser import FormulaParseError, FormulaParser
from .formula_semantics import semantic_block_message, validate_formula_semantics
from .models import ReconciliationResult, ReconciliationRule, ReconciliationSummary

logger = logging.getLogger(__name__)


@runtime_checkable
class DataLoader(Protocol):
    """Protocol for data loaders (SQLite, PostgreSQL, or custom)."""

    def load_run_meta(self, run_id: str) -> ExtractionRunMeta: ...
    def load_store(self, run_id: str, prefix: str | None = None) -> UFAStore: ...
    def find_latest_run(
        self, fund_code: str, report_type: str, period: str | None = None,
    ) -> ExtractionRunMeta | None: ...
    def load_combined_store(
        self, current_run_id: str, prefixed_run_ids: dict[str, str],
    ) -> UFAStore: ...
    def resolve_cross_period_runs(
        self, current_meta: ExtractionRunMeta, prefixes: set[str],
    ) -> dict[str, ExtractionRunMeta]: ...


@runtime_checkable
class ReconciliationSink(Protocol):
    """Protocol for reconciliation result sinks (SQLite, PostgreSQL, or custom)."""

    def ensure_schema(self) -> None: ...
    def begin_reconciliation_run(self, extract_run_id: str, scope: str = "current") -> str: ...
    def write_reconciliation_results(
        self, recon_run_id: str, results: list[ReconciliationResult],
        rule_meta: list[dict] | None = None,
    ) -> None: ...
    def finish_reconciliation_run(self, recon_run_id: str, status: str, summary: dict) -> None: ...
    def close(self) -> None: ...


class ReconciliationEngine:
    """Coordinate loading extracted data, evaluating rules, and persisting results."""

    # Canonical prefixes used when loading historical runs into the store.
    CROSS_PERIOD_PREFIXES = (
        "去年年报",
        "前年年报",
        "中报",
        "4季度报",
        "3季度报",
        "2季度报",
        "1季度报",
    )
    # Formula aliases that also mark a field as cross-period (see UFAStore.PREFIX_MAP).
    CROSS_PERIOD_PREFIX_ALIASES = {
        "去年报": "去年年报",
        "前年报": "前年年报",
        "四季报": "4季度报",
        "三季报": "3季度报",
        "二季报": "2季度报",
        "一季报": "1季度报",
    }

    def __init__(
        self,
        db_path: Path | None = None,
        *,
        tolerance: Decimal | str = Decimal("0.01"),
        data_loader: DataLoader | None = None,
        sink: ReconciliationSink | None = None,
        evaluator: FormulaEvaluator | None = None,
    ):
        if data_loader is None and db_path is not None:
            data_loader = SQLiteReconciliationDataLoader(db_path)
        if sink is None and db_path is not None:
            sink = SQLiteSink(db_path)
        if data_loader is None or sink is None:
            raise ValueError(
                "Either db_path or both data_loader and sink must be provided"
            )
        self.db_path = Path(db_path) if db_path else None
        self.data_loader = data_loader
        self.sink = sink
        self.evaluator = evaluator or FormulaEvaluator(tolerance=tolerance)
        self.parser = self.evaluator.parser if isinstance(self.evaluator, FormulaEvaluator) else FormulaParser()
        self._ast_cache: FormulaAstCache | None = None

    # Closed-end / non-share-class products: do not infer phantom 份额二…六
    # from duplicated note tables (e.g. REIT 7.4.7.8 template expansion).
    CLOSED_END_FUND_TYPES = frozenset({
        "REITS基金",
        "REITs基金",
        "REIT",
        "封闭式基金",
    })

    def reconcile_run(
        self,
        extract_run_id: str,
        rules: Iterable[ReconciliationRule],
        scope: str = "current",
        fund_type: str = "",
        is_new_fund: bool = False,
        fund_registry: FundRegistry | None = None,
        ast_cache: FormulaAstCache | None = None,
        disabled_rule_codes: Iterable[str] | None = None,
    ) -> ReconciliationSummary:
        self.sink.ensure_schema()
        meta = self.data_loader.load_run_meta(extract_run_id)
        disabled = set(disabled_rule_codes or [])
        resolved_fund_type = fund_type
        if not resolved_fund_type and fund_registry is not None:
            fund = fund_registry.get_fund(meta.fund_code)
            if fund is not None and getattr(fund, "fund_type", None):
                resolved_fund_type = fund.fund_type or ""
        rule_list = [
            rule for rule in rules
            if rule.is_applicable(
                meta.fund_code,
                fund_type=resolved_fund_type,
                is_new_fund=is_new_fund,
            )
            and f"UFA-{rule.rule_no}" not in disabled
            and str(rule.rule_no) not in disabled
        ]
        evaluator = self._evaluator_for_run(ast_cache)
        current_store = self.data_loader.load_store(extract_run_id)
        history_runs = {}
        if scope in {"cross", "all"}:
            prefixes = self._extract_cross_period_prefixes(rule.formula for rule in rule_list)
            history_runs = self.data_loader.resolve_cross_period_runs(meta, prefixes)
            prefixed_run_ids = {
                prefix: history.run_id
                for prefix, history in history_runs.items()
            }
            store = self.data_loader.load_combined_store(extract_run_id, prefixed_run_ids)
        else:
            store = current_store

        establish_date = self._resolve_establish_date(meta, fund_registry)
        rule_list, skipped_new_fund_rules, skipped_missing_history = self._filter_rules_for_context(
            rules=rule_list,
            scope=scope,
            current_store=current_store,
            available_prefixes=set(history_runs),
            meta=meta,
            establish_date=establish_date,
            fund_type=resolved_fund_type,
            is_new_fund=is_new_fund,
        )

        recon_run_id = self.sink.begin_reconciliation_run(extract_run_id, scope=scope)
        results: list[ReconciliationResult] = []
        rule_meta: list[dict] = []

        for rule in skipped_new_fund_rules:
            results.append(ReconciliationResult(
                formula=rule.formula,
                status=ReconStatus.SKIPPED.value,
                message="新基金豁免跨期对比",
            ))
            rule_meta.append({
                "rule_sheet": rule.rule_sheet,
                "rule_no": rule.rule_no,
            })

        for rule, reason in skipped_missing_history:
            results.append(ReconciliationResult(
                formula=rule.formula,
                status=ReconStatus.SKIPPED.value,
                message=reason,
            ))
            rule_meta.append({
                "rule_sheet": rule.rule_sheet,
                "rule_no": rule.rule_no,
            })

        if skipped_missing_history:
            logger.info(
                "[Reconcile] scope=%s: %d rules skipped (historical report missing), "
                "%d rules skipped (new fund), %d rules active",
                scope, len(skipped_missing_history),
                len(skipped_new_fund_rules), len(rule_list),
            )

        for rule in rule_list:
            if rule.is_critical_101_skip():
                results.append(ReconciliationResult(
                    formula=rule.formula,
                    status=ReconStatus.SKIPPED.value,
                    message=ErrorCode.E_CRITICAL_SKIPPED.value,
                ))
                rule_meta.append({
                    "rule_sheet": rule.rule_sheet,
                    "rule_no": rule.rule_no,
                })
                continue

            semantic_warnings = validate_formula_semantics(
                rule.formula,
                rule_no=str(rule.rule_no),
                rule_sheet=rule.rule_sheet or "",
            )
            if semantic_warnings:
                results.append(ReconciliationResult(
                    formula=rule.formula,
                    status="formula_parse_failed",
                    message=semantic_block_message(semantic_warnings),
                ))
                rule_meta.append({
                    "rule_sheet": rule.rule_sheet,
                    "rule_no": rule.rule_no,
                })
                continue

            result = evaluator.evaluate_formula(rule.formula, store)
            results.append(result)
            rule_meta.append({
                "rule_sheet": rule.rule_sheet,
                "rule_no": rule.rule_no,
            })

        if results:
            self.sink.write_reconciliation_results(recon_run_id, results, rule_meta=rule_meta)

        summary_counts = self._summarize(results)
        final_status = self._final_status(summary_counts)
        self.sink.finish_reconciliation_run(recon_run_id, final_status, summary_counts)

        return ReconciliationSummary(
            recon_run_id=recon_run_id,
            extract_run_id=extract_run_id,
            rules_total=summary_counts["rules_total"],
            rules_passed=summary_counts["rules_passed"],
            rules_failed=summary_counts["rules_failed"],
            rules_skipped=summary_counts["rules_skipped"],
            status=final_status,
        )

    def reconcile_run_from_rules_dir(
        self,
        extract_run_id: str,
        rules_dir: Path,
        scope: str = "current",
        fund_type: str = "",
        is_new_fund: bool = False,
        disabled_rule_codes: Iterable[str] | None = None,
    ) -> ReconciliationSummary:
        rules = ReconciliationRules(Path(rules_dir))
        rules.load()
        registry = None
        fund_info_path = Path(rules_dir) / "基金信息表.xlsx"
        if fund_info_path.exists():
            registry = FundRegistry(Path(rules_dir))
            registry.load()

        resolved_fund_type = fund_type
        if not resolved_fund_type and registry is not None:
            meta = self.data_loader.load_run_meta(extract_run_id)
            fund = registry.get_fund(meta.fund_code)
            if fund is not None and fund.fund_type:
                resolved_fund_type = fund.fund_type

        rule_list = rules.get_rules(scope)
        ast_cache = FormulaAstCache(self.parser)
        formulas = [
            rule.formula
            for rule in rule_list
            if not rule.is_critical_101_skip()
        ]
        ast_cache.precompile(formulas)
        self._ast_cache = ast_cache

        return self.reconcile_run(
            extract_run_id=extract_run_id,
            rules=rule_list,
            scope=scope,
            fund_type=resolved_fund_type,
            is_new_fund=is_new_fund,
            fund_registry=registry,
            ast_cache=ast_cache,
            disabled_rule_codes=disabled_rule_codes,
        )

    def close(self) -> None:
        self.sink.close()

    def _evaluator_for_run(self, ast_cache: FormulaAstCache | None) -> FormulaEvaluator:
        if ast_cache is None:
            return self.evaluator
        return FormulaEvaluator(tolerance=self.evaluator.tolerance, ast_cache=ast_cache)

    @property
    def ast_cache(self) -> FormulaAstCache | None:
        return self._ast_cache

    def _summarize(self, results: list[ReconciliationResult]) -> dict:
        passed = sum(1 for result in results if result.status == "pass")
        failed = sum(
            1 for result in results
            if result.status in {"failed", "evaluation_failed", ReconStatus.SUB_TABLE_AMBIGUOUS.value}
        )
        skipped = sum(
            1 for result in results
            if result.status in {ReconStatus.SKIPPED.value, "field_missing", "formula_parse_failed"}
        )
        return {
            "rules_total": len(results),
            "rules_passed": passed,
            "rules_failed": failed,
            "rules_skipped": skipped,
        }

    def _final_status(self, summary: dict) -> str:
        if summary["rules_failed"] > 0:
            return "failed"
        if summary["rules_skipped"] > 0:
            return "partial"
        return "success"

    def _load_store_for_scope(
        self,
        extract_run_id: str,
        scope: str,
        meta,
        rules: list[ReconciliationRule],
    ):
        if scope not in {"cross", "all"}:
            return self.data_loader.load_store(extract_run_id)

        prefixes = self._extract_cross_period_prefixes(rule.formula for rule in rules)
        if not prefixes:
            return self.data_loader.load_store(extract_run_id)

        histories = self.data_loader.resolve_cross_period_runs(meta, prefixes)
        prefixed_run_ids = {prefix: history.run_id for prefix, history in histories.items()}
        return self.data_loader.load_combined_store(extract_run_id, prefixed_run_ids)

    def _canonical_cross_prefix(self, prefix: str) -> str | None:
        if prefix in self.CROSS_PERIOD_PREFIXES:
            return prefix
        return self.CROSS_PERIOD_PREFIX_ALIASES.get(prefix)

    def _all_cross_period_prefix_tokens(self) -> set[str]:
        return set(self.CROSS_PERIOD_PREFIXES) | set(self.CROSS_PERIOD_PREFIX_ALIASES)

    def _extract_cross_period_prefixes(self, formulas: Iterable[str]) -> set[str]:
        prefixes: set[str] = set()
        tokens = self._all_cross_period_prefix_tokens()
        for formula in formulas:
            for prefix in tokens:
                if re.search(rf"(^|[^\w]){re.escape(prefix)}_", formula):
                    canonical = self._canonical_cross_prefix(prefix)
                    if canonical:
                        prefixes.add(canonical)
        return prefixes

    def _filter_rules_for_context(
        self,
        rules: list[ReconciliationRule],
        scope: str,
        current_store: UFAStore,
        available_prefixes: set[str],
        meta: ExtractionRunMeta | None = None,
        establish_date: date | None = None,
        fund_type: str = "",
        is_new_fund: bool = False,
    ) -> tuple[list[ReconciliationRule], list[ReconciliationRule], list[tuple[ReconciliationRule, str]]]:
        """Filter rules applicable to the current context.

        Returns:
            (active_rules, skipped_new_fund, skipped_missing_history)
            where skipped_missing_history is a list of (rule, reason) tuples
            for rules skipped because referenced historical reports are absent.
        """
        actual_shares = self._actual_shares(current_store, fund_type=fund_type)
        current_tables = self._current_tables(current_store)

        result = []
        skipped_for_new_fund = []
        skipped_missing_history: list[tuple[ReconciliationRule, str]] = []
        routed_foreign_internal = 0
        for rule in rules:
            refs = self._formula_field_refs(rule.formula)
            if refs is None:
                result.append(rule)
                continue
            if actual_shares and self._references_absent_share(refs, actual_shares):
                continue
            needed_prefixes = self._cross_period_prefixes_in_refs(refs)
            if scope == "current":
                # Current-period runs must not evaluate cross-period formulas.
                if needed_prefixes:
                    continue
                # Skip rules that need note tables never extracted for this fund
                # (stock notes on bond funds, open-end tables on REITs, …).
                if self._references_missing_current_table(refs, current_tables):
                    continue
            elif scope in {"cross", "all"}:
                # 分流：仅引用单一历史前缀、无本期字段的公式（如 中报_A=中报_B）
                # 属于该历史报告的内部勾稽，不应出现在本期跨期结果里。
                if self._is_foreign_period_internal_rule(refs):
                    routed_foreign_internal += 1
                    continue
                # 跳过被标记为不适用跨期的规则（如 3.2.1 滚动窗口指标）
                if rule.skip_cross:
                    skipped_missing_history.append(
                        (rule, "不适用跨期比对（公式涉及滚动窗口指标，不同报告期计算窗口不同）")
                    )
                    continue
                if not needed_prefixes.issubset(available_prefixes):
                    missing = needed_prefixes - available_prefixes
                    reason = f"历史报告缺失，跳过跨期勾稽（缺失前缀: {', '.join(sorted(missing))}）"
                    if is_new_fund:
                        skipped_for_new_fund.append(rule)
                    else:
                        skipped_missing_history.append((rule, reason))
                    continue
                if self._references_missing_current_table(refs, current_tables):
                    continue
                if (
                    meta is not None
                    and establish_date is not None
                    and self._rule_references_before_establish(rule, establish_date, meta)
                ):
                    if is_new_fund:
                        skipped_for_new_fund.append(rule)
                    else:
                        skipped_missing_history.append(
                            (rule, "引用期间早于基金成立日期，跳过跨期勾稽")
                        )
                    continue
            result.append(rule)
        if routed_foreign_internal:
            logger.info(
                "[Reconcile] routed %d foreign-period-internal rules out of cross scope",
                routed_foreign_internal,
            )
        return result, skipped_for_new_fund, skipped_missing_history

    def _cross_period_prefixes_in_refs(self, refs: list[str]) -> set[str]:
        needed: set[str] = set()
        for prefix in self._field_ref_prefixes(refs):
            canonical = self._canonical_cross_prefix(prefix)
            if canonical:
                needed.add(canonical)
        return needed

    def _is_foreign_period_internal_rule(self, refs: list[str]) -> bool:
        """True when formula only compares fields inside one historical prefix.

        Example: ``中报_A = 中报_B`` (mid-year internal) must not run as part of
        an annual report's cross-period reconciliation. True cross rules either
        mix current (unprefixed) fields with history, or span 2+ prefixes.
        """
        cross_prefixes = self._cross_period_prefixes_in_refs(refs)
        if len(cross_prefixes) != 1:
            return False
        cross_tokens = self._all_cross_period_prefix_tokens()
        for ref in refs:
            head = ref.split("_", 1)[0] if "_" in ref else ""
            if head not in cross_tokens:
                return False
        return True

    def _resolve_establish_date(
        self,
        meta: ExtractionRunMeta,
        fund_registry: FundRegistry | None,
    ) -> date | None:
        if fund_registry is None:
            return None
        fund = fund_registry.get_fund(meta.fund_code)
        if fund is None or not fund.establish_date:
            return None
        return self._parse_establish_date(fund.establish_date)

    def _parse_establish_date(self, value: str) -> date | None:
        normalized = FundRegistry._normalize_establish_date(value)
        if not normalized:
            return None
        try:
            year, month, day = normalized.split("-")
            return date(int(year), int(month), int(day))
        except ValueError:
            return None

    def _reference_period_end(self, prefix: str, current_year: int) -> date | None:
        if prefix == "去年年报":
            return date(current_year - 1, 12, 31)
        if prefix == "前年年报":
            return date(current_year - 2, 12, 31)
        if prefix == "中报":
            return date(current_year, 6, 30)
        if prefix == "1季度报":
            return date(current_year, 3, 31)
        if prefix == "2季度报":
            return date(current_year, 6, 30)
        if prefix == "3季度报":
            return date(current_year, 9, 30)
        if prefix == "4季度报":
            return date(current_year, 12, 31)
        return None

    def _rule_references_before_establish(
        self,
        rule: ReconciliationRule,
        establish_date: date,
        meta: ExtractionRunMeta,
    ) -> bool:
        """Skip cross-period rules when the fund was established after the referenced period."""
        year = self.data_loader._extract_year(meta.period)
        if year is None:
            return False

        refs = self._formula_field_refs(rule.formula)
        if not refs:
            return False

        prefixes = self._cross_period_prefixes_in_refs(refs)
        for prefix in prefixes:
            period_end = self._reference_period_end(prefix, year)
            if period_end is not None and establish_date > period_end:
                return True
        return False

    def _formula_field_refs(self, formula: str) -> list[str] | None:
        try:
            equation = self.parser.parse(formula)
        except FormulaParseError:
            return None

        refs: list[str] = []
        for expr in (equation.left, equation.right):
            self._collect_field_refs(expr, refs)
        return refs

    def _collect_field_refs(self, expr, refs: list[str]) -> None:
        if isinstance(expr, FieldRef):
            refs.append(expr.token)
        elif isinstance(expr, BinaryOp):
            self._collect_field_refs(expr.left, refs)
            self._collect_field_refs(expr.right, refs)
        elif isinstance(expr, FunctionCall):
            for arg in expr.args:
                self._collect_field_refs(arg, refs)
        elif isinstance(expr, Number):
            return

    def _actual_shares(self, store: UFAStore, fund_type: str = "") -> set[str]:
        fund_info_shares: set[str] = set()
        shares_31: set[str] = set()
        shares_paid_in: set[str] = set()
        shares: set[str] = set()
        for field in store.fields:
            found: set[str] = set()
            if field.share:
                found.add(field.share)
            for token in (field.ufa, field.table_name, field.item, field.period, field.column_name or ""):
                found.update(re.findall(r"（份额[一二三四五六]）", token))
            if not found:
                continue
            shares.update(found)
            if field.table_name == "2.1 基金基本情况":
                fund_info_shares.update(found)
            elif field.table_name.startswith("3.1 ") and field.numeric_value is not None:
                shares_31.update(found)
            elif "实收基金" in field.table_name and field.numeric_value is not None:
                shares_paid_in.update(found)

        if fund_info_shares:
            return fund_info_shares
        if fund_type in self.CLOSED_END_FUND_TYPES:
            # Closed-end products are single-class unless 2.1 says otherwise.
            return {"（份额一）"}
        if shares_31:
            return shares_31
        if shares_paid_in:
            return shares_paid_in
        if shares:
            return shares
        # No share markers at all → treat as single-class so 份额二… rules skip.
        return {"（份额一）"}

    def _current_tables(self, store: UFAStore) -> set[str]:
        tables = {field.table_name for field in store.fields if field.table_name}
        for field in store.fields:
            if "_" in field.ufa:
                tables.add(field.ufa.split("_", 1)[0])
        return tables

    def _references_absent_share(self, refs: list[str], actual_shares: set[str]) -> bool:
        for ref in refs:
            for share in re.findall(r"（份额[一二三四五六]）", ref):
                if share not in actual_shares:
                    return True
        return False

    def _field_ref_prefixes(self, refs: list[str]) -> set[str]:
        prefixes = set()
        for ref in refs:
            if "_" in ref:
                prefixes.add(ref.split("_", 1)[0])
        return prefixes

    def _references_missing_current_table(self, refs: list[str], current_tables: set[str]) -> bool:
        cross_tokens = self._all_cross_period_prefix_tokens()
        for ref in refs:
            if any(ref.startswith(f"{prefix}_") for prefix in cross_tokens):
                continue
            table = self._formula_table_name(ref)
            if table and table not in current_tables:
                return True
        return False

    def _formula_table_name(self, ref: str) -> str | None:
        if "_" not in ref:
            return None
        table = ref.split("_", 1)[0]
        return table if re.match(r"^\d", table) or "表" in table else None

