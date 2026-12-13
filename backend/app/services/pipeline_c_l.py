"""Pipeline Channel-C candidate helpers.

C 候选判定、L 复核结果过滤、审文完成 verdict 文案组合、quote 闸门过滤。
"""

import logging

from .text_quote_gate import quote_drop_log_fields, quote_gate

logger = logging.getLogger(__name__)


def is_channel_c_candidate(candidate) -> bool:
    """判定候选是否来自文字/AI 审核通道（Channel C）。

    C 候选 = issue_source == "ai_audit" OR rule_code 以 TEXT- 开头；
    确定性禁用词扫描（banned_word）永不计入 C 通道。
    """
    if getattr(candidate, "issue_source", None) == "banned_word":
        return False
    issue_source = getattr(candidate, "issue_source", None)
    rule_code = getattr(candidate, "rule_code", None) or ""
    return issue_source == "ai_audit" or str(rule_code).startswith("TEXT-")


def apply_quote_gate(candidates: list, sections_by_id: dict[str, str]) -> list:
    """C 候选过 quote 闸门；非 C 原样保留。丢弃打 info 日志。

    Parameters
    ----------
    candidates: list
        IssueCandidate 列表。
    sections_by_id: dict[str, str]
        section_id -> full_text 映射。

    Returns
    -------
    list
        通过闸门的候选列表（保持输入顺序）。
    """
    kept = []
    for candidate in candidates:
        if not is_channel_c_candidate(candidate):
            kept.append(candidate)
            continue

        section_id = getattr(candidate, "section_id", None) or ""
        section_text = sections_by_id.get(section_id, "")
        # 新增 quote 字段后，None/空白引用必须丢弃，才能回退 description 的「原文引用」
        issue_dict = candidate.model_dump(exclude_none=True)
        if not str(issue_dict.get("quote") or "").strip():
            issue_dict.pop("quote", None)
        keep, drop_reason = quote_gate(issue_dict, section_text)
        if keep:
            kept.append(candidate)
        else:
            logger.info(
                "quote_gate dropped %s",
                quote_drop_log_fields(issue_dict, drop_reason, section_id),
            )
    return kept


def c_rule_description(candidate) -> str:
    """为 C 候选构造 LLM filter prompt 中的规则描述。

    优先使用候选的 l_rule_description；否则 title + "\\n" + description。
    截断到 1000 字（与 _llm_review_item prompt 预算对齐）。
    """
    l_desc = getattr(candidate, "l_rule_description", None)
    if l_desc is not None:
        text = str(l_desc)
    else:
        title = getattr(candidate, "title", "") or ""
        description = getattr(candidate, "description", "") or ""
        text = f"{title}\n{description}"
    return text[:1000]


def should_persist_after_review(
    *, candidate, review_result, llm_review_enabled: bool, llm_failed: bool = False
) -> tuple[bool, str]:
    """根据 L 复核结果判定候选是否应入库/保留。

    返回 (persist, skip_reason)。
    skip_reason: "" / "l_false" / "l_unreviewed"

    语义：
    - 非 C 候选保持 2026-07-29 语义：L 未开启、L 运行失败或返回任意 dict
      （含 confirmed=true / unreviewed）时均保留；仅当 L 成功运行并明确
      返回 confirmed=false（review_result is None）时不入库。
    - C 候选：L 未开启时保留；L 开启后只有 confirmed=true 才入库；
      L 运行失败时按未复核处理，不入库。
    """
    if getattr(candidate, "issue_source", None) == "banned_word":
        # 确定性禁用词扫描结果：与 L 复核结果无关，始终保留
        return True, ""
    if not is_channel_c_candidate(candidate):
        if not llm_review_enabled or llm_failed or isinstance(review_result, dict):
            return True, ""
        # L 成功运行且返回 confirmed=false
        return False, ""

    if not llm_review_enabled:
        # L 未开启：C 候选直接保留
        return True, ""

    if llm_failed:
        # L 运行失败：C 候选按未复核处理，不入库
        return False, "l_unreviewed"

    if review_result is None:
        # LLM 明确否决（confirmed=False 在 runtime 层被翻译为 None）
        return False, "l_false"

    if review_result.get("unreviewed") is True:
        # LLM 已复核但未返回确认（confirmed=None / 超时）
        return False, "l_unreviewed"

    return True, ""


def compose_audit_verdict(
    *, saved_count: int, text_failed: bool, llm_failed: bool, unreviewed_c: int
) -> str:
    """组合审文完成后的 verdict 横幅文案。

    优先级：文字审核未完成 > LLM 复核未完成 > {m} 条未获复核 > 正常句。
    """
    n = saved_count
    if text_failed:
        return f"审文完成，待人工复核；文字审核未完成，发现 {n} 个问题"
    if llm_failed:
        return f"审文完成，待人工复核；LLM 复核未完成，文字问题未纳入待办，发现 {n} 个问题"
    if unreviewed_c > 0:
        return f"审文完成，待人工复核；{unreviewed_c} 条文字问题未获复核未纳入待办，发现 {n} 个问题"
    return f"审文完成，待人工复核，发现 {n} 个问题"
