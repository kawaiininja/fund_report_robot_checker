"""Safe parser for standardized reconciliation formulas.

Supported grammar:
    equation   := expression "=" expression
    expression := term (("+" | "-") term)*
    term       := factor ("/" factor)*
    factor     := NUMBER | FIELD | FUNCTION "(" args ")" | "(" expression ")"
    args       := expression ("," expression)*
"""

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
import re

from .formula_ast import (
    BinaryOp,
    Equation,
    Expression,
    FieldRef,
    FormulaParseError,
    FunctionCall,
    Number,
)


_FUNCTIONS = {"ROUND", "SUM", "MIN", "NZ"}
_NUMBER_RE = re.compile(r"^-?\d+(?:\.\d+)?$")


@dataclass(frozen=True)
class Token:
    kind: str
    value: str


class FormulaParser:
    _BRACKET_REF_RE = re.compile(r"\[([^\[\]]+)\]")

    def parse(self, formula: str) -> Equation:
        source = self._normalize(formula)
        left_text, right_text = self._split_equation(source)
        left = _ExpressionParser(left_text).parse()
        right = _ExpressionParser(right_text).parse()
        return Equation(left=left, right=right, source=source)

    def _normalize(self, formula: str) -> str:
        source = " ".join((formula or "").replace("\n", " ").split())
        # 公式编辑器以 [字段] 包裹字段引用：剥离方括号归一为裸字段名。
        # 与前端提取正则语义一致；未闭合/空方括号保持字面量。
        source = self._BRACKET_REF_RE.sub(r"\1", source)
        for i in ("一", "二", "三", "四", "五"):
            source = source.replace(f"(份额{i})", f"（份额{i}）")
        return self._normalize_fullwidth_functions(source)

    def _normalize_fullwidth_functions(self, formula: str) -> str:
        """Normalize function fullwidth parentheses without touching share labels."""
        result: list[str] = []
        idx = 0
        while idx < len(formula):
            matched = False
            for name in ("sum", "min", "ROUND", "NZ"):
                marker = f"{name}（"
                if formula[idx: idx + len(marker)].lower() == marker.lower():
                    result.append(formula[idx: idx + len(name)])
                    result.append("(")
                    idx += len(marker)
                    depth = 1
                    while idx < len(formula) and depth > 0:
                        char = formula[idx]
                        if char in "(（":
                            depth += 1
                            result.append(char)
                        elif char == "）":
                            depth -= 1
                            result.append(")" if depth == 0 else char)
                        elif char == ")":
                            depth -= 1
                            result.append(char)
                        else:
                            result.append(char)
                        idx += 1
                    matched = True
                    break
            if not matched:
                result.append(formula[idx])
                idx += 1
        return "".join(result)

    def _split_equation(self, formula: str) -> tuple[str, str]:
        depth = 0
        eq_pos = -1
        for idx, char in enumerate(formula):
            if char == "(":
                depth += 1
            elif char == ")":
                depth -= 1
                if depth < 0:
                    raise FormulaParseError("unmatched closing parenthesis")
            elif char == "=" and depth == 0:
                if eq_pos >= 0:
                    raise FormulaParseError("multiple top-level '=' found")
                eq_pos = idx
        if depth != 0:
            raise FormulaParseError("unmatched opening parenthesis")
        if eq_pos < 0:
            raise FormulaParseError("no '=' found")

        left = formula[:eq_pos].strip()
        right = formula[eq_pos + 1:].strip()
        if not left or not right:
            raise FormulaParseError("equation side is empty")
        return left, right


class _ExpressionParser:
    def __init__(self, text: str):
        self.tokens = _Tokenizer(text).tokenize()
        self.pos = 0

    def parse(self) -> Expression:
        expr = self._parse_expression()
        if not self._at_end():
            token = self._peek()
            raise FormulaParseError(f"unexpected token: {token.value}")
        return expr

    def _parse_expression(self) -> Expression:
        expr = self._parse_term()
        while self._match("OP", "+") or self._match("OP", "-"):
            op = self._previous().value
            right = self._parse_term()
            expr = BinaryOp(op=op, left=expr, right=right)
        return expr

    def _parse_term(self) -> Expression:
        expr = self._parse_factor()
        while self._match("OP", "/"):
            right = self._parse_factor()
            expr = BinaryOp(op="/", left=expr, right=right)
        return expr

    def _parse_factor(self) -> Expression:
        if self._match("LPAREN"):
            expr = self._parse_expression()
            self._consume("RPAREN", "expected ')' after expression")
            return expr

        if self._match("NUMBER"):
            try:
                return Number(Decimal(self._previous().value))
            except InvalidOperation as exc:
                raise FormulaParseError(f"invalid number: {self._previous().value}") from exc

        if self._match("IDENT"):
            value = self._previous().value.strip()
            if not value:
                raise FormulaParseError("empty identifier")
            if self._check("LPAREN"):
                name = value.upper()
                if name not in _FUNCTIONS:
                    return FieldRef(self._parse_field_suffix(value))
                return self._parse_function(name)
            return FieldRef(value)

        token = self._peek()
        raise FormulaParseError(f"expected expression, got: {token.value}")

    def _parse_field_suffix(self, value: str) -> str:
        """Merge trailing parenthesized segments into the field name.

        Field names may carry parenthesized segments like `公允价值(元)`,
        `本期利润(净亏损以“-”号填列)`, or mid-name segments such as
        `期末所有者权益(基金净值)_未分配利润`. The parenthesized content must
        be a single identifier, and identifier text may resume after a
        closing paren. Anything else means a real function-call-shaped
        construct, which stays an error.
        """
        while True:
            if self._check("LPAREN"):
                inner = self.tokens[self.pos + 1] if self.pos + 1 < len(self.tokens) else None
                closing = self.tokens[self.pos + 2] if self.pos + 2 < len(self.tokens) else None
                if (
                    inner is None
                    or inner.kind != "IDENT"
                    or not inner.value.strip()
                    or closing is None
                    or closing.kind != "RPAREN"
                ):
                    raise FormulaParseError(f"unsupported function: {value}")
                self.pos += 3
                value = f"{value}({inner.value.strip()})"
            elif self._check("IDENT"):
                value += self.tokens[self.pos].value
                self.pos += 1
            else:
                return value

    def _parse_function(self, name: str) -> FunctionCall:
        self._consume("LPAREN", "expected '(' after function name")
        args: list[Expression] = []
        if not self._check("RPAREN"):
            while True:
                args.append(self._parse_expression())
                if not self._match("COMMA"):
                    break
        self._consume("RPAREN", "expected ')' after function arguments")
        self._validate_function_args(name, args)
        return FunctionCall(name=name, args=args)

    def _validate_function_args(self, name: str, args: list[Expression]) -> None:
        expected = {"ROUND": (2, 2), "SUM": (1, None), "MIN": (2, None), "NZ": (1, 1)}[name]
        min_args, max_args = expected
        if len(args) < min_args or (max_args is not None and len(args) > max_args):
            if max_args is None:
                raise FormulaParseError(f"{name} expects at least {min_args} args")
            raise FormulaParseError(f"{name} expects {min_args} args")

    def _match(self, kind: str, value: str | None = None) -> bool:
        if not self._check(kind, value):
            return False
        self.pos += 1
        return True

    def _consume(self, kind: str, message: str) -> Token:
        if self._check(kind):
            self.pos += 1
            return self._previous()
        raise FormulaParseError(message)

    def _check(self, kind: str, value: str | None = None) -> bool:
        if self._at_end():
            return False
        token = self._peek()
        if token.kind != kind:
            return False
        return value is None or token.value == value

    def _peek(self) -> Token:
        if self._at_end():
            return Token("EOF", "")
        return self.tokens[self.pos]

    def _previous(self) -> Token:
        return self.tokens[self.pos - 1]

    def _at_end(self) -> bool:
        return self.pos >= len(self.tokens)


class _Tokenizer:
    def __init__(self, text: str):
        self.text = text
        self.pos = 0

    def tokenize(self) -> list[Token]:
        tokens: list[Token] = []
        while self.pos < len(self.text):
            char = self.text[self.pos]
            if char.isspace():
                self.pos += 1
                continue
            if char in "+-/" and self._is_operator(tokens):
                # Negative numeric constants are allowed only when immediately
                # followed by a digit and the previous token cannot end a factor.
                if char == "-" and self._looks_like_negative_number(tokens):
                    tokens.append(self._read_number())
                else:
                    tokens.append(Token("OP", char))
                    self.pos += 1
                continue
            if char == "(":
                tokens.append(Token("LPAREN", char))
                self.pos += 1
                continue
            if char == ")":
                tokens.append(Token("RPAREN", char))
                self.pos += 1
                continue
            if char == ",":
                tokens.append(Token("COMMA", char))
                self.pos += 1
                continue
            if char.isdigit():
                number_or_ident = self._read_identifier(tokens)
                if _NUMBER_RE.match(number_or_ident):
                    tokens.append(Token("NUMBER", number_or_ident))
                else:
                    tokens.append(Token("IDENT", number_or_ident))
                continue
            tokens.append(Token("IDENT", self._read_identifier(tokens)))
        return tokens

    def _looks_like_negative_number(self, tokens: list[Token]) -> bool:
        next_pos = self.pos + 1
        if next_pos >= len(self.text) or not self.text[next_pos].isdigit():
            return False
        if not tokens:
            return True
        return tokens[-1].kind in {"OP", "LPAREN", "COMMA"}

    def _is_hyphen_in_quotes(self, text: str, pos: int) -> bool:
        """Check if '-' is part of quotes (like \"-\" or “-” or '-') inside a field name."""
        if pos > 0 and pos < len(text) - 1:
            prev_char = text[pos - 1]
            next_char = text[pos + 1]
            if (prev_char == "“" and next_char == "”") or \
               (prev_char == '"' and next_char == '"') or \
               (prev_char == "'" and next_char == "'"):
                return True
        return False

    def _is_hyphen_in_word(self, text: str, pos: int) -> bool:
        """Check if '-' is inside a word like '贵金属投资-金交所黄金合约' (both sides are Chinese characters)."""
        if pos > 0 and pos < len(text) - 1:
            prev_char = text[pos - 1]
            next_char = text[pos + 1]
            is_chinese = lambda c: "\u4e00" <= c <= "\u9fa5"
            if is_chinese(prev_char) and is_chinese(next_char):
                return True
        return False

    def _is_operator(self, tokens: list[Token]) -> bool:
        char = self.text[self.pos]
        if char == "-":
            if self._is_hyphen_in_quotes(self.text, self.pos):
                return False
            if self._is_hyphen_in_word(self.text, self.pos):
                return False
            return True
        return char in "+/"

    def _read_number(self) -> Token:
        start = self.pos
        self.pos += 1
        while self.pos < len(self.text) and (self.text[self.pos].isdigit() or self.text[self.pos] == "."):
            self.pos += 1
        return Token("NUMBER", self.text[start:self.pos])

    def _read_identifier(self, tokens: list[Token]) -> str:
        start = self.pos
        while self.pos < len(self.text):
            char = self.text[self.pos]
            if char in "(),":
                break
            if char in "+-/" and self._is_operator(tokens):
                break
            self.pos += 1
        return self.text[start:self.pos].strip()

