"""purge_invalid_cross_rules 谓词测试。

语义校验谓词：用 validate_formula_semantics 判定跨期规则是否注定无业务意义
（窗口错配/份额错配/指标错配/代码字段错配），这类规则在任何报告类型上
都不可能成立，应从规则库清除；合法规则（含比率推导豁免）必须保留。
"""

from scripts.purge_invalid_cross_rules import semantic_warning_types


def test_window_mismatch_is_flagged():
    # UFA-313：过去三个月 vs 过去三年，叠加指标错配
    types = semantic_warning_types(
        "3.2.1 基金份额净值增长率及同期业绩比较基准（份额一）_过去三个月_份额净值增长率标准差"
        " = 二季报_3.2.1 基金份额净值增长率及同期业绩比较基准（份额一）_过去三年_业绩比较基准收益率标准差"
    )
    assert "time_window_mismatch" in types


def test_share_mismatch_on_main_code_is_flagged():
    # UFA-2：份额一主代码 = 去年报份额二主代码
    types = semantic_warning_types(
        "2.1 基金基本情况_基金主代码_（份额一）"
        " = 去年报_2.1 基金基本情况_基金主代码_（份额二）"
    )
    assert "share_class_mismatch" in types


def test_same_window_cross_rule_is_kept():
    # UFA-1 式合法规则：同字段同窗口跨期连续性
    assert semantic_warning_types(
        "2.1 基金基本情况_基金主代码_（份额一）"
        " = 去年报_2.1 基金基本情况_基金主代码_（份额一）"
    ) == []


def test_ratio_compounding_rule_is_kept():
    # G-中报-622 式复利连续性：含除法，两侧窗口不同是业务含义，豁免窗口校验
    assert semantic_warning_types(
        "(1 + 3.2.1 基金份额净值增长率及同期业绩比较基准（份额一）_自基金合同生效起至今_份额净值增长率)"
        " / (1 + 去年报_3.2.1 基金份额净值增长率及同期业绩比较基准（份额一）_自基金合同生效起至今_份额净值增长率)"
        " - 1 = 3.2.1 基金份额净值增长率及同期业绩比较基准（份额一）_过去一年_份额净值增长率"
    ) == []
