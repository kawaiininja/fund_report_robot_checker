"""Global singleton for UFA Excel rules loading, AST precompile, and hot reload."""

from __future__ import annotations

import logging
import threading
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from app.services.ufa.config.extraction_rules import ExtractionRules
from app.services.ufa.config.fund_registry import FundRegistry
from app.services.ufa.config.reconciliation_rules import ReconciliationRules
from app.services.ufa.extraction_fields import builtin_reconciliation_rules
from app.services.ufa.reconciliation.formula_cache import FormulaAstCache
from app.services.ufa.reconciliation.formula_parser import FormulaParser
from app.services.ufa.reconciliation.models import ReconciliationRule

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
    fund_registry: FundRegistry | None = None
    extraction_rules: ExtractionRules | None = None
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
    """Load UFA Excel rules once, precompile formulas, and support controlled reload."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._snapshot: UFARulesSnapshot | None = None

    @property
    def snapshot(self) -> UFARulesSnapshot | None:
        return self._snapshot

    def load_at_startup(self, rules_dir: str | Path | None, *, fail_fast: bool = False) -> UFARulesSnapshot:
        with self._lock:
            snapshot = self._load_snapshot(rules_dir)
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

    def reload(self, rules_dir: str | Path | None = None) -> dict[str, Any]:
        with self._lock:
            target_dir = rules_dir if rules_dir is not None else (
                self._snapshot.rules_dir if self._snapshot else None
            )
            snapshot = self._load_snapshot(target_dir)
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

    def get_fund_registry(self) -> FundRegistry | None:
        with self._lock:
            return self._snapshot.fund_registry if self._snapshot else None

    def get_extraction_rules(self) -> ExtractionRules | None:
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

    def _load_snapshot(self, rules_dir: str | Path | None) -> UFARulesSnapshot:
        loaded_at = datetime.now(timezone.utc)
        warnings: list[str] = []
        path = Path(rules_dir).expanduser() if rules_dir else None

        if path is None or not str(path).strip():
            builtin = builtin_reconciliation_rules()
            cache = self._build_ast_cache(builtin)
            return UFARulesSnapshot(
                loaded_at=loaded_at,
                rules_dir=None,
                reconciliation_by_scope={},
                ast_cache=cache,
                parse_errors=self._collect_parse_errors(builtin, cache) if cache else [],
                load_warnings=["UFA_RULES_DIR 未配置，仅使用内置勾稽规则"],
            )

        if not path.exists():
            warnings.append(f"规则目录不存在: {path}")
            cache = self._build_ast_cache(builtin_reconciliation_rules())
            return UFARulesSnapshot(
                loaded_at=loaded_at,
                rules_dir=path,
                reconciliation_by_scope={},
                ast_cache=cache,
                parse_errors=self._collect_parse_errors(builtin_reconciliation_rules(), cache),
                load_warnings=warnings,
            )

        reconciliation_by_scope: dict[str, list[ReconciliationRule]] = {}
        parse_errors: list[RuleParseError] = []
        fund_registry: FundRegistry | None = None
        extraction_rules: ExtractionRules | None = None

        try:
            recon_loader = ReconciliationRules(path)
            recon_loader.load()
            reconciliation_by_scope = dict(recon_loader.rules)
        except Exception as exc:
            warnings.append(f"勾稽规则加载失败: {exc}")
            logger.warning("[UFA Rules] 勾稽规则加载失败: %s", exc)

        fund_info_path = path / "基金信息表.xlsx"
        if fund_info_path.exists():
            try:
                fund_registry = FundRegistry(path)
                fund_registry.load()
            except Exception as exc:
                warnings.append(f"基金信息表加载失败: {exc}")
                logger.warning("[UFA Rules] 基金信息表加载失败: %s", exc)

        extraction_path = path / "表格提取规则表.xlsx"
        if extraction_path.exists():
            try:
                extraction_rules = ExtractionRules(path)
                extraction_rules.load()
            except Exception as exc:
                warnings.append(f"表格提取规则加载失败: {exc}")
                logger.warning("[UFA Rules] 表格提取规则加载失败: %s", exc)

        excel_rules = [
            rule
            for rules in reconciliation_by_scope.values()
            for rule in rules
        ]
        all_rules = [*builtin_reconciliation_rules(), *excel_rules]
        ast_cache = self._build_ast_cache(all_rules)
        if ast_cache is not None:
            parse_errors = self._collect_parse_errors(all_rules, ast_cache)

        return UFARulesSnapshot(
            loaded_at=loaded_at,
            rules_dir=path,
            reconciliation_by_scope=reconciliation_by_scope,
            ast_cache=ast_cache,
            fund_registry=fund_registry,
            extraction_rules=extraction_rules,
            parse_errors=parse_errors,
            load_warnings=warnings,
        )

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
        compiled = snapshot.ast_cache.size if snapshot.ast_cache else 0
        return {
            "loaded": True,
            "loaded_at": snapshot.loaded_at.isoformat(),
            "rules_dir": str(snapshot.rules_dir) if snapshot.rules_dir else None,
            "reconciliation_current": len(current_rules),
            "reconciliation_cross": len(cross_rules),
            "extraction_tables": snapshot.extraction_rules.table_count if snapshot.extraction_rules else 0,
            "fund_count": len(snapshot.fund_registry.funds) if snapshot.fund_registry else 0,
            "formulas_cached": compiled,
            "parse_errors": [err.to_dict() for err in snapshot.parse_errors],
            "warnings": snapshot.load_warnings,
            "success": len(snapshot.parse_errors) == 0,
        }


_manager = UFARulesManager()


def get_ufa_rules_manager() -> UFARulesManager:
    return _manager
