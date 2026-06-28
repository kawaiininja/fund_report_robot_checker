"""Phase 6 orchestration for reconciliation runs."""

from __future__ import annotations

import re
from collections.abc import Iterable
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Protocol

from app.services.ufa.config.fund_registry import FundRegistry
from app.services.ufa.config.reconciliation_rules import ReconciliationRules
from app.services.ufa.errors import ErrorCode, ReconStatus
from app.services.ufa.reconciliation.evaluator import FormulaEvaluator
from app.services.ufa.reconciliation.formula_ast import BinaryOp, FieldRef, FunctionCall, Number
from app.services.ufa.reconciliation.formula_cache import FormulaAstCache
from app.services.ufa.reconciliation.formula_parser import FormulaParseError, FormulaParser
from app.services.ufa.reconciliation.models import ReconciliationResult, ReconciliationRule, ReconciliationSummary
from app.services.ufa.reconciliation.postgres_data_loader import ExtractionRunMeta, PostgresDataLoader
from app.services.ufa.store import UFAStore


class ReconciliationSink(Protocol):
    def ensure_schema(self) -> None: ...
    def begin_reconciliation_run(self, extract_run_id: str, scope: str = "current") -> str: ...
    def write_reconciliation_results(
        self,
        recon_run_id: str,
        results: list[ReconciliationResult],
        rule_meta: list[dict] | None = None,
    ) -> None: ...
    def finish_reconciliation_run(self, recon_run_id: str, status: str, summary: dict) -> None: ...
    def close(self) -> None: ...


class ReconciliationEngine:
    """Coordinate loading extracted data, evaluating rules, and persisting results."""

    CROSS_PERIOD_PREFIXES = ("去年年报", "前年年报", "中报", "4季度报", "3季度报", "2季度报")

    def __init__(
        self,
        data_loader: PostgresDataLoader,
        sink: ReconciliationSink,
        tolerance: Decimal | str = Decimal("0.01"),
        evaluator: FormulaEvaluator | None = None,
    ):
        self.data_loader = data_loader
        self.sink = sink
        self.evaluator = evaluator or FormulaEvaluator(tolerance=tolerance)
        self.parser = self.evaluator.parser if isinstance(self.evaluator, FormulaEvaluator) else FormulaParser()
        self._ast_cache: FormulaAstCache | None = None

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
        rule_list = [
            rule for rule in rules
            if rule.is_applicable(meta.fund_code, fund_type=fund_type, is_new_fund=is_new_fund)
            and f"UFA-{rule.rule_no}" not in disabled
            and str(rule.rule_no) not in disabled
        ]
        evaluator = self._evaluator_for_run(ast_cache)
        current_store = self.data_loader.load_store(extract_run_id)
        history_runs: dict[str, ExtractionRunMeta] = {}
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
        rule_list, skipped_new_fund_rules = self._filter_rules_for_context(
            rules=rule_list,
            scope=scope,
            current_store=current_store,
            available_prefixes=set(history_runs),
            meta=meta,
            establish_date=establish_date,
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
            fund_type=fund_type,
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

    def _extract_cross_period_prefixes(self, formulas: Iterable[str]) -> set[str]:
        prefixes: set[str] = set()
        for formula in formulas:
            for prefix in self.CROSS_PERIOD_PREFIXES:
                if re.search(rf"(^|[^\w]){re.escape(prefix)}_", formula):
                    prefixes.add(prefix)
        return prefixes

    def _filter_rules_for_context(
        self,
        rules: list[ReconciliationRule],
        scope: str,
        current_store: UFAStore,
        available_prefixes: set[str],
        meta: ExtractionRunMeta | None = None,
        establish_date: date | None = None,
        is_new_fund: bool = False,
    ) -> tuple[list[ReconciliationRule], list[ReconciliationRule]]:
        actual_shares = self._actual_shares(current_store)
        current_tables = self._current_tables(current_store)

        result = []
        skipped_for_new_fund = []
        for rule in rules:
            refs = self._formula_field_refs(rule.formula)
            if refs is None:
                result.append(rule)
                continue
            if actual_shares and self._references_absent_share(refs, actual_shares):
                continue
            if scope in {"cross", "all"}:
                needed_prefixes = {
                    prefix for prefix in self._field_ref_prefixes(refs)
                    if prefix in self.CROSS_PERIOD_PREFIXES
                }
                
                is_missing_history = not needed_prefixes.issubset(available_prefixes)
                is_before_establish = (
                    meta is not None
                    and establish_date is not None
                    and self._rule_references_before_establish(rule, establish_date, meta)
                )

                if is_missing_history or is_before_establish:
                    if is_new_fund:
                        skipped_for_new_fund.append(rule)
                    continue

                if self._references_missing_current_table(refs, current_tables):
                    continue

            result.append(rule)
        return result, skipped_for_new_fund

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
        year = self.data_loader._extract_year(meta.period)
        if year is None:
            return False

        refs = self._formula_field_refs(rule.formula)
        if not refs:
            return False

        prefixes = {
            prefix for prefix in self._field_ref_prefixes(refs)
            if prefix in self.CROSS_PERIOD_PREFIXES
        }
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

    def _actual_shares(self, store: UFAStore) -> set[str]:
        fund_info_shares: set[str] = set()
        shares: set[str] = set()
        for field in store.fields:
            if field.share:
                shares.add(field.share)
                if field.table_name == "2.1 基金基本情况":
                    fund_info_shares.add(field.share)
            for token in (field.ufa, field.table_name, field.item, field.period, field.column_name or ""):
                for match in re.findall(r"（份额[一二三四五六]）", token):
                    shares.add(match)
                    if field.table_name == "2.1 基金基本情况":
                        fund_info_shares.add(match)
        if fund_info_shares:
            return fund_info_shares
        return shares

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
        for ref in refs:
            if any(ref.startswith(f"{prefix}_") for prefix in self.CROSS_PERIOD_PREFIXES):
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
