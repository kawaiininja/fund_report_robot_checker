"""扁平名 ↔ UFA 映射；份额括号归一"""

import re

_SHARE_CLEAN = re.compile(r"[（(]份额([一二三四五六1-6])[）)]")
_DIGIT_TO_CN = {
    "1": "一",
    "2": "二",
    "3": "三",
    "4": "四",
    "5": "五",
    "6": "六",
}


def extract_share(name: str) -> str | None:
    """从表名中提取全角份额标识"""
    m = _SHARE_CLEAN.search(name)
    if not m:
        return None
    share_no = _DIGIT_TO_CN.get(m.group(1), m.group(1))
    return f"（份额{share_no}）"


def strip_share(name: str) -> str:
    """去掉表名中的份额后缀"""
    return _SHARE_CLEAN.sub("", name).strip()


def build_ufa_key(
    table_name: str,
    item: str,
    period: str,
    share: str | None = None,
    sub_table: str | None = None,
) -> str:
    """构建扁平 UFA 键，含 sub_table 段"""
    parts = [table_name]
    if share:
        parts.append(share)
    parts.append(item)
    parts.append(period)
    key = "_".join(parts)
    if sub_table:
        key += f"_sub{sub_table}"
    return key
