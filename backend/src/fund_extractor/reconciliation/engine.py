"""Phase 6D orchestration for reconciliation runs."""

from __future__ import annotations

import logging
from dataclasses import replace
from datetime import date
from decimal import Decimal
from pathlib import Path
from collections.abc import Callable, Iterable
from typing import Protocol, TYPE_CHECKING, runtime_checkable
import re

from ..config.fund_registry import FundRegistry
from ..config.reconciliation_rules import ReconciliationRules
from ..observability.errors import ErrorCode, ReconStatus
from ..output.sqlite_sink import SQLiteSink
from ..ufa.address import ExtractedField
from ..ufa.store import UFAStore
from .data_loader import ExtractionRunMeta, SQLiteReconciliationDataLoader
from .evaluator import FormulaEvaluator
from .formula_ast import BinaryOp, FieldRef, FunctionCall, Number
from .formula_cache import FormulaAstCache
from .formula_parser import FormulaParseError, FormulaParser
from .formula_semantics import semantic_block_message, validate_formula_semantics
from .models import ReconciliationResult, ReconciliationRule, ReconciliationSummary
from .rule_code import build_rule_code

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
        raw_text_resolver: Callable[[str], SearchCorpus] | None = None,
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
        # field_missing 归因语料解析器（run_id → 检索语料）。None = 归因关闭，
        # 行为与引入本特性前完全一致（回归不变量）。
        self._raw_text_resolver = raw_text_resolver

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
            # 按 sheet 前缀生成代码（跨期勾稽 → UFA-K{no}），与落库 rule_code 一致；
            # 同号的当期/跨期规则可分别停用（issue 14e3addc 排查发现 310 个撞名编号）
            and build_rule_code(rule.rule_sheet, rule.rule_no) not in disabled
            and str(rule.rule_no) not in disabled
        ]
        evaluator = self._evaluator_for_run(ast_cache)
        current_store = self.data_loader.load_store(extract_run_id)
        history_runs = {}
        if scope in {"cross", "all"}:
            # 本期自身前缀（中报_/1季度报_…）不是历史，解析历史 run 时排除，
            # 否则中报 run 会把「中报_」绑到去年中报，与本期别名冲突。
            self_canonical = self._self_period_canonical_prefixes(meta)
            prefixes = (
                self._extract_cross_period_prefixes(rule.formula for rule in rule_list)
                - self_canonical
            )
            history_runs = self.data_loader.resolve_cross_period_runs(meta, prefixes)
            prefixed_run_ids = {
                prefix: history.run_id
                for prefix, history in history_runs.items()
            }
            store = self.data_loader.load_combined_store(extract_run_id, prefixed_run_ids)
            # 本期字段挂上自身前缀别名（中报_…），G-中报 等生成规则的
            # 当前侧才能命中；历史字段已带前缀，不会被重复挂名。
            store = self._with_self_period_aliases(
                store, self._self_period_prefix_tokens(meta),
            )
        else:
            # 季报/中报当期公式常写成「一季报_… / 中报_…」；把本期字段别名挂上
            # 对应前缀，才能在 current scope 命中无前缀的提取结果。
            store = self._with_self_period_aliases(
                current_store, self._self_period_prefix_tokens(meta),
            )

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
            history_metas=history_runs,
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

        attribution_stats = None
        if self._raw_text_resolver is not None:
            from .missing_field_attribution import attribute_field_missing_results

            try:
                attribution_stats = attribute_field_missing_results(
                    results,
                    self_prefix_tokens=self._self_period_prefix_tokens(meta),
                    history_run_ids={
                        prefix: history.run_id
                        for prefix, history in history_runs.items()
                    },
                    current_run_id=extract_run_id,
                    corpus_resolver=self._raw_text_resolver,
                )
            except Exception:
                logger.warning(
                    "[Reconcile] scope=%s field_missing 归因异常，保持原状",
                    scope, exc_info=True,
                )
                attribution_stats = None
            if attribution_stats and attribution_stats["field_missing_total"]:
                logger.info(
                    "[Reconcile] scope=%s field_missing 归因: 总 %d, 改写 skipped %d, 保留 %d",
                    scope,
                    attribution_stats["field_missing_total"],
                    attribution_stats["attributed_skipped"],
                    attribution_stats["retained"],
                )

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
            attribution=attribution_stats,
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

    def _self_period_canonical_prefixes(self, meta: ExtractionRunMeta | None) -> set[str]:
        """Canonical prefixes that mean "this report" rather than history.

        Quarterly/semi current-sheet formulas are often authored as
        ``一季报_…`` / ``中报_…``. Those must run in ``scope=current`` against
        the current extract, not be treated as cross-period history.
        """
        if meta is None:
            return set()
        rt = (meta.report_type or "").strip()
        rt_l = rt.lower()
        period = meta.period or ""

        # Check 中报/半年报 before 年报: "年报" is a substring of "半年报".
        if (
            rt in {"中报", "半年报"}
            or rt_l in {"semi", "semiannual"}
            or "中报" in rt
            or "半年" in rt
        ):
            return {"中报"}
        if rt in {"年报"} or rt_l in {"annual", "yearly"} or "年报" in rt:
            # Annual current formulas are unprefixed.
            return set()

        quarter: int | None = None
        match = re.search(r"Q(\d)", period, re.IGNORECASE)
        if match:
            quarter = int(match.group(1))
        elif rt_l in {"q1", "1q"} or rt in {"一季报"} or "1季" in rt:
            quarter = 1
        elif rt_l in {"q2", "2q"} or rt in {"二季报"} or "2季" in rt:
            quarter = 2
        elif rt_l in {"q3", "3q"} or rt in {"三季报"} or "3季" in rt:
            quarter = 3
        elif rt_l in {"q4", "4q"} or rt in {"四季报"} or "4季" in rt:
            quarter = 4
        elif "季报" in rt or rt_l in {"quarterly", "季报"}:
            # Generic 季报 without quarter → derive from period_end-like period.
            match = re.search(r"Q(\d)", period, re.IGNORECASE)
            if match:
                quarter = int(match.group(1))

        if quarter in {1, 2, 3, 4}:
            return {f"{quarter}季度报"}
        return set()

    def _self_period_prefix_tokens(self, meta: ExtractionRunMeta | None) -> set[str]:
        """Canonical + alias tokens for the current report period."""
        canonical = self._self_period_canonical_prefixes(meta)
        if not canonical:
            return set()
        tokens = set(canonical)
        for alias, target in self.CROSS_PERIOD_PREFIX_ALIASES.items():
            if target in canonical:
                tokens.add(alias)
        return tokens

    def _with_self_period_aliases(self, store: UFAStore, prefix_tokens: set[str]) -> UFAStore:
        """Duplicate current fields under self-period prefixes for formula lookup."""
        if not prefix_tokens:
            return store
        aliased = UFAStore()
        for field in store.fields:
            aliased.add(field)
            ufa = field.ufa or ""
            if not ufa:
                continue
            # Skip fields that already carry a report-period prefix.
            head = ufa.split("_", 1)[0] if "_" in ufa else ""
            if head in self._all_cross_period_prefix_tokens():
                continue
            for token in prefix_tokens:
                aliased.add(
                    ExtractedField(
                        table_name=field.table_name,
                        share=field.share,
                        sub_table=field.sub_table,
                        item=field.item,
                        period=field.period,
                        column_name=field.column_name,
                        raw_value=field.raw_value,
                        numeric_value=field.numeric_value,
                        ufa=f"{token}_{ufa}",
                        source_table_index=field.source_table_index,
                        source_row=field.source_row,
                        source_col=field.source_col,
                    )
                )
        return aliased

    def _strip_leading_report_prefix(self, ref: str) -> str:
        tokens = self._all_cross_period_prefix_tokens()
        for token in sorted(tokens, key=len, reverse=True):
            prefix = f"{token}_"
            if ref.startswith(prefix):
                return ref[len(prefix):]
        return ref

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
        history_metas: dict[str, ExtractionRunMeta] | None = None,
    ) -> tuple[list[ReconciliationRule], list[ReconciliationRule], list[tuple[ReconciliationRule, str]]]:
        """Filter rules applicable to the current context.

        Returns:
            (active_rules, skipped_new_fund, skipped_missing_history)
            where skipped_missing_history is a list of (rule, reason) tuples
            for rules skipped because referenced historical reports are absent.
        """
        actual_shares = self._actual_shares(current_store, fund_type=fund_type)
        current_tables = self._current_tables(current_store)
        self_canonical = self._self_period_canonical_prefixes(meta)
        self_tokens = self._self_period_prefix_tokens(meta)
        report_type = (meta.report_type or "").strip() if meta is not None else ""
        report_quarter = self._meta_quarter(meta)

        result = []
        skipped_for_new_fund = []
        skipped_missing_history: list[tuple[ReconciliationRule, str]] = []
        routed_foreign_internal = 0
        for rule in rules:
            # Untagged cross rules default to "all types"; infer annual-only when
            # formula is clearly 年报当期侧 vs 中报_ 历史（避免季报误跑中报锚定公式）。
            check_rule = rule
            if not rule.applicable_report_types:
                inferred = self._infer_applicable_report_types(rule.formula)
                if inferred:
                    check_rule = replace(rule, applicable_report_types=inferred)
            if report_type and not check_rule.is_applicable_for_report(report_type, report_quarter):
                if scope in {"cross", "all"}:
                    skipped_missing_history.append(
                        (rule, "规则不适用本期报告类型，跳过")
                    )
                continue
            refs = self._formula_field_refs(rule.formula)
            if refs is None:
                result.append(rule)
                continue
            if actual_shares and self._references_absent_share(refs, actual_shares):
                continue
            needed_prefixes = self._cross_period_prefixes_in_refs(refs)
            if scope == "current":
                # True history prefixes must not run in current scope.
                # Self-period prefixes (一季报_/中报_ on the matching report) stay.
                foreign_prefixes = needed_prefixes - self_canonical
                if foreign_prefixes:
                    continue
                # 年报专期间列（…_本年度/_上年度/_前年度 结尾）在中报/季报口径错位：
                # 6.3「上年度」列是上年同期可比期间（半年），粘合式 实收基金上年度
                # 会取到可比期间块期末，与附注「上年度末」(上年 12-31) 必然不等。
                # 规则漏打 适用报告类型=年报 标签时，cross scope 已有同款闸（见下），
                # current scope 同样跳过，避免伪 failed（518880 中报 UFA-99 实证）。
                if self._current_side_requires_annual_periods(refs, meta):
                    continue
                # Skip rules that need note tables never extracted for this fund
                # (stock notes on bond funds, open-end tables on REITs, …).
                if self._references_missing_current_table(
                    refs,
                    current_tables,
                    self_prefix_tokens=self_tokens,
                    report_type=report_type,
                ):
                    continue
                # 首期报告无上年度可比列：基金成立日晚于所引上年度末时，
                # …_上年度/_前年度 字段物理不存在，规则判 N/A 而非 field_missing。
                if (
                    meta is not None
                    and establish_date is not None
                    and self._rule_references_unavailable_prior_year(
                        rule, establish_date, meta
                    )
                ):
                    continue
            elif scope in {"cross", "all"}:
                # 分流：仅引用单一历史前缀、无本期字段的公式（如 中报_A=中报_B）
                # 属于该历史报告的内部勾稽，不应出现在本期跨期结果里。
                # 若该前缀恰为本期（季报审一季报公式），应由 current scope 承接。
                if self._is_foreign_period_internal_rule(refs):
                    routed_foreign_internal += 1
                    continue
                # 滚动窗口跨期等值无业务意义（过去N月/年随报告期平移）。
                # skip_cross 元数据 + 引擎自动识别双保险；不含「自合同生效起至今」。
                # 例外：历史报告与本期基准日相同（中报 vs 同年2季度报、年报 vs 同年
                # 4季度报，基准日均为 06-30/12-31）时滚动窗口完全一致，等值有业务
                # 意义（同基准日跨报告一致性勾稽），放行执行。
                if rule.skip_cross:
                    skipped_missing_history.append(
                        (rule, "不适用跨期比对（公式涉及滚动窗口指标，不同报告期计算窗口不同）")
                    )
                    continue
                if self._same_rolling_window_across_periods(
                    rule.formula, needed_prefixes
                ):
                    window_history = needed_prefixes - self_canonical
                    resolved_history = window_history & available_prefixes
                    if not window_history:
                        skipped_missing_history.append(
                            (rule, "不适用跨期比对（公式涉及滚动窗口指标，不同报告期计算窗口不同）")
                        )
                        continue
                    if resolved_history == window_history and not (
                        self._rolling_window_same_period_end(
                            window_history, meta, history_metas
                        )
                    ):
                        skipped_missing_history.append(
                            (rule, "不适用跨期比对（公式涉及滚动窗口指标，不同报告期计算窗口不同）")
                        )
                        continue
                    # 历史未解析齐全时落到下方 missing-history 分支，给出更准确原因
                # 本期自身前缀（中报_/1季度报_…）由本期提取结果承接，
                # 不属于历史依赖；仅真实历史前缀缺失才跳过。
                needed_history = needed_prefixes - self_canonical
                if not needed_history.issubset(available_prefixes):
                    missing = needed_history - available_prefixes
                    reason = f"历史报告缺失，跳过跨期勾稽（缺失前缀: {', '.join(sorted(missing))}）"
                    if is_new_fund:
                        skipped_for_new_fund.append(rule)
                    else:
                        skipped_missing_history.append((rule, reason))
                    continue
                # 年报专期间列（…_本年度/_上年度/_前年度 结尾）在中报/季报的对应
                # 表中不存在，本期侧只能落入 placeholder 0，产生伪 failed。
                if self._current_side_requires_annual_periods(refs, meta):
                    skipped_missing_history.append(
                        (rule, "本期报告无年度期间列（本年度/上年度/前年度），跳过年报专用跨期勾稽")
                    )
                    continue
                if self._references_missing_current_table(
                    refs,
                    current_tables,
                    self_prefix_tokens=self_tokens,
                    report_type=report_type,
                ):
                    continue
                if meta is not None and establish_date is not None:
                    before_establish = self._rule_references_before_establish(
                        rule, establish_date, meta
                    )
                    # 首期报告无上年度可比列：引用的历史报告本身存在，
                    # 但其中 …_上年度/_前年度 列在基金成立前，物理不存在。
                    prior_unavailable = (
                        before_establish
                        or self._rule_references_unavailable_prior_year(
                            rule, establish_date, meta
                        )
                    )
                    if prior_unavailable:
                        reason = (
                            "引用期间早于基金成立日期，跳过跨期勾稽"
                            if before_establish
                            else "首期报告无上年度可比数据（基金成立日晚于所引上年度末），跳过跨期勾稽"
                        )
                        if is_new_fund:
                            skipped_for_new_fund.append(rule)
                        else:
                            skipped_missing_history.append((rule, reason))
                        continue
            result.append(rule)
        if routed_foreign_internal:
            logger.info(
                "[Reconcile] routed %d foreign-period-internal rules out of cross scope",
                routed_foreign_internal,
            )
        return result, skipped_for_new_fund, skipped_missing_history

    _ANNUAL_CURRENT_CHAPTER_RE = re.compile(
        r"^(?:7\.(?:1|2|3|4)(?:\b|\.)|8\.\d)"
    )

    def _infer_applicable_report_types(self, formula: str) -> list[str]:
        """Infer report-type tags for untagged rules from formula shape.

        Empty ``applicable_report_types`` historically means "all types", which
        lets annual-anchored mid-year history formulas (``7.1…=中报_…``) run on
        季报. When the current side uses annual chapters/period labels and the
        history side references ``中报_``, restrict to 年报 (matching explicitly
        tagged siblings such as UFA-206).
        """
        if not formula or "中报_" not in formula:
            return []
        refs = self._formula_field_refs(formula)
        if not refs:
            return []
        cross_tokens = self._all_cross_period_prefix_tokens()
        unprefixed = [
            ref for ref in refs
            if (ref.split("_", 1)[0] if "_" in ref else "") not in cross_tokens
        ]
        if not unprefixed:
            return []
        if any(self._ANNUAL_CURRENT_CHAPTER_RE.match(ref) for ref in unprefixed):
            return ["年报"]
        if any(self._ANNUAL_PERIOD_SUFFIX_RE.search(ref) for ref in unprefixed):
            return ["年报"]
        if any(self._GLUED_PRIOR_PERIOD_SUFFIX_RE.search(ref) for ref in unprefixed):
            return ["年报"]
        return []

    # 分离式标签（…_上年度，期间前有下划线）：中报/季报的 3.1、7.4.x 等表
    # 根本没有这些列，一律跳过年报专用跨期勾稽。
    _ANNUAL_PERIOD_SUFFIX_RE = re.compile(
        r"_(?:本年度|上年度|前年度)(?:（份额[一二三四五六]）)?$"
    )
    # 粘合式标签（…_实收基金上年度，期间前无下划线）只跳 上年度/前年度：
    # 中报 6.3 的「上年度」列是上年同期可比期间（半年），与年报全年度口径
    # 天然不等，且规则语言无 一中报_ 前缀，同比比对不可表达；
    # 而 6.3 的「本年度」列就是本期（如 期初 = 去年报期末 的连续性勾稽），
    # 在中报上合法，不得误伤。
    _GLUED_PRIOR_PERIOD_SUFFIX_RE = re.compile(
        r"(?:^|[^_])(?:上年度|前年度)(?:（份额[一二三四五六]）)?$"
    )

    def _current_side_requires_annual_periods(
        self,
        refs: list[str],
        meta: ExtractionRunMeta | None,
    ) -> bool:
        """True when an unprefixed (current-side) ref ends with an annual-only
        period label and the current report is not an annual report.

        中报/季报的 3.1、7.4.x 等表使用 本期/上期、本期末/上年度末 列，
        没有 本年度/上年度/前年度 列；注意 「上年度末」 不以 上年度 结尾，
        不会被本正则误伤。中报 6.3 净资产变动表的「上年度」列是上年同期
        可比期间（半年），与年报全年度口径不等，粘合式 上年度/前年度
        （实收基金上年度）同样跳过；其「本年度」列即本期，粘合式 本年度
        （如实收基金本年度）在中报上合法，保留评估。
        """
        if meta is None:
            return False
        rt = (meta.report_type or "").strip()
        if not rt:
            return False
        # 半年报 contains 年报 as substring — treat as non-annual.
        if rt in {"中报", "半年报"} or "中报" in rt or "半年" in rt:
            pass  # fall through to annual-period checks
        elif rt in {"年报"} or "年报" in rt or rt.lower() in {"annual", "yearly"}:
            return False
        cross_tokens = self._all_cross_period_prefix_tokens()
        for ref in refs:
            head = ref.split("_", 1)[0] if "_" in ref else ""
            if head in cross_tokens:
                continue
            if self._ANNUAL_PERIOD_SUFFIX_RE.search(ref):
                return True
            if self._GLUED_PRIOR_PERIOD_SUFFIX_RE.search(ref):
                return True
        return False

    @staticmethod
    def _meta_quarter(meta: ExtractionRunMeta | None) -> int | None:
        if meta is None:
            return None
        match = re.search(r"Q(\d)", meta.period or "", re.IGNORECASE)
        return int(match.group(1)) if match else None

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

    # Calendar-relative windows that shift every report period. Equality across
    # 一季报/四季报/… is meaningless. Cumulative-from-inception labels are
    # intentionally absent (自基金合同生效起至今 / 成立以来).
    _ROLLING_WINDOW_KEYWORDS = (
        "过去一个月",
        "过去三个月",
        "过去六个月",
        "过去一年",
        "过去三年",
        "过去五年",
    )

    def _same_rolling_window_across_periods(
        self,
        formula: str,
        needed_prefixes: set[str],
    ) -> bool:
        """True when both sides use the same rolling window across report periods.

        Example (skip): ``…_过去三个月_份额净值增长率 = 四季报_…_过去三个月_…``
        Example (keep): ``…_自基金合同生效起至今_… = 四季报_…_自基金合同生效起至今_…``
        """
        if not needed_prefixes or "=" not in formula:
            return False
        left, right = formula.split("=", 1)
        left_wins = [kw for kw in self._ROLLING_WINDOW_KEYWORDS if kw in left]
        right_wins = [kw for kw in self._ROLLING_WINDOW_KEYWORDS if kw in right]
        if not left_wins or not right_wins:
            return False
        return set(left_wins) == set(right_wins)

    @staticmethod
    def _meta_period_end(meta: ExtractionRunMeta | None) -> date | None:
        """报告基准日（期末日）：年报→12-31，中报→06-30，季报→按 Qn 推季度末。"""
        if meta is None:
            return None
        year_m = re.search(r"(20\d{2}|19\d{2})", meta.period or "")
        if not year_m:
            return None
        year = int(year_m.group(1))
        rt = (meta.report_type or "").strip()
        rt_l = rt.lower()
        # 先判中报/半年报：「年报」是「半年报」的子串
        if (
            rt in {"中报", "半年报"}
            or rt_l in {"semi", "semiannual"}
            or "中报" in rt
            or "半年" in rt
        ):
            return date(year, 6, 30)
        if rt in {"年报"} or rt_l in {"annual", "yearly"} or "年报" in rt:
            return date(year, 12, 31)
        quarter = ReconciliationEngine._meta_quarter(meta)
        if quarter in {1, 2, 3, 4}:
            month, day = {1: (3, 31), 2: (6, 30), 3: (9, 30), 4: (12, 31)}[quarter]
            return date(year, month, day)
        return None

    def _rolling_window_same_period_end(
        self,
        needed_history: set[str],
        meta: ExtractionRunMeta | None,
        history_metas: dict[str, ExtractionRunMeta] | None,
    ) -> bool:
        """所有引用的历史报告与本期基准日相同（如 中报2024 vs 季报2024Q2，
        均为 06-30）时返回 True：此时滚动窗口完全一致，跨报告等值有业务意义。
        任一基准日缺失或不同则返回 False（维持原跳过行为）。"""
        if not needed_history:
            return False
        self_end = self._meta_period_end(meta)
        if self_end is None:
            return False
        for prefix in needed_history:
            h_meta = (history_metas or {}).get(prefix)
            h_end = self._meta_period_end(h_meta) if h_meta is not None else None
            if h_end is None or h_end != self_end:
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

    # 上年度/前年度期间标签（分离式 _上年度 与粘合式 实收基金上年度 均覆盖）。
    # 长词在前，保证「上年度末」不被「上年度」截断。
    _PRIOR_YEAR_SUFFIX_RE = re.compile(
        r"(上年度末|上年度|上年末|前年度末|前年度)(?:（份额[一二三四五六]）)?$"
    )

    def _rule_references_unavailable_prior_year(
        self,
        rule: ReconciliationRule,
        establish_date: date,
        meta: ExtractionRunMeta,
    ) -> bool:
        """规则引用了基金成立前年度的期间列（…_上年度/_前年度）→ 判 N/A。

        与 _rule_references_before_establish 互补：后者按报告级 period_end
        判定（报告本身不存在），本方法按字段级期间列判定——首期报告（如
        成立当年的中报/年报）本身存在，但其「上年度」列指向基金成立前的
        年度，物理上无数据；不拦截会全部落成 field_missing 误报。

        基年解析：无前缀/本期前缀 → 本期报告年度；历史前缀（中报_/去年报_…）
        → 该前缀所指报告的年度，其上年度列再往前推一年。
        """
        year = self.data_loader._extract_year(meta.period)
        if year is None:
            return False

        refs = self._formula_field_refs(rule.formula)
        if not refs:
            return False

        self_canonical = self._self_period_canonical_prefixes(meta)
        for ref in refs:
            match = self._PRIOR_YEAR_SUFFIX_RE.search(ref)
            if not match:
                continue
            head = ref.split("_", 1)[0] if "_" in ref else ""
            canonical = self._canonical_cross_prefix(head)
            if canonical and canonical not in self_canonical:
                period_end = self._reference_period_end(canonical, year)
                base_year = period_end.year if period_end is not None else year
            else:
                base_year = year
            offset = 2 if match.group(1).startswith("前") else 1
            if establish_date > date(base_year - offset, 12, 31):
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

    # Formula table names may embed share class: 「6.4.7.8 未分配利润（份额一）」
    # while extract stores table_name without it: 「6.4.7.8 未分配利润」.
    _SHARE_IN_TABLE_RE = re.compile(r"[（(]份额[一二三四五六][）)]")

    def _references_missing_current_table(
        self,
        refs: list[str],
        current_tables: set[str],
        *,
        self_prefix_tokens: set[str] | None = None,
        report_type: str = "",
    ) -> bool:
        cross_tokens = self._all_cross_period_prefix_tokens()
        self_tokens = self_prefix_tokens or set()
        for ref in refs:
            working = ref
            has_report_prefix = any(ref.startswith(f"{prefix}_") for prefix in cross_tokens)
            if has_report_prefix:
                # History prefixes: ignore for current-table presence checks.
                # Self-period prefixes (一季报_/中报_ on matching report): strip and check.
                if not any(ref.startswith(f"{token}_") for token in self_tokens):
                    continue
                working = self._strip_leading_report_prefix(ref)
            table = self._formula_table_name(working)
            if table and not self._table_is_present(table, current_tables, report_type):
                return True
        return False

    def _table_is_present(
        self,
        table: str,
        current_tables: set[str],
        report_type: str = "",
    ) -> bool:
        """True when *table* exists in the current extract (share/chapter tolerant)."""
        candidates = self._table_presence_candidates(table, report_type)
        if candidates & current_tables:
            return True
        stripped_current = {
            self._SHARE_IN_TABLE_RE.sub("", t).strip() for t in current_tables if t
        }
        return bool(candidates & stripped_current)

    def _table_presence_candidates(self, table: str, report_type: str) -> set[str]:
        from fund_extractor.utils.chapter_mapping import normalize_collected_table

        variants = {table, self._SHARE_IN_TABLE_RE.sub("", table).strip()}
        target = self._chapter_target_report_type(report_type)
        if target:
            for base in list(variants):
                remapped = normalize_collected_table(base, target)
                variants.add(remapped)
                variants.add(self._SHARE_IN_TABLE_RE.sub("", remapped).strip())
        return {v for v in variants if v}

    @staticmethod
    def _chapter_target_report_type(report_type: str) -> str:
        rt = (report_type or "").strip()
        rt_l = rt.lower()
        if rt in {"中报"} or rt_l in {"semi", "semiannual"} or "中报" in rt:
            return "中报"
        if (
            rt in {"季报", "一季报", "二季报", "三季报", "四季报"}
            or rt_l in {"quarterly", "q1", "q2", "q3", "q4", "1q", "2q", "3q", "4q"}
            or "季报" in rt
        ):
            return "季报"
        return ""

    def _formula_table_name(self, ref: str) -> str | None:
        if "_" not in ref:
            return None
        # Strip a leading report-period prefix so table detection sees ``5.1 …``.
        working = self._strip_leading_report_prefix(ref)
        if "_" not in working:
            return None
        table = working.split("_", 1)[0]
        return table if re.match(r"^\d", table) or "表" in table else None


if TYPE_CHECKING:
    from .missing_field_attribution import SearchCorpus  # noqa: F401

