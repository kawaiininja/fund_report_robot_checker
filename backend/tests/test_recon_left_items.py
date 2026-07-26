"""recon_left_items: 公式左侧数据项解析与定位解析。"""

from types import SimpleNamespace

from app.services.recon_left_items import collect_left_tokens, resolve_left_items


def _field(ufa_address, raw_value="1,234.56", table_index=3, row=2, col=1):
    return SimpleNamespace(
        ufa_address=ufa_address,
        raw_value=raw_value,
        source_table_index=table_index,
        source_row=row,
        source_col=col,
    )


class TestCollectLeftTokens:
    def test_simple_equation(self):
        assert collect_left_tokens("A_项目_期间 = B_项目_期间") == ["A_项目_期间"]

    def test_binary_and_function(self):
        tokens = collect_left_tokens("a_x_y + MIN(b_1, b_1, c_2) = d_3")
        assert tokens == ["a_x_y", "b_1", "c_2"]  # 去重、保序、不含右侧 token

    def test_real_world_min_formula(self):
        formula = (
            "3.1 主要会计数据和财务指标_期末可供分配利润_上年度（份额一） = "
            "MIN(中报_6.4.7.8 未分配利润（份额一）_上年度末_已实现部分, "
            "中报_6.4.7.8 未分配利润（份额一）_上年度末_未分配利润合计)"
        )
        tokens = collect_left_tokens(formula)
        assert tokens == ["3.1 主要会计数据和财务指标_期末可供分配利润_上年度（份额一）"]

    def test_parse_failure_returns_empty(self):
        assert collect_left_tokens("not a formula") == []
        assert collect_left_tokens("") == []


class TestResolveLeftItems:
    def test_exact_match(self):
        fields = [_field("A_项目_期间")]
        items = resolve_left_items("A_项目_期间 = B_项目_期间", fields)
        assert items == [{
            "ufa_key": "A_项目_期间",
            "table_index": 3,
            "row": 2,
            "col": 1,
            "cell_text": "1,234.56",
        }]

    def test_whitespace_normalized_match(self):
        fields = [_field("A_项目 _期间")]
        items = resolve_left_items("A_项目  _期间 = B", fields)
        assert len(items) == 1

    def test_missing_token_skipped(self):
        fields = [_field("A_项目_期间")]
        items = resolve_left_items("A_项目_期间 + ZZZ_无此字段 = B", fields)
        assert [i["ufa_key"] for i in items] == ["A_项目_期间"]

    def test_no_fields_returns_empty(self):
        assert resolve_left_items("A = B", []) == []
