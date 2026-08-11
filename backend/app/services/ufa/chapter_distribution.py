"""Channel U「通过」稽核结果按报告章节（表）分布统计。

章节来自公式左侧 FieldRef token（`parse_token` → chapter + table_body），
与 UFA 字段地址口径一致；无法解析的归入「未分类」。
仅统计通过项（pass / passed / match / tolerance / success）。
"""

from __future__ import annotations

from typing import Any, Iterable

from fund_extractor.reconciliation.report_token import parse_token

from app.services.recon_left_items import collect_left_tokens

UNCLASSIFIED_CHAPTER = ""
UNCLASSIFIED_LABEL = "未分类"

_PASSED_STATUSES = frozenset({"pass", "passed", "match", "tolerance", "success"})


def _chapter_sort_key(chapter: str) -> tuple:
    if not chapter:
        return (9999,)
    parts: list[int] = []
    for p in chapter.split("."):
        try:
            parts.append(int(p))
        except ValueError:
            parts.append(9999)
    return tuple(parts)


def is_passed_status(status: str) -> bool:
    return (status or "").lower() in _PASSED_STATUSES


def derive_chapter_from_formula(formula: str) -> tuple[str, str]:
    """从公式左侧首个可解析 token 得到 (chapter, label)。

    label 形如 ``7.4.7.7 未分配利润``；解析失败返回 ``("", "未分类")``。
    """
    tokens = collect_left_tokens(formula or "")
    for token in tokens:
        parsed = parse_token(token)
        if not parsed:
            continue
        chapter, table_body, _tail = parsed
        label = f"{chapter} {table_body}".strip()
        return chapter, label or UNCLASSIFIED_LABEL
    return UNCLASSIFIED_CHAPTER, UNCLASSIFIED_LABEL


def build_passed_chapter_distribution(
    results: Iterable[Any],
) -> list[dict[str, Any]]:
    """统计通过项在各章节的分布。

    每项：``{chapter, label, count}``，按章节号排序，「未分类」置末。
    忽略 ``UFA-EXTRACT*`` 诊断规则与非通过状态。
    """
    buckets: dict[str, dict[str, Any]] = {}
    for row in results:
        rule_code = getattr(row, "rule_code", "") or ""
        if rule_code.startswith("UFA-EXTRACT"):
            continue
        if not is_passed_status(getattr(row, "status", "") or ""):
            continue
        chapter, label = derive_chapter_from_formula(getattr(row, "formula", "") or "")
        if label not in buckets:
            buckets[label] = {"chapter": chapter, "label": label, "count": 0}
        buckets[label]["count"] += 1

    items = list(buckets.values())
    items.sort(
        key=lambda item: (
            item["label"] == UNCLASSIFIED_LABEL,
            _chapter_sort_key(item["chapter"]),
            item["label"],
        )
    )
    return items
