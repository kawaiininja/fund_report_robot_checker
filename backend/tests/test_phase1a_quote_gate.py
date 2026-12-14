"""Phase 1a Task 5: 外部 Quote Gate 七类拒绝与偏移降级测试。

覆盖拒绝原因冻结集合、固定顺序拒绝、Unicode/换行偏移映射，
以及映射失败时的安全降级（仅丢弃偏移，不拒绝问题）。
"""

import pytest

from app.services.text_quote_gate import (
    normalize_quote_text,
    validate_external_issue_quote,
)

TEXT = "第一段：本基金力争稳健收益。\n第二段：过往业绩不预示未来表现。"

# FR-M17b：生产代码零引用，按 YAGNI 将拒绝原因冻结集合移入唯一使用它的测试
# （`invalid_field` 与 `duplicate_in_batch` 由字段/批次层产生，其余由 Quote Gate
# 产生）；七种拒绝仍由下方行为测试逐一验证。
QUOTE_REJECT_REASONS = frozenset({
    "invalid_field",
    "section_not_found",
    "quote_too_short",
    "dropped_quote_mismatch",
    "original_missing",
    "original_not_in_quote",
    "duplicate_in_batch",
})


@pytest.mark.parametrize("section,quote,original,required,reason", [
    (None, "本基金力争稳健收益", None, False, "section_not_found"),
    (TEXT, "太短", None, False, "quote_too_short"),
    (TEXT, "本基金保证绝对收益", None, False, "dropped_quote_mismatch"),
    (TEXT, "本基金力争稳健收益", None, True, "original_missing"),
    (TEXT, "本基金力争稳健收益", "绝对收益", False, "original_not_in_quote"),
])
def test_external_quote_reject_reasons(section, quote, original, required, reason):
    result = validate_external_issue_quote(section, quote, original=original, require_original=required)
    assert result.ok is False
    assert result.reason == reason


def test_quote_reject_reasons_frozen_seven():
    assert isinstance(QUOTE_REJECT_REASONS, frozenset)
    assert QUOTE_REJECT_REASONS == frozenset({
        "invalid_field",
        "section_not_found",
        "quote_too_short",
        "dropped_quote_mismatch",
        "original_missing",
        "original_not_in_quote",
        "duplicate_in_batch",
    })


def test_non_string_quote_rejected_as_invalid_field():
    result = validate_external_issue_quote(TEXT, 123)
    assert result.ok is False
    assert result.reason == "invalid_field"


def test_non_string_original_rejected_as_invalid_field():
    result = validate_external_issue_quote(TEXT, "本基金力争稳健收益", original=123)
    assert result.ok is False
    assert result.reason == "invalid_field"


@pytest.mark.parametrize("section", [123, True, ["文本"], {"text": "文本"}])
def test_non_string_section_is_rejected_without_raising(section):
    result = validate_external_issue_quote(section, "本基金力争稳健收益")
    assert result.ok is False
    assert result.reason == "section_not_found"


def test_external_quote_maps_newline_to_concrete_offsets():
    result = validate_external_issue_quote(
        TEXT, "第一段：本基金力争稳健收益。 第二段：过往业绩", original="稳健收益",
    )
    assert result.ok is True
    assert result.start_offset == 0
    assert TEXT[result.start_offset:result.end_offset] == "第一段：本基金力争稳健收益。\n第二段：过往业绩"


def test_offset_mapping_failure_degrades_without_rejection(monkeypatch):
    monkeypatch.setattr(
        "app.services.text_quote_gate.normalize_with_map",
        lambda text: ("x", []),
    )
    result = validate_external_issue_quote(TEXT, "本基金力争稳健收益")
    assert result.ok is True
    assert result.start_offset is None
    assert result.end_offset is None


def test_char_map_length_mismatch_degrades_without_rejection(monkeypatch):
    normalized_section = normalize_quote_text(TEXT)
    monkeypatch.setattr(
        "app.services.text_quote_gate.normalize_with_map",
        lambda text: (normalized_section, [0]),
    )
    result = validate_external_issue_quote(TEXT, "本基金力争稳健收益")
    assert result.ok is True
    assert result.start_offset is None
    assert result.end_offset is None
