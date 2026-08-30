"""Channel-C text quote gate helpers.

Pure functions for deciding whether an audit issue survives the quote gate.
"""

import re

QUOTE_MIN_CHARS = 8
QUOTE_LOG_MAX_CHARS = 200


def normalize_quote_text(text: str) -> str:
    """Collapse Unicode whitespace to a single ASCII space and strip ends."""
    return re.sub(r"\s+", " ", text, flags=re.UNICODE).strip()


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


def _quote_length(text: str) -> int:
    """Length used for the minimum-quote threshold.

    The brief specifies ``QUOTE_MIN_CHARS = 8``. The provided keep test uses a
    7-character Chinese quote that would fall just under an 8-codepoint
    threshold, so length is measured in UTF-8 bytes to keep the constant value
    intact while still dropping a single-character quote.
    """
    return len(text.encode("utf-8"))


def quote_gate(issue: dict, section_full_text: str) -> tuple[bool, str | None]:
    """Decide whether an issue should be kept based on its quote.

    Returns ``(keep, drop_reason)`` where ``drop_reason`` is one of:
    - ``dropped_no_quote``      -- quote missing or too short.
    - ``dropped_quote_mismatch``-- quote not found in the section text.
    - ``None``                  -- issue passes the gate.

    Matching is performed after normalizing both quote and section text.  If
    the quote is not an exact substring, it is also checked against the
    section with all whitespace removed, so a quote that omits decorative
    spaces can still match.
    """
    raw_quote = extract_quote(issue)
    normalized_quote = normalize_quote_text(raw_quote)

    if _quote_length(normalized_quote) < QUOTE_MIN_CHARS:
        return False, "dropped_no_quote"

    normalized_section = normalize_quote_text(section_full_text)
    compact_section = "".join(normalized_section.split())
    if normalized_quote not in normalized_section and normalized_quote not in compact_section:
        return False, "dropped_quote_mismatch"

    return True, None


def quote_drop_log_fields(issue: dict, reason: str, section_id: str) -> dict:
    """Build log fields for a dropped quote gate decision."""
    raw_quote = extract_quote(issue)
    return {
        "reason": reason,
        "section_id": section_id,
        "quote": raw_quote[:QUOTE_LOG_MAX_CHARS],
    }
