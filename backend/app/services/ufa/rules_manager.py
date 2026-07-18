"""Global singleton for UFA rules loading, AST precompile, and hot reload.

DB-only mode: all configuration is loaded from the 8 standalone DB tables
via DbConfigLoader. Excel/legacy loading paths have been removed.
"""

from __future__ import annotations

from app.services.ufa.fund_extractor_bridge import ensure_fund_extractor_path
ensure_fund_extractor_path()

import logging
import threading
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from app.services.ufa.extraction_fields import builtin_reconciliation_rules
from fund_extractor.reconciliation.formula_cache import FormulaAstCache
from fund_extractor.reconciliation.formula_parser import FormulaParser
from fund_extractor.reconciliation.models import ReconciliationRule

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class RuleParseError:
    rule_sheet: str
    rule_no: str
    formula: str
    message: str

    def to_dict(self) -> dict[str, str]:
        return {
            "rule_sheet": self.rule_sheet,
            "rule_no": self.rule_no,
            "formula": self.formula,
            "message": self.message,
        }


@dataclass
class UFARulesSnapshot:
    loaded_at: datetime
    rules_dir: Path | None
    reconciliation_by_scope: dict[str, list[ReconciliationRule]] = field(default_factory=dict)
    ast_cache: FormulaAstCache | None = None
    fund_registry: Any = None
    extraction_rules: Any = None
    parse_errors: list[RuleParseError] = field(default_factory=list)
    load_warnings: list[str] = field(default_factory=list)

    def get_reconciliation_rules(self, scope: str = "current") -> list[ReconciliationRule]:
        from app.services.ufa.issue_presentation import resolve_reconciliation_scope

        sheet = resolve_reconciliation_scope(scope)
        excel_rules = self.reconciliation_by_scope.get(sheet, [])
        if scope == "current":
            return [*builtin_reconciliation_rules(), *excel_rules]
        return list(excel_rules)


class UFARulesManager:
    """Load UFA rules from DB, precompile formulas, and support controlled reload."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._snapshot: UFARulesSnapshot | None = None

    @property
    def snapshot(self) -> UFARulesSnapshot | None:
        return self._snapshot

    def load_at_startup(self, *, fail_fast: bool = False) -> UFARulesSnapshot:
        """Startup load — sole data source is DB."""
        with self._lock:
            try:
                snapshot = self._load_snapshot_from_db()
            except Exception as exc:
                logger.error("[UFA Rules] DB 加载失败: %s", exc)
                snapshot = UFARulesSnapshot(
                    loaded_at=datetime.now(timezone.utc),
                    rules_dir=None,
                    load_warnings=[f"DB 加载失败: {exc}"],
                )
                if fail_fast:
                    raise RuntimeError(f"UFA 规则 DB 加载失败（fail-fast）: {exc}") from exc

            self._snapshot = snapshot
            if fail_fast and snapshot.parse_errors:
                details = "; ".join(
                    f"{err.rule_sheet}:{err.rule_no} {err.message}" for err in snapshot.parse_errors[:5]
                )
                raise RuntimeError(f"UFA 规则预编译失败（fail-fast）: {details}")
            if snapshot.parse_errors:
                logger.warning(
                    "[UFA Rules] 启动加载完成，但存在 %d 条公式预编译错误",
                    len(snapshot.parse_errors),
                )
            return snapshot

    def reload(self) -> dict[str, Any]:
        with self._lock:
            try:
                snapshot = self._load_snapshot_from_db()
            except Exception as exc:
                logger.warning("[UFA Rules] reload DB 失败，保留旧快照: %s", exc)
                if self._snapshot is None:
                    snapshot = UFARulesSnapshot(
                        loaded_at=datetime.now(timezone.utc),
                        rules_dir=None,
                        load_warnings=[f"reload 失败: {exc}"],
                    )
                else:
                    snapshot = self._snapshot
                    snapshot.load_warnings.append(f"reload 失败，保留旧快照: {exc}")

            self._snapshot = snapshot
            return self.status_dict(snapshot)

    def get_reconciliation_rules(self, scope: str = "current") -> list[ReconciliationRule]:
        with self._lock:
            if self._snapshot is None:
                return list(builtin_reconciliation_rules())
            return self._snapshot.get_reconciliation_rules(scope)

    def get_ast_cache(self) -> FormulaAstCache | None:
        with self._lock:
            return self._snapshot.ast_cache if self._snapshot else None

    def get_fund_registry(self):
        with self._lock:
            return self._snapshot.fund_registry if self._snapshot else None

    def get_extraction_rules(self):
        with self._lock:
            return self._snapshot.extraction_rules if self._snapshot else None

    def status(self) -> dict[str, Any]:
        with self._lock:
            if self._snapshot is None:
                return {
                    "loaded": False,
                    "rules_dir": None,
                    "builtin_rules": len(builtin_reconciliation_rules()),
                }
            return self.status_dict(self._snapshot)

    def _load_snapshot_from_db(self) -> UFARulesSnapshot:
        """Load all configuration from DB standalone tables via DbConfigLoader."""
        from app.core.database import SessionLocal
        from app.services.ufa.db_config_loader import DbConfigLoader

        loaded_at = datetime.now(timezone.utc)
        warnings: list[str] = []

        db = SessionLocal()
        try:
            config_loader = DbConfigLoader(db)
            config_loader.load_all()

            fund_registry = config_loader.get_fund_registry()
            extraction_rules = config_loader.get_extraction_rules()
            recon_rules = config_loader.get_reconciliation_rules()

            # Build reconciliation_by_scope from the loaded rules（四张 sheet）
            reconciliation_by_scope: dict[str, list[ReconciliationRule]] = {}
            for sheet in (
                "当期勾稽",
                "跨期勾稽",
                "审计报告勾稽",
                "账务数据勾稽",
            ):
                rules = recon_rules.rules.get(sheet, [])
                reconciliation_by_scope[sheet] = list(rules)

            # Build AST cache: builtin + all DB rules
            all_rules = [*builtin_reconciliation_rules()]
            for rules in reconciliation_by_scope.values():
                all_rules.extend(rules)

            ast_cache = self._build_ast_cache(all_rules)
            parse_errors = self._collect_parse_errors(all_rules, ast_cache) if ast_cache else []

            return UFARulesSnapshot(
                loaded_at=loaded_at,
                rules_dir=None,
                reconciliation_by_scope=reconciliation_by_scope,
                ast_cache=ast_cache,
                fund_registry=fund_registry,
                extraction_rules=extraction_rules,
                parse_errors=parse_errors,
                load_warnings=warnings,
            )
        finally:
            db.close()

    def _build_ast_cache(self, rules: list[ReconciliationRule]) -> FormulaAstCache | None:
        parser = FormulaParser()
        cache = FormulaAstCache(parser)
        formulas = [
            rule.formula
            for rule in rules
            if rule.formula and not rule.is_critical_101_skip()
        ]
        if not formulas:
            return cache
        cache.precompile(formulas)
        return cache

    def _collect_parse_errors(
        self,
        rules: list[ReconciliationRule],
        cache: FormulaAstCache,
    ) -> list[RuleParseError]:
        errors: list[RuleParseError] = []
        for rule in rules:
            if not rule.formula or rule.is_critical_101_skip():
                continue
            cached = cache.lookup(rule.formula)
            if cached.error is not None:
                errors.append(RuleParseError(
                    rule_sheet=rule.rule_sheet,
                    rule_no=rule.rule_no,
                    formula=rule.formula,
                    message=str(cached.error),
                ))
        return errors

    def status_dict(self, snapshot: UFARulesSnapshot) -> dict[str, Any]:
        current_rules = snapshot.get_reconciliation_rules("current")
        cross_rules = snapshot.reconciliation_by_scope.get("跨期勾稽", [])
        audit_report_rules = snapshot.reconciliation_by_scope.get("审计报告勾稽", [])
        accounting_rules = snapshot.reconciliation_by_scope.get("账务数据勾稽", [])
        compiled = snapshot.ast_cache.size if snapshot.ast_cache else 0
        return {
            "loaded": True,
            "loaded_at": snapshot.loaded_at.isoformat(),
            "rules_dir": None,
            "reconciliation_current": len(current_rules),
            "reconciliation_cross": len(cross_rules),
            "reconciliation_audit_report": len(audit_report_rules),
            "reconciliation_accounting": len(accounting_rules),
            "extraction_tables": sum(len(v) for v in snapshot.extraction_rules.rule_map.values()) if snapshot.extraction_rules else 0,
            "fund_count": len(snapshot.fund_registry.funds) if snapshot.fund_registry else 0,
            "formulas_cached": compiled,
            "parse_errors": [err.to_dict() for err in snapshot.parse_errors],
            "warnings": snapshot.load_warnings,
            "success": len(snapshot.parse_errors) == 0,
        }


_manager = UFARulesManager()


def get_ufa_rules_manager() -> UFARulesManager:
    return _manager
