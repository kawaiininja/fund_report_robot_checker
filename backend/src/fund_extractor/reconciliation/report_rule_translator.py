"""以年报钩稽规则为基准，翻译生成中报/季报规则（阶段 B）。

输入：report_canonicals_v1.json（由 scripts/mine_report_canonicals.py 从报告中心
真实抽取数据挖掘生成）+ 年报规则公式。

翻译单位是公式 AST 的 FieldRef token：
- 无 period 前缀的当前侧引用 → 章节映射到目标报告类型，加目标自身前缀
  （中报 → ``中报_``；季报 → ``一季报_`` 等），尾部须在目标表真实尾部集合中命中；
- 去年报_/前年报_ 等年报历史前缀引用 → 原样保留（历史 run 仍是年报，章节不变）；
- 其他历史前缀（中报_/一季报_ 等）→ 人工桶，不机械翻译。

跨期勾稽只翻译连续性子集：当前侧尾部不得含年报专用流量标签
（本年度/上年度/前年度），否则口径不可译。
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path

from .formula_ast import BinaryOp, Equation, Expression, FieldRef, FunctionCall, Number
from .formula_parser import FormulaParseError, FormulaParser
from .report_token import (
    ANNUAL_FLOW_LABEL_RE,
    ANNUAL_HISTORY_PREFIXES,
    PERIOD_PREFIXES,
    QUARTER_PREFIXES,
    ROLLING_WINDOW_RE,
    SHARE_RE,
    norm_body,
    parse_token,
    split_period_prefix,
)


# 年报专用流量期间标签（本年度/上年度/前年度，粘合或分离式均可出现在尾部末尾）
_PERIOD_LABEL_RE = re.compile(r"(本年度|上年度|前年度)(?:（份额[一二三四五六]）)?$")
# 存量/时点语义：尾部以期末标签结尾（上年度末/本期末），或行含 期初/上期期末
# （可比期间列下的「本期期末」= 上年同期末，与年报期末不可比，不在此列）
_STOCK_END_RE = re.compile(r"末(?:（份额[一二三四五六]）)?$")
_STOCK_START_RE = re.compile(r"期初|上期期末")
_NET_ASSET_CHANGE_BODY = "净资产变动表"
# 行标签内嵌合同生效日期（基金合同生效日（2015年5月15日）…）：规则通常不写
# 日期，归一时剥离两侧才能命中；运行时 formula_alias 同样容忍日期括号差异。
_DATE_PAREN_RE = re.compile(r"（\d{4}年\d{1,2}月\d{1,2}日）")


def _current_side_cross_ok(body: str, tail: str) -> bool:
    """跨期规则当前侧引用是否可与去年报（全年度口径）比较。

    - 存量表（资产负债表）/ 期末、期初类标签：可比；
    - 其余以 本年度/上年度/前年度 结尾的流量/可比期间标签：中报口径为
      上年同期（半年），与年报全年度不等，不可比。
    """
    if "资产负债表" in body:
        return True
    if _STOCK_END_RE.search(tail) or _STOCK_START_RE.search(tail):
        return True
    return not _PERIOD_LABEL_RE.search(tail)


def norm_tail(tail: str) -> str:
    """尾部归一：剥离份额标签（引擎 formula_alias 对份额位置本身容错，
    规则写表头份额、抽取数据写尾部份额，比对前需统一）与内嵌日期括号。"""
    text = SHARE_RE.sub("", tail or "")
    text = _DATE_PAREN_RE.sub("", text)
    return "_".join(seg for seg in text.split("_") if seg)

# 规则分类
GENERATED = "可生成"
MISSING_TABLE = "章节缺失"
UNTRANSLATABLE = "口径不可译"
AMBIGUOUS = "歧义"
PARSE_FAILED = "解析失败"

# token 级状态
_T_OK = "ok"
_T_MISSING = "missing_table"
_T_FLOW = "untranslatable_flow"
_T_UNMATCHED = "unmatched_tail"
_T_AMBIGUOUS = "ambiguous"
_T_HISTORY_MANUAL = "history_manual"


def render_expression(expr: Expression, parent_prec: int = 0) -> str:
    """AST → 公式串（按优先级补括号，保证 parse(render(ast)) == ast）。"""
    if isinstance(expr, Number):
        return format(expr.value, "f")
    if isinstance(expr, FieldRef):
        return expr.token
    if isinstance(expr, FunctionCall):
        args = ", ".join(render_expression(a) for a in expr.args)
        return f"{expr.name}({args})"
    if isinstance(expr, BinaryOp):
        prec = 1 if expr.op in "+-" else 2
        # 减/除非结合，右操作数同优先级需加括号
        right_prec = prec + 1 if expr.op in "-/" else prec
        text = (
            f"{render_expression(expr.left, prec)} {expr.op} "
            f"{render_expression(expr.right, right_prec)}"
        )
        return f"({text})" if prec < parent_prec else text
    raise TypeError(f"unknown expression: {type(expr)!r}")


def render_equation(eq: Equation) -> str:
    return f"{render_expression(eq.left)} = {render_expression(eq.right)}"


def transform_field_refs(expr, fn):
    """遍历 AST（含 Equation），用 fn(token) → new_token 重建 FieldRef。"""
    if isinstance(expr, Equation):
        return Equation(transform_field_refs(expr.left, fn),
                        transform_field_refs(expr.right, fn), expr.source)
    if isinstance(expr, FieldRef):
        return FieldRef(fn(expr.token))
    if isinstance(expr, BinaryOp):
        return BinaryOp(expr.op, transform_field_refs(expr.left, fn),
                        transform_field_refs(expr.right, fn))
    if isinstance(expr, FunctionCall):
        return FunctionCall(expr.name, [transform_field_refs(a, fn) for a in expr.args])
    return expr


def collect_field_refs(expr: Expression, out: list[str]) -> None:
    if isinstance(expr, FieldRef):
        out.append(expr.token)
    elif isinstance(expr, BinaryOp):
        collect_field_refs(expr.left, out)
        collect_field_refs(expr.right, out)
    elif isinstance(expr, FunctionCall):
        for arg in expr.args:
            collect_field_refs(arg, out)


@dataclass
class TokenOutcome:
    token: str
    status: str
    note: str = ""


@dataclass
class TranslationResult:
    source_rule_no: str
    rule_sheet: str
    target: str                      # 中报 / 一季报 / 二季报 / 三季报 / 四季报
    source_formula: str
    formula: str | None              # 可生成时为翻译后公式
    classification: str
    reason: str = ""
    token_details: list[dict] = field(default_factory=list)


class RuleTranslator:
    """基于口径映射 JSON 的年报规则翻译器。"""

    def __init__(self, canonicals_path: str | Path):
        payload = json.loads(Path(canonicals_path).read_text(encoding="utf-8"))
        # body_key → entry（含 targets）；尾部桶预归一（去份额标签）
        self._index: dict[str, dict] = {}
        for entry in payload["tables"].values():
            normalized = dict(entry)
            normalized_targets = {}
            for tt, tgt in entry["targets"].items():
                if not tgt:
                    normalized_targets[tt] = None
                    continue
                tgt = dict(tgt)
                tgt["tails"] = {
                    bucket: {norm_tail(t) for t in tails}
                    for bucket, tails in tgt["tails"].items()
                }
                normalized_targets[tt] = tgt
            normalized["targets"] = normalized_targets
            self._index[entry["body_key"]] = normalized
        self._parser = FormulaParser()

    # ------------------------------------------------------------------ API

    def translate(
        self,
        formula: str,
        rule_sheet: str,
        rule_no: str,
        target_type: str,              # 中报 / 季报
        quarter: int | None = None,    # target_type=季报 时必填 1-4
    ) -> TranslationResult:
        if target_type == "季报":
            target_label = QUARTER_PREFIXES[quarter]
        else:
            target_label = target_type

        result = TranslationResult(
            source_rule_no=rule_no, rule_sheet=rule_sheet, target=target_label,
            source_formula=formula, formula=None, classification=PARSE_FAILED,
        )
        try:
            equation = self._parser.parse(formula)
        except FormulaParseError as exc:
            result.reason = f"公式解析失败: {exc}"
            return result

        refs: list[str] = []
        collect_field_refs(equation.left, refs)
        collect_field_refs(equation.right, refs)

        # 跨期规则：连续性前置判定；中报当期规则：6.3 可比期间混用判定
        block_cls, block_reason = "", ""
        if rule_sheet == "跨期勾稽":
            block_reason = self._classify_cross(refs)
            block_cls = UNTRANSLATABLE if block_reason else ""
        elif target_type == "中报":
            block_reason = self._semi_comparative_mixing(refs)
            block_cls = AMBIGUOUS if block_reason else ""

        outcomes: list[TokenOutcome] = []
        for token in refs:
            outcomes.append(self._translate_token(token, target_type, target_label))

        new_equation = transform_field_refs(
            equation,
            lambda tok: self._rebuild_token(tok, target_type, target_label),
        )

        result.token_details = [
            {"token": o.token, "status": o.status, "note": o.note} for o in outcomes
        ]
        result.classification, result.reason = self._classify_rule(
            outcomes, block_cls, block_reason)
        if result.classification == GENERATED:
            result.formula = render_equation(new_equation)
        return result

    # -------------------------------------------------------------- internals

    def _classify_cross(self, refs: list[str]) -> str:
        """跨期规则前置分类；返回空串表示可继续翻译。"""
        for token in refs:
            prefix, rest = split_period_prefix(token)
            if prefix and prefix not in ANNUAL_HISTORY_PREFIXES:
                return f"含非年报历史前缀 {prefix}，需人工处理"
            if not prefix:  # 当前侧
                # 滚动窗口（过去一年/过去六个月…）随报告期平移：中报侧窗口与
                # 年报侧窗口长度不同，机械翻译会产生口径错位（如 G-中报-622）。
                if ROLLING_WINDOW_RE.search(rest):
                    return "当前侧含滚动窗口指标（过去N月/年），口径随报告期平移，不可机械翻译"
                parsed = parse_token(rest)
                if parsed and not _current_side_cross_ok(parsed[1], parsed[2]):
                    return "当前侧为中报可比期间（上年同期半年）口径，与年报全年度不可比"
                if not parsed and ANNUAL_FLOW_LABEL_RE.search(rest):
                    return "当前侧含年报专用流量标签，口径不可译"
        return ""

    def _semi_comparative_mixing(self, refs: list[str]) -> str:
        """当期规则（中报目标）：净资产变动表的上年度/前年度可比期间列
        与其他表混用时口径冲突（该表上年度=上年同期 6 月末，其他表
        上年度末=上年 12 月末），需人工审核；表内自洽检查允许。
        """
        saw_comparative = False
        saw_other_table = False
        for token in refs:
            prefix, rest = split_period_prefix(token)
            if prefix:
                continue
            parsed = parse_token(rest)
            if not parsed:
                continue
            _, body, tail = parsed
            if _NET_ASSET_CHANGE_BODY in body and re.search(
                    r"(上年度|前年度)(?:（份额[一二三四五六]）)?$", tail):
                saw_comparative = True
            elif _NET_ASSET_CHANGE_BODY not in body:
                saw_other_table = True
        if saw_comparative and saw_other_table:
            return "净资产变动表上年度为上年同期口径，跨表比较需人工"
        return ""

    def _translate_token(self, token: str, target_type: str, target_label: str) -> TokenOutcome:
        prefix, rest = split_period_prefix(token)
        if prefix:
            if prefix in ANNUAL_HISTORY_PREFIXES:
                return TokenOutcome(token, _T_OK, "年报历史引用原样保留")
            return TokenOutcome(token, _T_HISTORY_MANUAL, f"历史前缀 {prefix} 需人工")

        parsed = parse_token(rest)
        if not parsed:
            return TokenOutcome(token, _T_OK, "非表引用，直通")
        chapter, body, tail = parsed
        entry = self._index.get(norm_body(body))
        if not entry:
            return TokenOutcome(token, _T_MISSING, "年报快照中无此表")
        tgt = entry["targets"].get(target_type)
        if not tgt:
            return TokenOutcome(token, _T_MISSING,
                                f"{target_type}无对应章节（年报 {chapter}）")
        if tgt["ambiguous_chapter"]:
            return TokenOutcome(token, _T_AMBIGUOUS,
                                f"{target_type}侧章节歧义: {tgt['chapters_seen']}")
        if not tail:
            return TokenOutcome(token, _T_OK)
        tails = tgt["tails"]
        tail_key = norm_tail(tail)
        if tail_key in tails["direct"]:
            return TokenOutcome(token, _T_OK)
        if tail_key in tails["untranslatable_flow"]:
            return TokenOutcome(token, _T_FLOW, "年报专用流量标签，目标无对应列")
        if tail_key in tails["unmatched"]:
            return TokenOutcome(token, _T_UNMATCHED, "尾部在目标表未命中")
        # 尾部是聚合前缀（SUM 按前缀聚合）：检查各桶的前缀匹配
        for bucket, status in (("direct", _T_OK),
                               ("untranslatable_flow", _T_FLOW),
                               ("unmatched", _T_UNMATCHED)):
            if any(t == tail_key or t.startswith(tail_key + "_") for t in tails[bucket]):
                note = "尾部为聚合前缀，直通" if status == _T_OK else "尾部为聚合前缀"
                return TokenOutcome(token, status, note)
        return TokenOutcome(token, _T_AMBIGUOUS, "尾部归属未知（快照覆盖度不足？）")

    def _rebuild_token(self, token: str, target_type: str, target_label: str) -> str:
        prefix, rest = split_period_prefix(token)
        if prefix:
            return token  # 历史引用原样保留
        parsed = parse_token(rest)
        if not parsed:
            return token
        _, body, tail = parsed
        entry = self._index.get(norm_body(body))
        tgt = entry["targets"].get(target_type) if entry else None
        if not tgt:
            return token
        # 用目标报告的真实表名（同义词/时间状语措辞可能不同），保留源份额标签
        tgt_body = tgt["table"].split(" ", 1)[1] if " " in tgt["table"] else tgt["table"]
        share = SHARE_RE.search(body)
        head = f"{tgt['chapter']} {tgt_body}{share.group(0) if share else ''}"
        return f"{target_label}_{head}_{tail}" if tail else f"{target_label}_{head}"

    @staticmethod
    def _classify_rule(outcomes: list[TokenOutcome], block_cls: str,
                       block_reason: str) -> tuple[str, str]:
        if block_reason:
            return block_cls, block_reason
        priority = (
            (_T_HISTORY_MANUAL, AMBIGUOUS),
            (_T_AMBIGUOUS, AMBIGUOUS),
            (_T_MISSING, MISSING_TABLE),
            (_T_FLOW, UNTRANSLATABLE),
            (_T_UNMATCHED, UNTRANSLATABLE),
        )
        for status, cls in priority:
            notes = [o.note for o in outcomes if o.status == status]
            if notes:
                label = "尾部未命中" if status == _T_UNMATCHED else notes[0]
                return cls, f"{label}（{len(notes)} 处）"
        return GENERATED, ""
