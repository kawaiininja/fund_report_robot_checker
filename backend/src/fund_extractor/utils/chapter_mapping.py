"""年报 7.x ↔ 中报 6.x ↔ 季报 5.x 章节号映射

解决 AGENTS.md §3.4 章节号差异及 §5.2 中报表名 7.x 混入问题。
"""

import re

# 年报 → 中报 前缀映射
ANNUAL_TO_SEMI: dict[str, str] = {
    "7.": "6.",
    "8.": "7.",
    "9.": "8.",
    "10": "9",
}

# 年报 → 季报 前缀映射
ANNUAL_TO_QUARTERLY: dict[str, str] = {
    "2.1": "2",
    "3.1": "3.1",
    "8.": "5.",
}

# 中报 → 年报（反向映射）
SEMI_TO_ANNUAL: dict[str, str] = {v: k for k, v in ANNUAL_TO_SEMI.items()}


def normalize_table_name(table_name: str, target_report_type: str) -> str:
    """将表名归一化到目标报告类型的章节号

    Args:
        table_name: 原始表名（可能含其他报告类型的章节号）
        target_report_type: 目标报告类型（"年报"/"中报"/"季报"）

    Returns:
        归一化后的标准表名
    """
    if target_report_type == "中报":
        return _apply_mapping(table_name, SEMI_TO_ANNUAL, ANNUAL_TO_SEMI)
    elif target_report_type == "季报":
        return _apply_mapping(table_name, {}, ANNUAL_TO_QUARTERLY)
    return table_name


def normalize_collected_table(table_name: str, target_report_type: str) -> str:
    """对采集清单表名做章节号归一化（处理中报 7.x 混入）

    采集清单中可能混入年报章节号（如 7.4.7.7），
    与命名引擎输出的归一化表名（6.4.7.7）比对前需统一。
    """
    if target_report_type == "中报":
        # 中报采集清单中的 7.x → 6.x
        return _apply_mapping(table_name, {}, ANNUAL_TO_SEMI)
    return table_name


def _apply_mapping(
    name: str,
    reverse_map: dict[str, str],
    forward_map: dict[str, str],
) -> str:
    """先匹配反向映射找非标准章节号，再替换为标准章节号"""
    # 检查表名是否匹配非标准模式
    result = name
    for annual_prefix, semi_prefix in forward_map.items():
        if result.startswith(annual_prefix):
            result = semi_prefix + result[len(annual_prefix):]
            break
    return result
