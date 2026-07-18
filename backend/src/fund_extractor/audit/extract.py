"""步骤一：审计报告 Word 表格提取 — 逐字移植自源 :965-1014。"""

from docx import Document
from openpyxl import Workbook


def extract_audit_fund_name(word_path):
    """从审计报告Word文档开头提取基金全称（到'投资基金'截止，包含这4个字）。与源逐字一致。"""
    doc = Document(word_path)
    for para in doc.paragraphs:
        text = para.text.strip()
        if not text:
            continue
        idx = text.find('投资基金')
        if idx >= 0:
            end_pos = idx + len('投资基金')
            substring = text[:end_pos]
            first_cn = None
            for i, ch in enumerate(substring):
                if '一' <= ch <= '鿿':
                    first_cn = i
                    break
            if first_cn is not None:
                return substring[first_cn:]
            return substring
    return ""


def extract_audit_one(word_path):
    """从审计报告Word提取表格到Workbook，同时提取基金全称。

    源 :999-1014 的纯函数化：sdata['extract_wbs'][prefix] 改为返回值。
    返回 (workbook, fund_full_name)；无表格时 (None, "")。
    """
    doc = Document(word_path)
    tables = doc.tables
    if not tables:
        return None, ""
    wb = Workbook()
    wb.remove(wb.active)
    for i, table in enumerate(tables, 1):
        new_sheet = wb.create_sheet(title=f"表格{i}")
        for row in table.rows:
            new_sheet.append([cell.text.strip() if cell.text and cell.text.strip() else None for cell in row.cells])
    fund_full_name = extract_audit_fund_name(word_path)
    return wb, fund_full_name
