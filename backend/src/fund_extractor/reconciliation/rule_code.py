"""勾稽规则代码生成。

rule_no 仅在单个规则表（sheet）内唯一：当期勾稽与跨期勾稽存在大量同号规则
（如两边都有 271 号），统一加 ``UFA-`` 前缀会在同一次勾稽运行内撞名，
导致结果与问题单无法按 code 区分（issue 14e3addc 排查中发现 310 个撞名编号）。

约定：当期勾稽 → ``UFA-{rule_no}``；跨期勾稽 → ``UFA-K{rule_no}``。
两种代码都以 ``UFA-`` 开头，既有的 ``startswith("UFA-")`` 通道判定与前端
``UFA-[\\w-]+`` 展示正则不受到影响。
"""

from __future__ import annotations

CROSS_SHEET_PREFIX = "K"

_SHEET_CODE_PREFIX = {
    "跨期勾稽": CROSS_SHEET_PREFIX,
}


def build_rule_code(rule_sheet: str | None, rule_no: str | None) -> str:
    """按规则所属 sheet 生成全局唯一的规则代码。"""
    no = (rule_no or "").strip()
    if not no:
        return "UFA-UNKNOWN"
    sheet_prefix = _SHEET_CODE_PREFIX.get((rule_sheet or "").strip(), "")
    return f"UFA-{sheet_prefix}{no}"
