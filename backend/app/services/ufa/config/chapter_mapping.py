"""Table-name normalization for fund registry collection comparison.

Handles three levels of normalization so registry-expected table names
match extractor-produced category names:

1. Share suffix stripping  —  "3.2.1 ...（份额一）" → "3.2.1 ..."
2. Chapter number remapping — "7.4.7.7" → "6.4.7.7" for 中报
3. Table name alias mapping — "3.1 主要财务指标" → "3.1 主要会计数据和财务指标"
"""

import re

# Pattern matching share suffixes: （份额一）, （份额六）, etc.
_SHARE_SUFFIX_RE = re.compile(r"[（(]份额[一二三四五六][）)]")

# Chapter number prefix mappings inherited from fund_extractor.
# Annual → Semi-annual: section 7 (notes) → 6, section 8 → 7, etc.
_ANNUAL_TO_SEMI: dict[str, str] = {
    "7.": "6.",
    "8.": "7.",
    "9.": "8.",
    "10": "9",
}

# Annual → Quarterly
_ANNUAL_TO_QUARTERLY: dict[str, str] = {
    "2.1": "2",
    "3.1": "3.1",
    "8.": "5.",
}

# Common table name aliases: registry short name → extractor full name prefix.
# Used as a fallback when exact match fails after share-suffix and chapter
# remapping have already been applied.
_TABLE_NAME_ALIASES: dict[tuple[str, str], str] = {
    # 3.1 table: registry uses short name, extractor keeps full document title
    ("3.1 主要财务指标", ""): "3.1 主要会计数据和财务指标",
}


def normalize_collected_table(name: str, report_type: str) -> str:
    """Normalize a registry-expected table name so it can match extracted
    category names from the fund_extractor output.

    Steps (in order):
      1. Strip whitespace.
      2. Remove share suffix, e.g. （份额二）.
      3. Apply chapter number remapping based on report_type.
      4. Apply known table name aliases.
    """
    name = (name or "").strip()

    # Step 1: strip share suffix
    name_no_share = _SHARE_SUFFIX_RE.sub("", name).strip()

    # Step 2: chapter number remapping
    name_remapped = _apply_chapter_remapping(name_no_share, report_type)

    return name_remapped


def normalize_collected_table_fuzzy(
    name: str,
    report_type: str,
    extracted_categories: set[str],
) -> str | None:
    """Like normalize_collected_table but returns the actual matched category
    from the extracted set when an alias matches.  Returns None when no
    category matches after all normalisation steps.

    This is the recommended entry point for collection-table comparison:
    it bridges the gap between registry short names and extractor full names.
    """
    norm = normalize_collected_table(name, report_type)
    if norm in extracted_categories:
        return norm

    # Try known aliases
    alias = _TABLE_NAME_ALIASES.get((norm, ""))
    if alias is not None and alias in extracted_categories:
        return alias

    # Fuzzy: prefix match with extracted categories
    for cat in extracted_categories:
        if cat.startswith(norm) or norm.startswith(cat):
            return cat

    return None


def _apply_chapter_remapping(name: str, report_type: str) -> str:
    """Remap chapter numbers for the given report type.

    For 中报: 7.x → 6.x, 8.x → 7.x, 9.x → 8.x, 10x → 9x
    For 季报: 2.1 → 2, 3.1 → 3.1, 8.x → 5.x
    """
    if report_type == "中报":
        mapping = _ANNUAL_TO_SEMI
    elif report_type == "季报":
        mapping = _ANNUAL_TO_QUARTERLY
    else:
        return name

    for annual_prefix, target_prefix in mapping.items():
        if name.startswith(annual_prefix):
            return target_prefix + name[len(annual_prefix):]
    return name
