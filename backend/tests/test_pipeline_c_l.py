from types import SimpleNamespace

from app.services.pipeline_c_l import (
    compose_audit_verdict,
    is_channel_c_candidate,
    should_persist_after_review,
)


def test_is_c_by_source_or_text_prefix():
    assert is_channel_c_candidate(SimpleNamespace(issue_source="ai_audit", rule_code="X"))
    assert is_channel_c_candidate(SimpleNamespace(issue_source=None, rule_code="TEXT-DIS-sec1"))
    assert not is_channel_c_candidate(SimpleNamespace(issue_source="data_validator", rule_code="DB-COMPLETE-001"))


def test_c_true_persists_when_l_on():
    c = SimpleNamespace(issue_source="ai_audit", rule_code="TEXT-A")
    persist, reason = should_persist_after_review(
        candidate=c, review_result={"ai_suggestion": "ok", "skip": False}, llm_review_enabled=True
    )
    assert persist is True and reason == ""


def test_c_false_and_unreviewed_drop_when_l_on():
    c = SimpleNamespace(issue_source="ai_audit", rule_code="TEXT-A")
    persist, reason = should_persist_after_review(
        candidate=c, review_result=None, llm_review_enabled=True
    )
    assert persist is False and reason == "l_false"
    persist, reason = should_persist_after_review(
        candidate=c,
        review_result={"unreviewed": True, "ai_suggestion": "[未复核] x", "skip": False},
        llm_review_enabled=True,
    )
    assert persist is False and reason == "l_unreviewed"


def test_b_unreviewed_still_persists():
    b = SimpleNamespace(issue_source="data_validator", rule_code="DB-COMPLETE-001")
    persist, reason = should_persist_after_review(
        candidate=b,
        review_result={"unreviewed": True, "skip": False},
        llm_review_enabled=True,
    )
    assert persist is True


def test_non_c_false_drops_when_l_ran():
    """非 C 候选：L 成功并返回 confirmed=false 时不入库（保持 2026-07-29 语义）。"""
    b = SimpleNamespace(issue_source="data_validator", rule_code="DB-COMPLETE-001")
    persist, reason = should_persist_after_review(
        candidate=b,
        review_result=None,
        llm_review_enabled=True,
    )
    assert persist is False


def test_non_c_persists_when_l_failed():
    """非 C 候选：L 运行失败时保留原有行为，仍入库。"""
    b = SimpleNamespace(issue_source="data_validator", rule_code="DB-COMPLETE-001")
    persist, reason = should_persist_after_review(
        candidate=b,
        review_result=None,
        llm_review_enabled=True,
        llm_failed=True,
    )
    assert persist is True


def test_c_drops_when_l_failed():
    """C 候选：L 运行失败时按未复核处理，不入库。"""
    c = SimpleNamespace(issue_source="ai_audit", rule_code="TEXT-A")
    persist, reason = should_persist_after_review(
        candidate=c,
        review_result=None,
        llm_review_enabled=True,
        llm_failed=True,
    )
    assert persist is False and reason == "l_unreviewed"


def test_c_persists_when_l_off():
    c = SimpleNamespace(issue_source="ai_audit", rule_code="TEXT-A")
    persist, reason = should_persist_after_review(
        candidate=c, review_result={"ai_suggestion": None, "skip": False}, llm_review_enabled=False
    )
    assert persist is True


def test_verdict_priority():
    assert "文字审核未完成" in compose_audit_verdict(
        saved_count=3, text_failed=True, llm_failed=True, unreviewed_c=2
    )
    assert "LLM 复核未完成" in compose_audit_verdict(
        saved_count=3, text_failed=False, llm_failed=True, unreviewed_c=2
    )
    assert "2 条文字问题未获复核" in compose_audit_verdict(
        saved_count=3, text_failed=False, llm_failed=False, unreviewed_c=2
    )
    assert compose_audit_verdict(
        saved_count=3, text_failed=False, llm_failed=False, unreviewed_c=0
    ) == "审文完成，待人工复核，发现 3 个问题"
