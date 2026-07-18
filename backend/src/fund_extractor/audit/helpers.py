"""审计报告提取辅助函数 — 逐字移植自源 app_web_v4.py。

禁止"改进"：审计勾稽公式的字段名与提取 key 的匹配依赖与源完全一致的行为。
"""

import re
from datetime import datetime

from fund_extractor.account.normalize import parse_numeric

_RE_FUND_DATE = re.compile(r'(基金合同生效日)[（(]?\d{4}年\d{1,2}月\d{1,2}日[）)]?')
_CN_NUMS = ['一', '二', '三', '四', '五', '六', '七', '八', '九', '十',
            '十一', '十二', '十三', '十四', '十五', '十六', '十七', '十八', '十九', '二十']


def replace_year(text, report_year):
    """与源 :225-230 逐字一致。"""
    try:
        base_year = int(report_year) if report_year else datetime.now().year - 1
    except (ValueError, AttributeError):
        return text
    return text.replace(f"{base_year}年", "本年").replace(f"{base_year - 1}年", "去年").replace(f"{base_year - 2}年", "前年")


def merge_ab_columns(sheet):
    """与源 :1395-1405 逐字一致。"""
    for row in sheet.iter_rows(min_row=1, max_row=sheet.max_row, max_col=2):
        a_val = row[0].value
        b_val = row[1].value if len(row) > 1 else None
        a_str = str(a_val).strip() if a_val else ""
        b_str = str(b_val).strip() if b_val else ""
        if a_str and b_str:
            row[0].value = a_str if a_str == b_str else a_str + b_str
        elif b_str:
            row[0].value = b_str
    sheet.delete_cols(2, 1)


def find_extraction_rule(sheet_name, max_column, rules):
    """与源 :1408-1415 逐字一致。"""
    for rule in rules:
        if rule['keyword'] in sheet_name and rule['col_count'] == max_column:
            return rule
    for rule in rules:
        if rule['keyword'] in sheet_name and rule['col_count'] == 'X':
            return rule
    return None


def build_dynamic_col_name_map(rule, actual_max_col):
    """与源 :1418-1423 逐字一致。"""
    ds_idx = rule['data_start_col_idx']
    base_map = rule['col_name_map']
    base_names = [base_map[k] for k in sorted(base_map.keys())]
    actual_data_cols = actual_max_col - (ds_idx - 1)
    return {ds_idx + i: base_names[i] for i in range(min(actual_data_cols, len(base_names)))}


def process_rows_v2(sheet, sheet_name, project_col_idx, start_row, end_row,
                    col_name_map, target_sheet, skip_numbering=False, key_prefix='', report_year=''):
    """与源 :1426-1462 逐字一致（删除未使用的 sdata 形参）。"""
    count = 0
    precision = 6 if '3.2.1' in sheet_name and '净值增长率' in sheet_name else 4
    name_occurrences = {}
    for row in range(start_row, end_row + 1):
        val = sheet.cell(row=row, column=project_col_idx).value
        if not val:
            continue
        name = _RE_FUND_DATE.sub(r'\1', str(val).strip()) if '基金合同生效日' in str(val) else str(val).strip()
        if name and name != '项目':
            name_occurrences[name] = name_occurrences.get(name, 0) + 1
    name_counters = {}
    for row in range(start_row, end_row + 1):
        val = sheet.cell(row=row, column=project_col_idx).value
        if not val:
            continue
        raw_project_name = str(val).strip()
        if not raw_project_name or raw_project_name == '项目':
            continue
        project_name = _RE_FUND_DATE.sub(r'\1', raw_project_name) if '基金合同生效日' in raw_project_name else raw_project_name
        if not skip_numbering and name_occurrences.get(project_name, 0) > 1:
            name_counters[project_name] = name_counters.get(project_name, 0) + 1
            idx = name_counters[project_name] - 1
            suffix = _CN_NUMS[idx] if idx < len(_CN_NUMS) else str(idx + 1)
            project_name = f"{project_name}{suffix}"
        keep_text_row = '代码' in raw_project_name
        for col, col_name in col_name_map.items():
            cell_value = sheet.cell(row=row, column=col).value
            if keep_text_row or '代码' in col_name:
                value = str(cell_value).strip() if cell_value is not None else ''
            else:
                value = parse_numeric(cell_value, precision) if cell_value is not None else 0
            key = replace_year(f"{key_prefix}{sheet_name}_{project_name}_{col_name}", report_year)
            target_sheet.append([key, value])
            count += 1
    return count
