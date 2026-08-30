"""Pipeline Channel-C candidate helpers.

C 候选判定、L 复核结果过滤、审文完成 verdict 文案组合。
"""


def is_channel_c_candidate(candidate) -> bool:
    """判定候选是否来自文字/AI 审核通道（Channel C）。

    C 候选 = issue_source == "ai_audit" OR rule_code 以 TEXT- 开头。
    """
    issue_source = getattr(candidate, "issue_source", None)
    rule_code = getattr(candidate, "rule_code", None) or ""
    return issue_source == "ai_audit" or str(rule_code).startswith("TEXT-")


def c_rule_description(candidate) -> str:
    """为 C 候选构造 LLM filter prompt 中的规则描述。

    优先使用候选的 l_rule_description；否则 title + "\\n" + description。
    截断到 1000 字（与 _llm_review_item prompt 预算对齐）。
    """
    l_desc = getattr(candidate, "l_rule_description", None)
    if l_desc:
        text = str(l_desc)
    else:
        title = getattr(candidate, "title", "") or ""
        description = getattr(candidate, "description", "") or ""
        text = f"{title}\n{description}"
    return text[:1000]


def should_persist_after_review(
    *, candidate, review_result, llm_review_enabled: bool
) -> tuple[bool, str]:
    """根据 L 复核结果判定 C 候选是否应入库/保留。

    返回 (persist, skip_reason)。
    skip_reason: "" / "l_false" / "l_unreviewed"
    """
    if not is_channel_c_candidate(candidate):
        # 非 C 候选保持原有行为：始终保留
        return True, ""

    if not llm_review_enabled:
        # L 未开启：C 候选直接保留
        return True, ""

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
