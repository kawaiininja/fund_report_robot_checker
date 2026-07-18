"""key 规范化与数值解析 — 逐字移植自源 app_web_v4.py:167-209, 286-306。

禁止"改进"：账务勾稽公式的字段名与提取 key 的匹配依赖与源完全一致的行为。
"""

import re

_RE_MULTI_SPACE = re.compile(r"\s+")
_RE_NUM_DUN = re.compile(r'(\d+)\s*、')
_RE_NUM_DOT_SPACE = re.compile(r'(\d+\.)\s+')


def normalize_key(key_str):
    s = str(key_str).strip().replace("\n", " ").replace("\r", " ")
    s = s.replace('．', '.')
    s = s.replace('。', '.')
    s = s.replace('（', '(')
    s = s.replace('）', ')')
    s = s.replace('，', ',')
    s = s.replace('‘', "'")
    s = s.replace('’', "'")
    s = s.replace('“', '"')
    s = s.replace('”', '"')
    s = s.replace('：', ':')
    s = s.replace('；', ';')
    s = s.replace('？', '?')
    s = s.replace('！', '!')
    s = s.replace('－', '——')
    s = _RE_NUM_DUN.sub(r'\1.', s)
    s = _RE_NUM_DOT_SPACE.sub(r'\1', s)
    s = re.sub(r'([——：:，,、；;！!？?])\s+', r'\1', s)
    return _RE_MULTI_SPACE.sub(" ", s)


def parse_numeric(value, precision=4):
    if value is None:
        return ""
    text = str(value).strip()
    if not text or text == '-':
        return 0
    text_clean = text.replace(',', '').replace('，', '')
    is_percent = False
    if text_clean.endswith('%'):
        is_percent = True
        text_clean = text_clean[:-1]
    text_clean = re.sub(r'[份元万元]+$', '', text_clean)
    try:
        num = float(text_clean)
        if is_percent:
            num = num / 100.0
        return round(num, precision)
    except (ValueError, TypeError):
        return text
