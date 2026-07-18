"""步骤三：审计报告压缩汇总 — 逐字移植自源 compress_one 的审计分支（:1465-1674）。

与源的差异（均已确认的裁剪，非遗漏）：
- 去掉 sdata/rules_31/dict_key/report_type/is_history 形参；report_type 恒为 '审计报告'。
- 不移植 is_31_sheet 分支（源 :1584-1594）：审计报告无「3.1 主要会计数据」表，该分支不可达。
- 返回值从写 sdata['compress_wbs'] 改为返回 dict，并附带排序后的 data 字典。
注意：与源一致，本函数会原地修改传入的 source_wb（7.3 合并段）。
"""

from openpyxl import Workbook

from .helpers import (
    build_dynamic_col_name_map,
    find_extraction_rule,
    merge_ab_columns,
    process_rows_v2,
)


def compress_audit_one(source_wb, rules, key_prefix='审计报告_', report_year=''):
    """审计报告压缩汇总。返回 {'wb', 'fund_code', 'report_type', 'unmatched', 'data'}。"""
    target_wb = Workbook()
    target_sheet = target_wb.active
    target_sheet.title = "汇总"
    target_sheet.append(["项目定位", "数据"])

    # 源 :1475-1493 份额数量探测（审计报告一般无 2.1 sheet，保留以保持逐字）
    col_count_21 = None
    for sname in source_wb.sheetnames:
        if '2.1' in sname and '基金基本情况' in sname:
            col_count_21 = source_wb[sname].max_column
            break
    share_count = None
    if col_count_21 and col_count_21 > 1:
        share_count = col_count_21 - 1
    if share_count is not None:
        target_sheet.append(["份额数量", share_count])

    total_cells = 0
    matched_count = 0
    unmatched_sheets = []

    # 审计报告：7.1/7.2/7.3子表合并为统一名称（源 :1499-1504）
    merge_prefix_map = {
        '7.1': '7.1 资产负债表',
        '7.2': '7.2 利润表',
        '7.3': '7.3 净资产变动表',
    }
    sheet_rename_map = {}
    # 源 :1506「if report_type == '审计报告':」守卫恒真，去掉守卫
    current_73 = None
    prior_73 = None
    _73_sheets = [sn for sn in source_wb.sheetnames if sn.startswith('7.3 ') or sn.startswith('7.3_') or sn.startswith('7.3-')]
    for sn in _73_sheets:
        if '本期' in sn:
            current_73 = sn
        elif '上期' in sn:
            prior_73 = sn
    if not (current_73 and prior_73) and len(_73_sheets) >= 2:
        current_73 = _73_sheets[0]
        prior_73 = _73_sheets[1]
    if current_73 and prior_73:
        _r73 = find_extraction_rule('7.3 净资产变动表', source_wb[current_73].max_column, rules)
        if _r73 and _r73['col_count'] == 'X':
            _r73_col_map = build_dynamic_col_name_map(_r73, source_wb[current_73].max_column)
        elif _r73:
            _r73_col_map = _r73['col_name_map']
        else:
            _r73_col_map = {}
        merged_73 = Workbook()
        merged_73_ws = merged_73.active
        merged_73_ws.title = "7.3 净资产变动表"
        merged_73_ws.cell(row=1, column=1, value="项目")
        for col_idx, col_name in sorted(_r73_col_map.items()):
            merged_73_ws.cell(row=1, column=col_idx, value=col_name)
        _ws_current = source_wb[current_73]
        _project_col_idx = 1 if (_r73 and _r73['project_col'] == 'A') else 2
        _data_start_row = _r73['data_start_row'] if _r73 else 2
        _row_offset = 0
        for r in range(_data_start_row, _ws_current.max_row + 1):
            _pv = _ws_current.cell(row=r, column=_project_col_idx).value
            if not _pv or str(_pv).strip() in ('项目', ''):
                continue
            merged_73_ws.cell(row=_row_offset + 2, column=_project_col_idx, value=_pv)
            for col_idx in sorted(_r73_col_map.keys()):
                _cv = _ws_current.cell(row=r, column=col_idx).value
                merged_73_ws.cell(row=_row_offset + 2, column=col_idx, value=_cv)
            _row_offset += 1
        _split_row = _row_offset + 2
        merged_73_ws.cell(row=_split_row, column=1, value="分割线")
        merged_73_ws.cell(row=_split_row, column=2, value="上年度")
        _row_offset += 1
        _ws_prior = source_wb[prior_73]
        for r in range(_data_start_row, _ws_prior.max_row + 1):
            _pv = _ws_prior.cell(row=r, column=_project_col_idx).value
            if not _pv or str(_pv).strip() in ('项目', ''):
                continue
            merged_73_ws.cell(row=_row_offset + 2, column=_project_col_idx, value=_pv)
            for col_idx in sorted(_r73_col_map.keys()):
                _cv = _ws_prior.cell(row=r, column=col_idx).value
                merged_73_ws.cell(row=_row_offset + 2, column=col_idx, value=_cv)
            _row_offset += 1
        source_wb.remove(source_wb[current_73])
        source_wb.remove(source_wb[prior_73])
        new_sheet = source_wb.create_sheet(title="7.3 净资产变动表")
        for row in merged_73_ws.iter_rows(min_row=1, values_only=True):
            new_sheet.append(list(row))
    for sn in source_wb.sheetnames:
        if sn in ('7.3 净资产变动表',):
            continue
        for pk, unified in merge_prefix_map.items():
            if sn.startswith(pk + ' ') or sn.startswith(pk + '_'):
                sheet_rename_map[sn] = unified
                break

    for sheet_name in source_wb.sheetnames:
        sheet = source_wb[sheet_name]
        if sheet_name in sheet_rename_map:
            display_name = sheet_rename_map[sheet_name]
        else:
            display_name = sheet_name
        need_merge_ab = (
            ('7.4.7.2' in sheet_name and '交易性金融资产' in sheet_name) or
            ('6.4.7.2' in sheet_name and '交易性金融资产' in sheet_name)
        )
        if need_merge_ab:
            merge_ab_columns(sheet)
        rule = find_extraction_rule(sheet_name, sheet.max_column, rules)
        if rule is None and need_merge_ab:
            for r in rules:
                if r['keyword'] in sheet_name and r['col_count'] == sheet.max_column + 1:
                    rule = {
                        'keyword': r['keyword'],
                        'col_count': sheet.max_column,
                        'project_col': 'A',
                        'data_start_col_idx': r['data_start_col_idx'] - 1,
                        'data_start_row': r['data_start_row'],
                        'col_name_map': {k - 1: v for k, v in r['col_name_map'].items()},
                        'split_col': chr(ord(r['split_col']) - 1) if r.get('split_col') else None,
                        'split_keyword': r.get('split_keyword'),
                    }
                    break
        if rule is None:
            unmatched_sheets.append(f"{sheet_name}(列数={sheet.max_column})")
            continue
        matched_count += 1
        project_col_idx = 1 if rule['project_col'] == 'A' else 2
        data_start_row = rule['data_start_row']
        if rule['col_count'] == 'X':
            col_name_map = build_dynamic_col_name_map(rule, sheet.max_column)
        else:
            col_name_map = rule['col_name_map']
        split_col = rule.get('split_col')
        split_keyword = rule.get('split_keyword')
        if split_col and split_keyword:
            split_col_idx = ord(split_col) - ord('A') + 1
            split_row = None
            for r in range(data_start_row, sheet.max_row + 1):
                v = sheet.cell(row=r, column=split_col_idx).value
                if v and split_keyword in str(v):
                    split_row = r
                    break
            upper_map = {col: f"{name}本年度" for col, name in col_name_map.items()}
            end_row_upper = (split_row - 1) if split_row else sheet.max_row
            total_cells += process_rows_v2(sheet, display_name, project_col_idx, data_start_row, end_row_upper, upper_map, target_sheet, skip_numbering=True, key_prefix=key_prefix, report_year=report_year)
            if split_row:
                lower_map = {col: f"{name}上年度" for col, name in col_name_map.items()}
                total_cells += process_rows_v2(sheet, display_name, project_col_idx, split_row + 1, sheet.max_row, lower_map, target_sheet, skip_numbering=True, key_prefix=key_prefix, report_year=report_year)
        else:
            total_cells += process_rows_v2(sheet, display_name, project_col_idx, data_start_row, sheet.max_row, col_name_map, target_sheet, key_prefix=key_prefix, report_year=report_year)

    # 排序（源 :1642-1667）
    rows_data = [(r[0], r[1] if len(r) > 1 else "") for r in target_sheet.iter_rows(min_row=2, values_only=True) if r[0]]
    sheet_order, col_order, proj_order = {}, {}, {}
    sc, cc, pc = 0, 0, 0
    parsed_keys = {}
    for key, _ in rows_data:
        parts = key.rsplit('_', 2)
        sp, pp, cp = (parts[-3], parts[-2], parts[-1]) if len(parts) >= 3 else (key, '', '')
        parsed_keys[key] = (sp, pp, cp)
        if sp not in sheet_order:
            sheet_order[sp] = sc; sc += 1
        ck = (sp, cp)
        if ck not in col_order:
            col_order[ck] = cc; cc += 1
        pk = (sp, pp)
        if pk not in proj_order:
            proj_order[pk] = pc; pc += 1
    rows_data.sort(key=lambda item: (
        sheet_order.get(parsed_keys[item[0]][0], 999),
        col_order.get((parsed_keys[item[0]][0], parsed_keys[item[0]][2]), 999),
        proj_order.get((parsed_keys[item[0]][0], parsed_keys[item[0]][1]), 999)
    ))
    if target_sheet.max_row > 1:
        target_sheet.delete_rows(2, target_sheet.max_row - 1)
    for key, val in rows_data:
        target_sheet.append([key, val])

    fund_code = ""
    for row in target_sheet.iter_rows(min_row=2, values_only=True):
        if row[0] and "基金主代码" in str(row[0]):
            fund_code = str(row[1]).strip() if row[1] else ""
            break

    data = {key: val for key, val in rows_data}
    return {
        'wb': target_wb,
        'fund_code': fund_code,
        'report_type': '审计报告',
        'unmatched': unmatched_sheets,
        'data': data,
    }
