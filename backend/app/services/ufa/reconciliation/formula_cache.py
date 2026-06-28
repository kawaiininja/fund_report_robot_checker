"""AST precompile cache for reconciliation formulas."""

from collections.abc import Iterable
from dataclasses import dataclass

from .formula_ast import Equation, FormulaParseError
from .formula_parser import FormulaParser


@dataclass(frozen=True)
class CachedFormula:
    equation: Equation | None = None
    error: FormulaParseError | None = None


class FormulaAstCache:
    """Parse formulas once and reuse compiled equations during reconciliation."""

    def __init__(self, parser: FormulaParser | None = None):
        self.parser = parser or FormulaParser()
        self._entries: dict[str, CachedFormula] = {}

    def precompile(self, formulas: Iterable[str]) -> dict[str, int]:
        compiled = 0
        failed = 0
        for formula in formulas:
            if not formula or formula in self._entries:
                continue
            entry = self._compile(formula)
            self._entries[formula] = entry
            if entry.error is None:
                compiled += 1
            else:
                failed += 1
        return {
            "compiled": compiled,
            "failed": failed,
            "total": len(self._entries),
        }

    def lookup(self, formula: str) -> CachedFormula:
        if formula not in self._entries:
            self._entries[formula] = self._compile(formula)
        return self._entries[formula]

    def _compile(self, formula: str) -> CachedFormula:
        try:
            return CachedFormula(equation=self.parser.parse(formula))
        except FormulaParseError as exc:
            return CachedFormula(error=exc)

    @property
    def size(self) -> int:
        return len(self._entries)
