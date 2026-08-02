"""tag_annual_cross_rules 分类逻辑测试。

年报锚定判定：未标记跨期规则当前侧（无 period 前缀引用）使用年报专属章节
（7./8./9./10 开头）或分离式年度期间标签（_本年度/_上年度/_前年度 结尾）时，
在中报/季报上口径不成立，应打 ["年报"] 标签。
"""

from scripts.tag_annual_cross_rules import is_annual_anchored


def test_annual_chapter_8_is_annual_anchored():
    # UFA-192：年报章节 8.1，中报对应 7.1
    assert is_annual_anchored(
        "8.1 期末基金资产组合情况_合计_占基金总资产的比例"
        " = 去年报_8.1 期末基金资产组合情况_合计_占基金总资产的比例"
    ) is True


def test_annual_chapter_10_is_annual_anchored():
    # UFA-194：年报章节 10，中报对应 9
    assert is_annual_anchored(
        "10 开放式基金份额变动_基金合同生效日基金份额总额_（份额一）"
        " = 去年报_10 开放式基金份额变动_基金合同生效日基金份额总额_（份额一）"
    ) is True


def test_quarterly_anchored_annual_current_side_is_annual_anchored():
    # UFA-256：年报当前侧 + 二季报历史锚定，只应跑年报
    assert is_annual_anchored(
        "8.1 期末基金资产组合情况_合计_占基金总资产的比例"
        " = 二季报_5.1 报告期末基金资产组合情况_合计_占基金总资产的比例"
    ) is True


def test_glued_current_year_label_with_annual_chapter_is_annual_anchored():
    # UFA-607：7.3 净资产变动表，中报对应 6.3
    assert is_annual_anchored(
        "7.3 净资产变动表_二、本期期初净资产_实收基金本年度"
        " = 去年报_7.3 净资产变动表_四、本期期末净资产_实收基金本年度"
    ) is True


def test_separated_annual_period_label_is_annual_anchored():
    # 3.1 章节通用，但 _上年度 列在中报表中不存在
    assert is_annual_anchored(
        "3.1 主要会计数据和财务指标_本期利润_上年度（份额一）"
        " = 去年报_3.1 主要会计数据和财务指标_本期利润_本年度（份额一）"
    ) is True


def test_generic_chapter_is_not_annual_anchored():
    # UFA-1：2.1 基金基本情况代码字段，各报告类型章节一致，全类型适用
    assert is_annual_anchored(
        "2.1 基金基本情况_基金主代码_（份额一）"
        " = 去年报_2.1 基金基本情况_基金主代码_（份额一）"
    ) is False


def test_all_prefixed_formula_is_not_annual_anchored():
    # UFA-606：整条中报内部公式（误放跨期 sheet），无当前侧引用，不动标签
    assert is_annual_anchored(
        "中报_6.3 净资产变动表_三、本期增减变动额（减少以“-”号填列）_实收基金上年度"
        " = 中报_6.3 净资产变动表_（二）、本期基金份额交易产生的净资产变动数"
        "（净资产减少以“-”号填列）_实收基金上年度"
    ) is False


def test_unparseable_formula_is_not_annual_anchored():
    assert is_annual_anchored("这不是公式") is False
