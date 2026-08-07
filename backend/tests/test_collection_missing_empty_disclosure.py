"""采集清单缺失判定的「无」披露兜底（P2）。

回归背景：021937 中报 6.4.7.11.1/6.4.7.11.2 债券投资收益表在 DOCX 中为
标题段 + 「无。」段（基金无此业务，按准则空披露），但 raw_text 不含表标题、
parsed_structure.sections 为空，两个现有兜底均失效 → 误报 2 条 warning。

修复：引入 DOCX 正文块证据——表名块紧随短负面声明（无。/未持有/不适用等）
时视为空披露，不报缺失。
"""

from unittest.mock import MagicMock

from app.services.channel_u_service import (
    _docx_declares_table_empty,
    _missing_collection_table_issues,
    _read_docx_blocks,
)


def _registry(tables: list[str]) -> MagicMock:
    registry = MagicMock()
    registry.has_fund.return_value = True
    registry.get_tables.return_value = tables
    return registry


TABLES = [
    "6.4.7.11.1 债券投资收益项目构成",
    "6.4.7.11.2 债券投资收益——买卖债券差价收入",
]


def test_negative_declaration_next_paragraph():
    blocks = ["债券投资收益", "债券投资收益项目构成", "无。", "其他内容"]
    assert _docx_declares_table_empty(blocks, "债券投资收益项目构成") is True


def test_negative_declaration_same_block():
    blocks = ["债券投资收益——买卖债券差价收入 无。"]
    assert _docx_declares_table_empty(blocks, "债券投资收益——买卖债券差价收入") is True


def test_negative_declaration_table_block():
    blocks = ["债券投资收益项目构成", "无余额。"]
    assert _docx_declares_table_empty(blocks, "债券投资收益项目构成") is True


def test_real_content_is_not_empty_disclosure():
    blocks = ["债券投资收益项目构成", "单位：人民币元", "项目 金额", "合计 100.00"]
    assert _docx_declares_table_empty(blocks, "债券投资收益项目构成") is False


def test_missing_table_issues_skips_docx_empty_disclosure():
    issues = _missing_collection_table_issues(
        "021937",
        "中报",
        [],
        _registry(TABLES),
        matched_table_names=[],
        raw_text="",
        section_titles=[],
        docx_blocks=["债券投资收益项目构成", "无。", "债券投资收益——买卖债券差价收入", "无。"],
    )
    assert issues == []


def test_missing_table_issues_still_flags_true_gap():
    issues = _missing_collection_table_issues(
        "021937",
        "中报",
        [],
        _registry(TABLES),
        matched_table_names=[],
        raw_text="",
        section_titles=[],
        docx_blocks=["完全无关的正文"],
    )
    assert len(issues) == 2
    assert all(i.rule_code == "UFA-SCOPE-MISSING" for i in issues)


def test_read_docx_blocks_finds_bond_income_empty_tables():
    """真实文档回归：021937 中报两张债券投资收益表均判空披露。"""
    import os

    path = "/tmp/audit-uploads/15d2086a-1109-4ea2-9b89-d32393165373.docx"
    if not os.path.exists(path):
        import pytest

        pytest.skip("本机无该 DOCX")
    blocks = _read_docx_blocks(path)
    assert _docx_declares_table_empty(blocks, "债券投资收益项目构成") is True
    assert _docx_declares_table_empty(blocks, "债券投资收益——买卖债券差价收入") is True
