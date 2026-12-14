"""Channel-C text quote gate helpers.

Pure functions for deciding whether an audit issue survives the quote gate.
"""

import re
from dataclasses import dataclass

QUOTE_MIN_CHARS = 8
QUOTE_LOG_MAX_CHARS = 200

# 外部回写引擎（Task 7）可落盘的拒绝原因全集。
# ``invalid_field`` 与 ``duplicate_in_batch`` 由 Task 7 的字段/批次层产生，
# 在本层冻结以保证枚举完整、不遗漏。
QUOTE_REJECT_REASONS = frozenset({
    "invalid_field",
    "section_not_found",
    "quote_too_short",
    "dropped_quote_mismatch",
    "original_missing",
    "original_not_in_quote",
    "duplicate_in_batch",
})


def normalize_quote_text(text: str) -> str:
    """Collapse Unicode whitespace to a single ASCII space and strip ends."""
    return re.sub(r"\s+", " ", text, flags=re.UNICODE).strip()


def normalize_with_map(text: str) -> tuple[str, list[int]]:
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


def extract_quote(issue: dict) -> str:
    """Return the raw quote string from an issue.

    Preference order:
    1. ``issue["quote"]`` if present.
    2. The text after the last ``原文引用:`` / ``原文引用：`` marker in
       ``issue["description"]``.
    3. Empty string otherwise.
    """
    if "quote" in issue:
        return issue.get("quote") or ""

    description = issue.get("description") or ""
    matches = list(re.finditer(r"原文引用[:：]", description, flags=re.UNICODE))
    if not matches:
        return ""

    return description[matches[-1].end():].strip()


def quote_gate(issue: dict, section_full_text: str) -> tuple[bool, str | None]:
    """Decide whether an issue should be kept based on its quote.

    Returns ``(keep, drop_reason)`` where ``drop_reason`` is one of:
    - ``dropped_no_quote``      -- quote missing or shorter than
      ``QUOTE_MIN_CHARS`` characters.
    - ``dropped_quote_mismatch``-- quote not found in the section text.
    - ``None``                  -- issue passes the gate.

    Matching is strict: after normalizing both quote and section text, the
    normalized quote must be a continuous substring of the normalized section.
    """
    raw_quote = extract_quote(issue)
    normalized_quote = normalize_quote_text(raw_quote)

    if len(normalized_quote) < QUOTE_MIN_CHARS:
        return False, "dropped_no_quote"

    normalized_section = normalize_quote_text(section_full_text)
    if normalized_quote not in normalized_section:
        return False, "dropped_quote_mismatch"

    return True, None


@dataclass(frozen=True)
class QuoteValidationResult:
    """外部 quote 校验结果；偏移缺失时仅降级为 ``None``，不拒绝问题。"""

    ok: bool
    reason: str | None = None
    start_offset: int | None = None
    end_offset: int | None = None


def validate_external_issue_quote(
    section_full_text,
    quote,
    *,
    original=None,
    require_original=False,
) -> QuoteValidationResult:
    """校验外部问题（Task 7 回写引擎）的 quote 并映射回原文偏移。

    拒绝顺序固定：``section_not_found`` -> ``invalid_field``（quote /
    original 类型）-> ``quote_too_short`` -> ``dropped_quote_mismatch`` ->
    ``original_missing`` -> ``original_not_in_quote``。

    偏移映射（``normalize_with_map`` / ``find`` / char_map 边界）失败时
    仅降级为 ``ok=True`` 且两个偏移均为 ``None``；内容校验不在该
    try/except 内，真实编程异常不被吞掉。
    """
    if not isinstance(section_full_text, str):
        return QuoteValidationResult(False, "section_not_found")
    if not isinstance(quote, str):
        return QuoteValidationResult(False, "invalid_field")
    if original is not None and not isinstance(original, str):
        return QuoteValidationResult(False, "invalid_field")
    normalized_quote = normalize_quote_text(quote)
    if len(normalized_quote) < QUOTE_MIN_CHARS:
        return QuoteValidationResult(False, "quote_too_short")
    if normalized_quote not in normalize_quote_text(section_full_text):
        return QuoteValidationResult(False, "dropped_quote_mismatch")
    if require_original and not (isinstance(original, str) and original.strip()):
        return QuoteValidationResult(False, "original_missing")
    if original and normalize_quote_text(original) not in normalized_quote:
        return QuoteValidationResult(False, "original_not_in_quote")
    try:
        normalized_section, char_map = normalize_with_map(section_full_text)
        start = normalized_section.find(normalized_quote)
        last = start + len(normalized_quote) - 1
        if start < 0 or len(char_map) != len(normalized_section) or last >= len(char_map):
            raise IndexError("invalid normalized offset")
        start_offset = char_map[start]
        end_offset = char_map[last] + 1
        if start_offset < 0 or end_offset <= start_offset or end_offset > len(section_full_text):
            raise IndexError("invalid normalized offset")
        return QuoteValidationResult(True, None, start_offset, end_offset)
    except (IndexError, TypeError, ValueError):
        return QuoteValidationResult(True)


def quote_drop_log_fields(issue: dict, reason: str, section_id: str) -> dict:
    """Build log fields for a dropped quote gate decision."""
    raw_quote = extract_quote(issue)
    return {
        "reason": reason,
        "section_id": section_id,
        "quote": raw_quote[:QUOTE_LOG_MAX_CHARS],
    }
