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


def quote_drop_log_fields(issue: dict, reason: str, section_id: str) -> dict:
    """Build log fields for a dropped quote gate decision."""
    raw_quote = extract_quote(issue)
    return {
        "reason": reason,
        "section_id": section_id,
        "quote": raw_quote[:QUOTE_LOG_MAX_CHARS],
    }
