"""
迁移脚本：将"审计报告表格命名规则-年报" sheet 合并进"表格命名规则（关键词）" sheet。

合并后的行，"报告类型"列取值为"审计报告"。
合并完成后删除原"审计报告表格命名规则-年报" sheet。

用法：
    cd backend && python scripts/migrate_audit_naming_rules_sheet.py
"""

from pathlib import Path

import openpyxl


AUDIT_SHEET_NAME = "审计报告表格命名规则-年报"
TARGET_SHEET_NAME = "表格命名规则（关键词）"
AUDIT_REPORT_TYPE = "审计报告"


def migrate(xlsx_path: Path) -> None:
    if not xlsx_path.exists():
        raise FileNotFoundError(f"表格提取规则表未找到: {xlsx_path}")

    wb = openpyxl.load_workbook(xlsx_path)
    print(f"迁移前 sheet 列表: {wb.sheetnames}")

    if AUDIT_SHEET_NAME not in wb.sheetnames:
        print(f"未找到 {AUDIT_SHEET_NAME}，无需迁移")
        return

    if TARGET_SHEET_NAME not in wb.sheetnames:
        print(f"未找到目标 sheet {TARGET_SHEET_NAME}，无法合并")
        return

    # 读取审计报告 sheet 的所有数据行
    audit_ws = wb[AUDIT_SHEET_NAME]
    audit_rows = list(audit_ws.iter_rows(values_only=True))
    if not audit_rows:
        print(f"{AUDIT_SHEET_NAME} 为空，无需迁移")
        return

    audit_headers = [str(c).strip() if c is not None else "" for c in audit_rows[0]]
    print(f"  {AUDIT_SHEET_NAME} 表头: {audit_headers}")

    col_map = {h: i for i, h in enumerate(audit_headers) if h}
    kw_idx = col_map.get("表格内容关键词")

    if kw_idx is None:
        print(f'  {AUDIT_SHEET_NAME} 缺少"表格内容关键词"列，跳过')
        return

    # 收集审计报告数据行
    audit_data = []
    for row in audit_rows[1:]:
        if all(c is None or str(c).strip() == "" for c in row):
            continue
        kw = str(row[kw_idx]).strip() if row[kw_idx] is not None else ""
        if not kw:
            continue
        table_names = []
        for i in range(1, 7):
            col = f"表格名称{i}"
            idx = col_map.get(col)
            if idx is not None and idx < len(row) and row[idx] is not None:
                val = str(row[idx]).strip()
                if val and val != "None":
                    table_names.append(val)
        if table_names:
            audit_data.append((kw, table_names))
    print(f"  从 {AUDIT_SHEET_NAME} 提取 {len(audit_data)} 条记录")

    # 读取目标 sheet 的表头，确定列结构
    target_ws = wb[TARGET_SHEET_NAME]
    target_headers = [str(c.value).strip() if c.value else "" for c in target_ws[1]]
    print(f"  {TARGET_SHEET_NAME} 表头: {target_headers}")

    target_col_map = {h: i for i, h in enumerate(target_headers) if h}
    rt_idx = target_col_map.get("报告类型")
    target_kw_idx = target_col_map.get("表格内容关键词")

    if rt_idx is None or target_kw_idx is None:
        print(f'  {TARGET_SHEET_NAME} 缺少"报告类型"或"表格内容关键词"列，无法合并')
        return

    # 追加审计报告数据到目标 sheet
    added = 0
    for kw, table_names in audit_data:
        new_row = [""] * len(target_headers)
        new_row[rt_idx] = AUDIT_REPORT_TYPE
        new_row[target_kw_idx] = kw
        for i, name in enumerate(table_names[:6], 1):
            col = f"表格名称{i}"
            idx = target_col_map.get(col)
            if idx is not None:
                new_row[idx] = name
        target_ws.append(new_row)
        added += 1

    print(f"  追加 {added} 条审计报告记录到 {TARGET_SHEET_NAME}")

    # 删除原审计报告 sheet
    del wb[AUDIT_SHEET_NAME]
    print(f"  已删除旧 sheet: {AUDIT_SHEET_NAME}")

    wb.save(xlsx_path)
    wb.close()

    print(f"\n迁移完成！")
    print(f"  迁移后 sheet 列表: {wb.sheetnames}")

    # 统计目标 sheet 各报告类型数量
    wb2 = openpyxl.load_workbook(xlsx_path, read_only=True, data_only=True)
    ws2 = wb2[TARGET_SHEET_NAME]
    rows2 = list(ws2.iter_rows(values_only=True))
    headers2 = [str(c).strip() if c else "" for c in rows2[0]]
    rt_i = headers2.index("报告类型")
    from collections import Counter
    type_counts = Counter(str(r[rt_i]).strip() for r in rows2[1:] if r[rt_i])
    for rt, cnt in sorted(type_counts.items()):
        print(f"    {rt}: {cnt} 条")
    wb2.close()


if __name__ == "__main__":
    repo_root = Path(__file__).resolve().parent.parent.parent
    xlsx = repo_root / "docs" / "rule_engine" / "表格提取规则表.xlsx"
    migrate(xlsx)
