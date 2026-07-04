"""Formula AST nodes for Phase 6 reconciliation.

The AST is intentionally small: it models the operations present in the
standardized reconciliation workbook and keeps evaluation separate from parsing.
"""

from dataclasses import dataclass
from decimal import Decimal


class FormulaParseError(ValueError):
    """Raised when a formula cannot be parsed safely."""


@dataclass(frozen=True)
class Number:
    value: Decimal


@dataclass(frozen=True)
class FieldRef:
    token: str


@dataclass(frozen=True)
class BinaryOp:
    op: str
    left: "Expression"
    right: "Expression"


@dataclass(frozen=True)
class FunctionCall:
    name: str
    args: list["Expression"]


Expression = Number | FieldRef | BinaryOp | FunctionCall


@dataclass(frozen=True)
class Equation:
    left: Expression
    right: Expression
    source: str

