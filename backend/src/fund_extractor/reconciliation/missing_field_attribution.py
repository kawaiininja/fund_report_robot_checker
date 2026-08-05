"""field_missing 归因（原文证据法）：判定缺失字段在源报告中是否有披露。

纯函数模块，无 DB 访问。检索语料由调用方以字符串形式提供。

误判方向约定：任何不确定情形（空前缀/空语料/空搜索词）由调用方保守保留，
本模块仅在证据充分时返回 "无披露"。
"""

from __future__ import annotations

import re
from dataclasses import dataclass

# 条目词通用段停用表（GPT 审核 5.2 固化）。
# 与下方 LEADING_GENERIC_PREFIXES 互有重叠是有意的：前者作用于 "_" 切分后的
# 条目段，后者作用于表级词的开头；修改任一张表时同步检查另一张（审核 二.4）。
GENERIC_SEGMENTS = frozenset({
    "本年度", "上年度", "前年度", "本期", "上期", "本年", "上年",
    "合计", "小计", "其中",
    "（元）", "公允价值（元）", "公允价值", "金额", "数量",
})

# 表级词前导通用前缀（用于生成检索变体 2）
LEADING_GENERIC_PREFIXES = ("报告期末", "期末", "报告期内", "本期")

# 公式前缀 → 引擎 canonical 前缀。
# 与 engine.ReconciliationEngine.CROSS_PERIOD_PREFIX_ALIASES 保持一致（审核 二.4）；
# 另含 canonical 自身的恒等映射，供 split/映射统一查表。
PREFIX_ALIAS_TO_CANONICAL = {
    "去年报": "去年年报",
    "前年报": "前年年报",
    "四季报": "4季度报",
    "三季报": "3季度报",
    "二季报": "2季度报",
    "一季报": "1季度报",
    "去年年报": "去年年报",
    "前年年报": "前年年报",
    "中报": "中报",
    "4季度报": "4季度报",
    "3季度报": "3季度报",
    "2季度报": "2季度报",
    "1季度报": "1季度报",
}

_SHARE_SUFFIX_RE = re.compile(r"^（份额[一二三四五六七八九十]）$")
_SECTION_NO_RE = re.compile(r"^\d+(\.\d+)*\s*")
_WS_PIPE_RE = re.compile(r"[\s|]+")


@dataclass(frozen=True)
class SearchTerms:
    table_term: str
    item_terms: tuple[str, ...]


def split_field_token(token: str) -> tuple[str | None, str]:
    """剥离字段 token 的跨期/本期前缀，返回 (prefix, 裸地址)。"""
    for prefix in sorted(PREFIX_ALIAS_TO_CANONICAL, key=len, reverse=True):
        if token.startswith(prefix + "_"):
            return prefix, token[len(prefix) + 1:]
    return None, token


def extract_search_terms(bare_address: str) -> SearchTerms:
    """裸地址 → 两级搜索词：首段为表级词，其余非通用段为条目词。"""
    text = _SECTION_NO_RE.sub("", bare_address or "").strip()
    segments = [s.strip() for s in text.split("_") if s.strip()]
    if not segments:
        return SearchTerms("", ())
    item_terms = tuple(s for s in segments[1:] if not _is_generic_segment(s))
    return SearchTerms(segments[0], item_terms)


def normalize_search_text(text: str | None) -> str:
    """归一化检索语料/搜索词：去全部空白与 markdown 表格竖线。"""
    return _WS_PIPE_RE.sub("", text or "")


def table_term_variants(table_term: str) -> list[str]:
    """表级词检索变体：全词 → 去前导通用前缀 → 核心词去「境内/境外」。"""
    variants: list[str] = []
    core = table_term
    for prefix in LEADING_GENERIC_PREFIXES:
        if core.startswith(prefix) and len(core) > len(prefix):
            core = core[len(prefix):]
            break
    no_region = core.replace("境内", "").replace("境外", "")
    for candidate in (table_term, core, no_region):
        if candidate and candidate not in variants:
            variants.append(candidate)
    return variants


def field_is_disclosed(terms: SearchTerms, corpus_norm: str) -> bool:
    """字段是否"源报告有披露"。

    表级词命中 且（无条目词 或 任一条目词命中）→ True。
    空表级词无法判定，保守返回 True（调用方据此保留问题）。
    corpus_norm 必须已经过 normalize_search_text。
    """
    if not terms.table_term:
        return True
    if not corpus_norm:
        return False
    table_hit = any(
        normalize_search_text(variant) in corpus_norm
        for variant in table_term_variants(terms.table_term)
    )
    if not table_hit:
        return False
    if not terms.item_terms:
        return True
    return any(
        normalize_search_text(item) in corpus_norm for item in terms.item_terms
    )


def _is_generic_segment(segment: str) -> bool:
    return segment in GENERIC_SEGMENTS or bool(_SHARE_SUFFIX_RE.fullmatch(segment))
