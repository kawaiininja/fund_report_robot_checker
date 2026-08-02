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


# 自期间前缀：公式 token 常带"一季报_X"等前缀指向当前报告字段，
# 但 ufa_field_value.ufa_address 不含此前缀。定位时需剥离兜底。
# 跨期前缀（去年报/前年报/去年年报/前年年报）不在此列：它们指向历史报告字段，
# 当前报告的 by_key 中本就没有，剥也无用。
_SELF_PERIOD_PREFIXES = (
    "一季报",
    "二季报",
    "三季报",
    "四季报",
    "1季度报",
    "2季度报",
    "3季度报",
    "4季度报",
    "中报",
)


def _strip_self_period_prefix(token: str) -> str | None:
    """剥掉 token 的自期间前缀，返回剩余部分；不匹配返回 None。"""
    for prefix in _SELF_PERIOD_PREFIXES:
        head = f"{prefix}_"
        if token.startswith(head):
            return token[len(head):]
    return None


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

    by_key: dict[str, object] = {}
    for f in fields:
        key = _norm(f.ufa_address)
        if key not in by_key:
            by_key[key] = f

    # formula_alias 的份额重排/期间别名/章节重映射等分支以 _field_keys 为守卫，
    # 空 store 下永不命中（如 UFA-10：3.1 份额尾缀 token 原样返回 → 定位失败）。
    # 灌入与引擎求值同一份字段键，使定位解析与求值解析保持一致。
    alias_store = UFAStore()
    alias_store._field_keys = set(by_key)

    items: list[dict] = []
    for token in tokens:
        norm_token = _norm(token)
        field = by_key.get(norm_token)
        if field is None:
            field = by_key.get(_norm(alias_store.formula_alias(norm_token)))
        if field is None:
            # 剥自期间前缀兜底：季报公式常带 "一季报_" 前缀，但 ufa_address 无前缀
            stripped = _strip_self_period_prefix(norm_token)
            if stripped:
                field = by_key.get(stripped)
                if field is None:
                    field = by_key.get(_norm(alias_store.formula_alias(stripped)))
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
