from app.services.text_quote_gate import (
    extract_quote,
    normalize_quote_text,
    quote_drop_log_fields,
    quote_gate,
)


def test_normalize_folds_whitespace():
    assert normalize_quote_text("甲　乙\n丙") == "甲 乙 丙"


def test_extract_from_json_field():
    assert extract_quote({"quote": "净值收益率", "description": "x"}) == "净值收益率"


def test_extract_from_description_suffix():
    desc = "问题说明\n原文引用: 本基金份额净值"
    assert extract_quote({"description": desc}) == "本基金份额净值"


def test_drop_empty_and_short():
    body = "abcdefghij" * 10
    keep, reason = quote_gate({"quote": ""}, body)
    assert keep is False and reason == "dropped_no_quote"
    keep, reason = quote_gate({"quote": "短"}, body)
    assert keep is False and reason == "dropped_no_quote"


def test_drop_mismatch():
    keep, reason = quote_gate({"quote": "这段话不在正文里啊啊"}, "完全不同的章节正文内容足够长")
    assert keep is False and reason == "dropped_quote_mismatch"


def test_keep_substring_after_normalize():
    # Body normalizes to "本期 净值收益率为 3%"; the quote must appear verbatim.
    body = "本期  净值收益率为 3%"
    keep, reason = quote_gate({"quote": "本期 净值收益率"}, body)
    assert keep is True and reason is None


def test_drop_seven_char_quote_as_too_short():
    # A 7-character Chinese quote is below QUOTE_MIN_CHARS (8).
    keep, reason = quote_gate({"quote": "本期净值收益率"}, "本期净值收益率为3%")
    assert keep is False and reason == "dropped_no_quote"


def test_drop_log_keeps_raw_quote_and_section():
    fields = quote_drop_log_fields(
        {"quote": "原始quote"}, "dropped_quote_mismatch", "sec4"
    )
    assert fields["reason"] == "dropped_quote_mismatch"
    assert fields["section_id"] == "sec4"
    assert "原始quote" in fields["quote"]
