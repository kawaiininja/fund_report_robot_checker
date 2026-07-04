"""
迁移脚本：将"表格要素提取规则-年报/中报/季报"和"审计报告要素提取规则-年报"
四个 sheet 合并为一个"表格要素提取规则" sheet。

合并后的 sheet 列结构：报告类型 | 表格名称 | 表格总列数 | 项目所在列 | 数据起始列 |
项目起始行 | 列名1~列名18 | 分割列 | 分割关键词
其中"报告类型"取值为：年报 / 中报 / 季报 / 审计报告

用法：
    cd backend && python scripts/migrate_extraction_rules_sheets.py
"""

from pathlib import Path

import openpyxl


OLD_SHEET_MAP = {
    "表格要素提取规则-年报": "年报",
    "表格要素提取规则-中报": "中报",
    "表格要素提取规则-季报": "季报",
    "审计报告要素提取规则-年报": "审计报告",
}
NEW_SHEET_NAME = "表格要素提取规则"


def migrate(xlsx_path: Path) -> None:
    if not xlsx_path.exists():
        raise FileNotFoundError(f"表格提取规则表未找到: {xlsx_path}")

    wb = openpyxl.load_workbook(xlsx_path)
    print(f"迁移前 sheet 列表: {wb.sheetnames}")

    # 读取第一个旧 sheet 的表头，确定列结构
    old_headers = None
    for old_sheet_name in OLD_SHEET_MAP:
        if old_sheet_name in wb.sheetnames:
            ws = wb[old_sheet_name]
            old_headers = [str(c.value).strip() if c.value else "" for c in ws[1]]
            print(f"  {old_sheet_name} 表头: {old_headers}")
            break

    if old_headers is None:
        print("未找到任何旧 sheet，无需迁移")
        return

    # 收集所有旧 sheet 的数据，加上"报告类型"列
    merged_rows: list[list] = []
    for old_sheet_name, report_type in OLD_SHEET_MAP.items():
        if old_sheet_name not in wb.sheetnames:
            print(f"  跳过（不存在）: {old_sheet_name}")
            continue

        ws = wb[old_sheet_name]
        rows = list(ws.iter_rows(values_only=True))
        if not rows:
            print(f"  跳过（空 sheet）: {old_sheet_name}")
            continue

        headers = [str(c).strip() if c is not None else "" for c in rows[0]]
        col_map = {h: i for i, h in enumerate(headers) if h}

        count = 0
        for row in rows[1:]:
            if all(c is None or str(c).strip() == "" for c in row):
                continue
            # 构建"报告类型" + 原列数据（按 old_headers 顺序）
            new_row = [report_type]
            for h in old_headers:
                if not h:
                    new_row.append("")
                    continue
                idx = col_map.get(h)
                if idx is not None and idx < len(row) and row[idx] is not None:
                    new_row.append(str(row[idx]).strip())
                else:
                    new_row.append("")
            merged_rows.append(new_row)
            count += 1
        print(f"  {old_sheet_name}: 提取 {count} 条记录（报告类型={report_type}）")

    # 新表头：报告类型 + 原表头（过滤空表头）
    new_headers = ["报告类型"] + [h for h in old_headers if h]

    # 如果新 sheet 已存在则删除重建
    if NEW_SHEET_NAME in wb.sheetnames:
        print(f"  删除已存在的 {NEW_SHEET_NAME} sheet")
        del wb[NEW_SHEET_NAME]

    # 创建新 sheet（放在第一个旧 sheet 的位置）
    insert_idx = None
    for i, name in enumerate(wb.sheetnames):
        if name in OLD_SHEET_MAP:
            insert_idx = i
            break
    if insert_idx is None:
        insert_idx = 0

    new_ws = wb.create_sheet(NEW_SHEET_NAME, index=insert_idx)
    new_ws.append(new_headers)
    for row_data in merged_rows:
        new_ws.append(row_data)

    # 删除旧 sheet
    for old_sheet_name in OLD_SHEET_MAP:
        if old_sheet_name in wb.sheetnames:
            del wb[old_sheet_name]
            print(f"  已删除旧 sheet: {old_sheet_name}")

    wb.save(xlsx_path)
    wb.close()

    print(f"\n迁移完成！")
    print(f"  新 sheet: {NEW_SHEET_NAME}, 共 {len(merged_rows)} 条数据")
    print(f"  新表头: {new_headers}")

    # 统计
    from collections import Counter
    type_counts = Counter(r[0] for r in merged_rows)
    for rt, cnt in sorted(type_counts.items()):
        print(f"    {rt}: {cnt} 条")

    # 重新打开验证
    wb2 = openpyxl.load_workbook(xlsx_path, read_only=True, data_only=True)
    print(f"\n  迁移后 sheet 列表: {wb2.sheetnames}")
    wb2.close()


if __name__ == "__main__":
    repo_root = Path(__file__).resolve().parent.parent.parent
    xlsx = repo_root / "docs" / "rule_engine" / "表格提取规则表.xlsx"
    migrate(xlsx)
