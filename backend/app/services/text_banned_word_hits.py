"""禁用词正则命中 —— 确定性扫描，不经过章节 LLM。"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

from .text_quote_gate import QUOTE_MIN_CHARS

if TYPE_CHECKING:
    from .prompt_assembler import BannedWordItem


def _normalize_with_map(text: str) -> tuple[str, list[int]]:
    """将文本规范化（折叠空白字符）并返回原文字符映射表。

    返回的映射表长度与规范化后文本相同，第 i 项为规范化后第 i 个字符
    在原文中的起始下标。用于把规范化文本中的命中区间映射回原文引用。
    """
    chars: list[str] = []
    indices: list[int] = []
    prev_space = True
    for j, ch in enumerate(text):
        if ch.isspace():
            if not prev_space:
                chars.append(" ")
                indices.append(j)
                prev_space = True
        else:
            chars.append(ch)
            indices.append(j)
            prev_space = False
    # 去除尾部由折叠产生的空格
    if chars and chars[-1] == " ":
        chars.pop()
        indices.pop()
    return "".join(chars), indices


def _expand_quote(
    normalized_text: str,
    start: int,
    end: int,
    char_map: list[int],
    original_text: str,
) -> str:
    """把规范化文本中 [start, end) 的命中区间扩展为 ≥ QUOTE_MIN_CHARS 的引用。

    先在规范化文本中向左右扩展至边界或达到最小长度；再尝试映射回原文。
    若映射失败，返回规范化文本中的扩展结果（ quote gate 后续会处理）。
    """
    # 在规范化文本中向左右扩展
    left = start
    right = end
    while right - left < QUOTE_MIN_CHARS:
        expanded = False
        if left > 0:
            left -= 1
            expanded = True
        if right < len(normalized_text):
            right += 1
            expanded = True
        if not expanded:
            break

    # 尝试映射回原文
    if left < len(char_map) and right > 0:
        try:
            orig_start = char_map[left]
            orig_end = char_map[right - 1] + 1
            return original_text[orig_start:orig_end]
        except IndexError:
            pass
    return normalized_text[left:right]


def iter_banned_word_hits(
    normalized_text: str,
    original_text: str,
    words: tuple[BannedWordItem, ...],
) -> list[dict]:
    """在规范化正文上扫描禁用词，返回问题候选 dict 列表。

    每个禁用词多次命中合并为一条；quote 优先取原文映射，若失败则取
    规范化文本中的扩展片段。quote 长度仍受 quote gate 约束，此处不放宽。
    """
    if not words:
        return []

    normalized_from_orig, char_map = _normalize_with_map(original_text)
    # 若调用方传入的规范化文本与由原文推导不一致，仍用传入文本做匹配，
    # 但 quote 映射可能失效，此时回退到规范化文本片段。
    use_mapping = normalized_text == normalized_from_orig

    hits: list[dict] = []
    for word in words:
        try:
            pattern = re.compile(word.code)
        except re.error:
            fallback = re.escape(word.name or word.code)
            pattern = re.compile(fallback)

        matches = list(pattern.finditer(normalized_text))
        if not matches:
            continue

        first_match = matches[0]
        count = len(matches)
        quote = _expand_quote(
            normalized_text,
            first_match.start(),
            first_match.end(),
            char_map if use_mapping else [],
            original_text,
        )

        description = (
            f"命中禁用词「{word.name}」：{word.content}"
            f"（共命中 {count} 处）\n原文引用：{quote}"
            f" [置信度: 1.00]"
        )

        hits.append({
            "rule_code": word.code,
            "severity": "danger",
            "title": f"禁用词：{word.name}",
            "description": description,
            "dimension": "text_compliance",
            "confidence": 1.0,
            "quote": quote,
        })

    return hits
