"""钩稽公式 token 与报告口径的共享工具。

token 结构：[期间前缀_]<章节号><空格><表名主体>[_行名…][_列名]。
「尾部」= 表头之后的行/列段（`_` 连接），期间标签（本年度/上年度/本期末…）
可能出现在尾部任意段，跨报告类型映射以尾部整体比对为准。
"""

from __future__ import annotations

import re

# 期间前缀；与 engine.CROSS_PERIOD_PREFIXES / CROSS_PERIOD_PREFIX_ALIASES 对齐
PERIOD_PREFIXES = (
    "去年年报", "前年年报", "去年报", "前年报", "中报",
    "4季度报", "3季度报", "2季度报", "1季度报",
    "四季报", "三季报", "二季报", "一季报",
)
# 指向年报历史期的前缀（这些引用的表章节保持年报编号，不做章节映射）
ANNUAL_HISTORY_PREFIXES = ("去年年报", "前年年报", "去年报", "前年报")

CHAPTER_RE = re.compile(r"^(\d+(?:\.\d+)*)\s*(.*)$")
SHARE_RE = re.compile(r"[（(]份额[一二三四五六][）)]")
SUB_SEG_RE = re.compile(r"^sub\d+$")
WS_RE = re.compile(r"\s+")
# 表名主体的时间状语前缀（期末/报告期末）：三类报告措辞不同，匹配前剥离
BODY_TIME_PREFIX_RE = re.compile(r"^(?:报告)?期末")
# 已知的跨报告类型表名同义词（key 归一到 value=年报侧名称）
BODY_ALIASES = {
    "基金产品概况": "基金基本情况",
    "主要财务指标": "主要会计数据和财务指标",
    "其他资产构成": "其他各项资产构成",
}
# 年报专用流量期间标签（分离式 _本年度 / 粘合式 实收基金本年度），
# 中报/季报无全年度口径可比列；「上年度末」以 末 结尾不会命中。
ANNUAL_FLOW_LABEL_RE = re.compile(
    r"(?:^|[^_上一前])(本年度|上年度|前年度)(?:（份额[一二三四五六]）)?$"
)

# 滚动窗口期间标签（过去N月/年）：窗口随报告期平移，跨期等值无业务意义；
# 「自基金合同生效起至今」锚定合同生效日，不在此列
# （与引擎 engine._ROLLING_WINDOW_KEYWORDS 对齐）。
ROLLING_WINDOW_RE = re.compile(r"过去(?:一个月|三个月|六个月|一年|三年|五年)")

NOISE_TABLE_BODIES = ("未命名表", "正文")

QUARTER_PREFIXES = {1: "一季报", 2: "二季报", 3: "三季报", 4: "四季报"}


def split_period_prefix(token: str) -> tuple[str, str]:
    """→ (prefix 或 '', 去前缀后的 token)。"""
    for prefix in sorted(PERIOD_PREFIXES, key=len, reverse=True):
        head = f"{prefix}_"
        if token.startswith(head):
            return prefix, token[len(head):]
    return "", token


def norm_body(text: str) -> str:
    """表名主体归一：去份额标签、移除空白、剥时间状语前缀、应用同义词。"""
    text = SHARE_RE.sub("", text or "")
    text = WS_RE.sub("", text).strip()
    text = BODY_TIME_PREFIX_RE.sub("", text)
    return BODY_ALIASES.get(text, text)


def parse_token(token: str) -> tuple[str, str, str] | None:
    """拆解公式引用/ufa_address → (chapter, table_body, tail)。

    tail = 表头之后的行/列段（`_` 连接），可能为空串；无法解析返回 None。
    """
    token = WS_RE.sub(" ", (token or "").strip())
    if not token:
        return None
    _, token = split_period_prefix(token)
    parts = [p.strip() for p in token.split("_") if p.strip() and not SUB_SEG_RE.match(p.strip())]
    if not parts:
        return None
    m = CHAPTER_RE.match(parts[0])
    if not m or not m.group(2).strip():
        return None
    return m.group(1), m.group(2).strip(), "_".join(parts[1:])
