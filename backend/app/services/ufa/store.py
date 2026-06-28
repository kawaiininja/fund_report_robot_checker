"""UFAStore — 内存字段值存储，勾稽阶段可复用"""

from decimal import Decimal
import re

from .address import ExtractedField


class UFAStore:
    def __init__(self):
        self._data: dict[str, Decimal] = {}
        self._field_keys: set[str] = set()
        self._raw_values: dict[str, str] = {}
        self._fields: list[ExtractedField] = []
        self._duplicates: list[tuple[str, Decimal, Decimal]] = []

    def add(self, field: ExtractedField) -> None:
        self._fields.append(field)
        self._field_keys.add(field.ufa)
        self._raw_values.setdefault(field.ufa, field.raw_value)
        if field.numeric_value is not None:
            existing = self._data.get(field.ufa)
            if existing is None:
                self._data[field.ufa] = field.numeric_value
            elif existing != field.numeric_value:
                self._duplicates.append((field.ufa, existing, field.numeric_value))

    def get(self, ufa_key: str) -> Decimal | None:
        return self._data.get(ufa_key)

    def get_by_formula_token(self, token: str) -> Decimal | None:
        value = self._data.get(token)
        if value is not None:
            return value
        return self._data.get(self.formula_alias(token))

    def get_sub_table_values(self, token: str) -> list[tuple[str, Decimal]]:
        """Return numeric values stored under sub-table keys for a formula token."""
        alias = self.formula_alias(token)
        prefix = f"{token}_sub"
        alias_prefix = f"{alias}_sub"
        matches: list[tuple[str, Decimal]] = []
        seen: set[str] = set()
        for field in self._fields:
            if field.numeric_value is None or not field.sub_table:
                continue
            if field.ufa.startswith(prefix) or field.ufa.startswith(alias_prefix):
                if field.ufa not in seen:
                    seen.add(field.ufa)
                    matches.append((field.ufa, field.numeric_value))
        return matches

    def has_sub_table_ambiguity(self, token: str) -> bool:
        """True when multiple sub-tables exist but the main-table token is absent."""
        if self.get_by_formula_token(token) is not None:
            return False
        return len(self.get_sub_table_values(token)) > 1

    def has_field(self, ufa_key: str) -> bool:
        return ufa_key in self._field_keys or self.formula_alias(ufa_key) in self._field_keys

    def is_blank_numeric_field(self, ufa_key: str) -> bool:
        key = ufa_key if ufa_key in self._raw_values else self.formula_alias(ufa_key)
        raw = (self._raw_values.get(key) or "").strip()
        return raw in {"", "-", "—", "–"}

    def formula_alias(self, token: str) -> str:
        match = re.match(r"^(3\.1 主要会计数据和财务指标)_(.+)_(本年度|上年度|前年度)（份额([一二三四五六])）$", token)
        if not match:
            return token
        table, item, period, share_no = match.groups()
        return f"{table}_（份额{share_no}）_{item}_{period}"

    @property
    def fields(self) -> list[ExtractedField]:
        return self._fields

    @property
    def count(self) -> int:
        return len(self._data)

    @property
    def duplicates(self) -> list[tuple[str, Decimal, Decimal]]:
        return self._duplicates

    @property
    def duplicate_count(self) -> int:
        return len(self._duplicates)
