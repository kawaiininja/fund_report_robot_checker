"""
禁用词正则命中单元测试 —— 纯函数，不依赖 LLM。
"""

import pytest

from app.services.prompt_assembler import BannedWordItem
from app.services.text_banned_word_hits import iter_banned_word_hits


def test_literal_hit_merged():
    words = (BannedWordItem(code="保本", name="保本", content="禁用承诺", sort_order=0),)
    hits = iter_banned_word_hits("本产品保本保本", "本产品保本保本", words)
    assert len(hits) == 1
    assert hits[0]["rule_code"] == "保本"
    assert hits[0]["quote"]
    assert "2" in hits[0]["description"]


def test_no_hit():
    words = (BannedWordItem(code="保本", name="保本", content="禁用承诺", sort_order=0),)
    hits = iter_banned_word_hits("本产品收益波动", "本产品收益波动", words)
    assert hits == []


def test_multiple_words_separate_issues():
    words = (
        BannedWordItem(code="保本", name="保本", content="禁用承诺", sort_order=0),
        BannedWordItem(code="稳赚", name="稳赚", content="暗示无风险", sort_order=1),
    )
    hits = iter_banned_word_hits("本产品保本稳赚", "本产品保本稳赚", words)
    assert len(hits) == 2
    rule_codes = {h["rule_code"] for h in hits}
    assert rule_codes == {"保本", "稳赚"}


def test_invalid_regex_fallback():
    words = (BannedWordItem(code="(invalid", name="稳赚", content="禁用", sort_order=0),)
    hits = iter_banned_word_hits("稳赚", "稳赚", words)
    assert len(hits) == 1
    assert hits[0]["rule_code"] == "(invalid"


def test_short_quote_expansion():
    words = (BannedWordItem(code="保", name="保", content="禁用单字", sort_order=0),)
    hits = iter_banned_word_hits("本基金保证收益稳定", "本基金保证收益稳定", words)
    assert len(hits) == 1
    assert len(hits[0]["quote"]) >= 8


def test_quote_from_original_text_mapping():
    original = "本  产品\n保本保收益"
    normalized = "本 产品 保本保收益"
    words = (BannedWordItem(code="保本", name="保本", content="禁用承诺", sort_order=0),)
    hits = iter_banned_word_hits(normalized, original, words)
    assert len(hits) == 1
    assert "保本" in hits[0]["quote"]


def test_description_contains_reason_and_count():
    words = (BannedWordItem(code="保本", name="保本", content="承诺本金安全", sort_order=0),)
    hits = iter_banned_word_hits("保本保本", "保本保本", words)
    assert len(hits) == 1
    desc = hits[0]["description"]
    assert "承诺本金安全" in desc
    assert "2" in desc


def test_word_code_used_as_regex():
    # code 是合法正则，按正则语义匹配
    words = (BannedWordItem(code=r"保[本证]", name="保本/保证", content="禁用承诺", sort_order=0),)
    hits = iter_banned_word_hits("本产品保证收益", "本产品保证收益", words)
    assert len(hits) == 1
    assert hits[0]["rule_code"] == r"保[本证]"


def test_empty_words_returns_empty():
    hits = iter_banned_word_hits("任意文本", "任意文本", ())
    assert hits == []
