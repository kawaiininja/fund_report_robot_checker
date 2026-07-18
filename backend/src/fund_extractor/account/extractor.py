"""账务数据提取核心 — 移植自源 app_web_v4.py extract_account_data (:701)。

与源的行为差异（有意为之，仅限接口形态）：
- 入参为文件路径列表 + 规则列表，不再读写 session dict；
- 错误收集到 result.errors，不再 return 错误字符串 / print DEBUG；
- 输出为 AccountExtractionResult。
提取语义（关键词匹配、基金代码识别、逐行/汇总、序号去重）逐字对齐源。
"""

from __future__ import annotations

import logging
import os
import re
from dataclasses import dataclass, field
from typing import Any

from .excel_utils import eval_excel_formula, open_account_workbook
from .normalize import normalize_key, parse_numeric
from .rules import AccountRule

logger = logging.getLogger(__name__)

_UUID_PREFIX_RE = re.compile(
    r'^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}_'
)


@dataclass
class AccountExtractionResult:
    data: dict[str, dict[str, Any]] = field(default_factory=dict)
    imported_tables: set[str] = field(default_factory=set)
    errors: list[str] = field(default_factory=list)


def strip_uuid_prefix(basename: str) -> str:
    """去掉上传存储时加的 UUID 前缀（xxxxxxxx-...._原始文件名）。"""
    return _UUID_PREFIX_RE.sub('', basename)


def _match_file_keyword(keyword: str, name: str) -> bool:
    kws = [k.strip() for k in keyword.split(';') if k.strip()]
    return all(kw in name for kw in kws) if kws else False


def _keyword_count(keyword: str) -> int:
    return len([k.strip() for k in keyword.split(';') if k.strip()])


def extract_account_data(
    file_paths: list[str],
    rules: list[AccountRule],
) -> AccountExtractionResult:
    """遍历账务 Excel 文件，按规则提取 {fund_code: {key: value}}。"""
    result = AccountExtractionResult()
    if not rules:
        result.errors.append("未找到账务数据提取规则")
        return result

    account_data = result.data

    for file_path in file_paths:
        basename = os.path.basename(file_path)

        matched_rules = [r for r in rules if _match_file_keyword(r.file_keyword, basename)]
        matched_rules.sort(key=lambda r: _keyword_count(r.file_keyword), reverse=True)
        if matched_rules:
            matched_rules = [matched_rules[0]]
        if not matched_rules:
            logger.info("[account] 无匹配规则，跳过: %s", basename)
            continue

        for mr in matched_rules:
            result.imported_tables.add(mr.table_name)

        try:
            wb, wb_formula = open_account_workbook(file_path)
        except Exception as e:
            result.errors.append(f"无法打开文件{basename}: {e}")
            continue

        original_basename = strip_uuid_prefix(basename)

        file_level_fund_code = None
        for rule in matched_rules:
            if rule.fund_code_source == '文件名':
                try:
                    m = re.search(rule.fund_code_regex, original_basename)
                    if m:
                        file_level_fund_code = m.group(1)
                        break
                except re.error:
                    pass

        for rule in matched_rules:
            target_sheets = []
            sheet_kw_lower = rule.sheet_keyword.lower()
            for sn in wb.sheetnames:
                if sheet_kw_lower in sn.lower():
                    target_sheets.append(wb[sn])
            if not target_sheets:
                continue

            fund_code = file_level_fund_code
            if not fund_code and rule.fund_code_source == '表格内容':
                for target_sheet in target_sheets:
                    for row in target_sheet.iter_rows(min_row=1, max_row=5, values_only=True):
                        for cell_val in row:
                            if cell_val:
                                try:
                                    m = re.search(rule.fund_code_regex, str(cell_val))
                                    if m:
                                        fund_code = m.group(1)
                                        break
                                except re.error:
                                    pass
                        if fund_code:
                            break
                    if fund_code:
                        break

            if not fund_code:
                logger.info("[account] 跳过: 未识别基金代码 rule=%s file=%s", rule.table_name, basename)
                continue

            if fund_code not in account_data:
                account_data[fund_code] = {}

            for target_sheet in target_sheets:
                project_col_idx = ord(rule.project_col.upper()) - ord('A') + 1
                data_start_col_idx = ord(rule.data_start_col.upper()) - ord('A') + 1
                data_start_row = rule.header_rows + 1
                col_names = rule.col_names or []
                share_handling = rule.share_handling or '无'
                table_name = rule.table_name or ''
                extract_mode = rule.extract_mode or '逐行'

                actual_data_col_count = target_sheet.max_column - (data_start_col_idx - 1)
                if str(rule.col_count).upper() == 'X':
                    data_col_count = actual_data_col_count
                else:
                    try:
                        data_col_count = int(rule.col_count)
                    except (ValueError, TypeError):
                        data_col_count = actual_data_col_count

                if extract_mode.startswith('汇总'):
                    divisor = 1.0
                    if '/' in extract_mode:
                        parts = extract_mode.split('/')
                        if len(parts) == 2:
                            try:
                                divisor = float(parts[1])
                            except ValueError:
                                pass
                    all_rows = list(target_sheet.iter_rows(
                        min_row=data_start_row, max_row=target_sheet.max_row,
                        min_col=data_start_col_idx,
                        max_col=data_start_col_idx + data_col_count - 1,
                        values_only=True,
                    ))
                    for col_offset in range(data_col_count):
                        col_sum = 0.0
                        for row_data in all_rows:
                            if col_offset < len(row_data):
                                cell_value = row_data[col_offset]
                                if cell_value is not None and isinstance(cell_value, (int, float)):
                                    col_sum += float(cell_value)
                        if col_offset < len(col_names):
                            col_name = col_names[col_offset]
                        else:
                            col_name = f"列{col_offset + 1}"
                        key = normalize_key(f"账务_{table_name}_合计_{col_name}")
                        account_data[fund_code][key] = round(col_sum / divisor, 2) if divisor else round(col_sum, 2)
                    continue

                for row_idx in range(data_start_row, target_sheet.max_row + 1):
                    project_val = target_sheet.cell(row=row_idx, column=project_col_idx).value
                    if not project_val:
                        continue
                    project_name = str(project_val).strip()
                    if not project_name or project_name == '项目':
                        continue

                    numbered_name = project_name

                    for col_offset in range(data_col_count):
                        col_idx = data_start_col_idx + col_offset
                        cell_value = target_sheet.cell(row=row_idx, column=col_idx).value

                        if cell_value is None and wb_formula is not None:
                            formula_sheet_name = target_sheet.title
                            if formula_sheet_name in wb_formula.sheetnames:
                                formula_ws = wb_formula[formula_sheet_name]
                                fv = formula_ws.cell(row=row_idx, column=col_idx).value
                                if fv is not None:
                                    if isinstance(fv, str) and fv.startswith('='):
                                        calc_val = eval_excel_formula(fv, formula_ws)
                                        if calc_val is not None:
                                            cell_value = calc_val
                                    else:
                                        cell_value = fv

                        if col_offset < len(col_names):
                            col_name = col_names[col_offset]
                        else:
                            col_name = f"列{col_offset + 1}"

                        if share_handling == '份额名':
                            key = f"账务_{table_name}_{project_name}_{col_name}"
                        else:
                            key = f"账务_{table_name}_{numbered_name}_{col_name}"

                        key = normalize_key(key)
                        value = parse_numeric(cell_value) if cell_value is not None else 0

                        if key not in account_data[fund_code]:
                            account_data[fund_code][key] = value
                        else:
                            suffix = 2
                            while True:
                                if share_handling == '份额名':
                                    new_key = normalize_key(f"账务_{table_name}_{project_name}{suffix}_{col_name}")
                                else:
                                    new_key = normalize_key(f"账务_{table_name}_{numbered_name}{suffix}_{col_name}")
                                if new_key not in account_data[fund_code]:
                                    account_data[fund_code][new_key] = value
                                    break
                                suffix += 1

        wb.close()
        if wb_formula is not None:
            wb_formula.close()

    return result
