"""独立禁用词扫描 —— 零 LLM 确定性扫描，产出带引用与高亮的 IssueCandidate。

从 text_auditor.run_text_audit 内嵌扫描中拆出（Phase 1a Task 2）：
- 来源固定为 ``issue_source="banned_word"``、``element_type="text"``；
- quote 与 highlight_pos（含可用时的原文偏移）随候选一并产出，供高亮消费；
- 不依赖快照 prompt、不经过任何 LLM 调用。
"""

from app.services.prompt_assembler import BannedWordItem
from app.services.rule_models import IssueCandidate
from app.services.text_banned_word_hits import iter_banned_word_hits
from app.services.text_quote_gate import normalize_quote_text, normalize_with_map, quote_gate


def run_banned_word_scan(
    sections: list[dict], *, banned_words: tuple[BannedWordItem, ...]
) -> list[IssueCandidate]:
    """扫描全部章节的禁用词命中，返回确定性 IssueCandidate 列表。"""
    results: list[IssueCandidate] = []
    for section in sections:
        full_text = str(section.get("full_text") or "")
        if len(full_text.strip()) < 50:
            continue
        section_id = str(section.get("id") or "")
        normalized_section, char_map = normalize_with_map(full_text)
        for hit in iter_banned_word_hits(normalized_section, full_text, banned_words):
            quote = hit["quote"]
            passed, _ = quote_gate({"quote": quote}, full_text)
            if not passed:
                continue
            highlight = {"type": "text", "nodeId": section_id, "quote": quote}
            normalized_quote = normalize_quote_text(quote)
            start = normalized_section.find(normalized_quote)
            if (
                start >= 0
                and len(char_map) == len(normalized_section)
                and start + len(normalized_quote) <= len(char_map)
            ):
                end = start + len(normalized_quote) - 1
                highlight["startOffset"] = char_map[start]
                highlight["endOffset"] = char_map[end] + 1
            results.append(IssueCandidate(
                rule_code=hit["rule_code"],
                severity=hit["severity"],
                section_id=section_id,
                title=hit["title"],
                description=hit["description"].rsplit(" [置信度:", 1)[0],
                node_id=section_id,
                issue_source="banned_word",
                element_type="text",
                quote=quote,
                highlight_pos=highlight,
            ))
    return results
