"""钩稽公式左侧数据项解析：公式 → FieldRef token → UFAFieldValue 定位信息。"""

from __future__ import annotations

import re
from typing import Iterable

from fund_extractor.reconciliation.formula_ast import (
    BinaryOp,
    Expression,
    FieldRef,
    FormulaParseError,
    FunctionCall,
)
from fund_extractor.reconciliation.formula_parser import FormulaParser


def _norm(key: str) -> str:
    """与 UFAStore._norm 一致：压缩连续空白。"""
    return re.sub(r"\s+", " ", key or "").strip()


def collect_left_tokens(formula: str) -> list[str]:
    """收集公式等号左侧的 FieldRef token（按出现顺序去重）。解析失败返回 []。"""
    try:
        equation = FormulaParser().parse(formula or "")
    except (FormulaParseError, ValueError):
        return []

    tokens: list[str] = []

    def walk(expr: Expression) -> None:
        if isinstance(expr, FieldRef):
            if expr.token not in tokens:
                tokens.append(expr.token)
        elif isinstance(expr, BinaryOp):
            walk(expr.left)
            walk(expr.right)
        elif isinstance(expr, FunctionCall):
            for arg in expr.args:
                walk(arg)

    walk(equation.left)
    return tokens


def resolve_left_items(formula: str, fields: Iterable) -> list[dict]:
    """把公式左侧 token 解析为原文定位明细。

    fields: UFAFieldValue 行（需有 ufa_address/raw_value/source_table_index/
    source_row/source_col 属性）。查不到的 token（聚合项、缺失字段）跳过。
    """
    tokens = collect_left_tokens(formula)
    if not tokens:
        return []

    from fund_extractor.ufa.store import UFAStore  # 延迟导入，避免无依赖场景代价

    alias_store = UFAStore()  # 仅用于 formula_alias（前缀/PREFIX_MAP 别名）
    by_key: dict[str, object] = {}
    for f in fields:
        key = _norm(f.ufa_address)
        if key not in by_key:
            by_key[key] = f

    items: list[dict] = []
    for token in tokens:
        field = by_key.get(_norm(token))
        if field is None:
            field = by_key.get(_norm(alias_store.formula_alias(token)))
        if field is None:
            continue
        items.append({
            "ufa_key": field.ufa_address,
            "table_index": field.source_table_index,
            "row": field.source_row,
            "col": field.source_col,
            "cell_text": field.raw_value or "",
        })
    return items
