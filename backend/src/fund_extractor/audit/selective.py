"""步骤二：审计报告选择性提取 — 逐字移植自源 :1017-1074。

sdata/prefix 会话态改为显式参数；load_naming_rules 由调用方注入。
"""

import re

from openpyxl import Workbook


def selective_audit_one(source_wb, naming_rules):
    """审计报告选择性提取，使用审计报告命名规则。

    返回 (target_wb, ambiguous_alerts)。与源逐字一致。
    """
    target_wb = Workbook()
    target_wb.remove(target_wb.active)
    used_sheets = set()
    sheet_text_cache = {}
    for sheet_name in source_wb.sheetnames:
        texts = []
        for row in source_wb[sheet_name].iter_rows(values_only=True):
            if row:
                texts.extend(str(cell) for cell in row if cell)
        raw_text = ' '.join(texts)
        normalized = raw_text.replace('\n', ' ').replace('\r', ' ')
        normalized = normalized.replace('“', '"').replace('”', '"').replace('‘', "'").replace('’', "'")
        normalized = normalized.replace('（', '(').replace('）', ')').replace('【', '[').replace('】', ']')
        normalized = re.sub(r'\s+', ' ', normalized)
        sheet_text_cache[sheet_name] = normalized
    ambiguous_alerts = []
    for rule in naming_rules:
        raw_keywords = [kw.strip() for kw in rule['keyword'].split('&') if kw.strip()]
        keywords = []
        for kw in raw_keywords:
            nk = kw.replace('\n', ' ').replace('\r', ' ')
            nk = nk.replace('“', '"').replace('”', '"').replace('‘', "'").replace('’', "'")
            nk = nk.replace('（', '(').replace('）', ')').replace('【', '[').replace('】', ']')
            nk = re.sub(r'\s+', ' ', nk).strip()
            keywords.append(nk)
        matched_sheets = []
        for sheet_name in source_wb.sheetnames:
            if sheet_name in used_sheets:
                continue
            all_text = sheet_text_cache[sheet_name]
            all_text_nospace = all_text.replace(' ', '')
            if all(kw in all_text or kw.replace(' ', '') in all_text_nospace for kw in keywords):
                matched_sheets.append(sheet_name)
        if len(matched_sheets) > 1 and len(rule['names']) < len(matched_sheets):
            ambiguous_alerts.append(f"关键词「{rule['keyword']}」匹配到 {len(matched_sheets)} 个表格，但名称列只配了 {len(rule['names'])} 个，多出的表格已跳过")
        for i, sheet_name in enumerate(matched_sheets):
            if i < len(rule['names']) and rule['names'][i]:
                new_name = rule['names'][i]
            else:
                continue
            used_sheets.add(sheet_name)
            final_name = new_name.replace('/', '_').replace('\\', '_').replace('?', '_').replace('*', '_').replace('[', '_').replace(']', '_').replace(':', '_')
            if final_name in target_wb.sheetnames:
                ambiguous_alerts.append(f"表格名称「{final_name}」重复，请检查命名规则配置")
                continue
            new_sheet = target_wb.create_sheet(title=final_name)
            for row in source_wb[sheet_name].iter_rows(values_only=True):
                new_sheet.append(row)
    return target_wb, ambiguous_alerts
