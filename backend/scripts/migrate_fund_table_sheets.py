"""
迁移脚本：将"基金表格信息-年报/中报/季报"三个 sheet 合并为一个"基金表格信息" sheet。

合并后的 sheet 列结构：基金代码 | 报告类型 | 采集到的sheet名称
其中"报告类型"取值为：年报 / 中报 / 季报

用法：
    cd backend && python scripts/migrate_fund_table_sheets.py
"""

from pathlib import Path

import openpyxl


OLD_SHEET_MAP = {
    "基金表格信息-年报": "年报",
    "基金表格信息-中报": "中报",
    "基金表格信息-季报": "季报",
}
NEW_SHEET_NAME = "基金表格信息"
NEW_HEADERS = ["基金代码", "报告类型", "采集到的sheet名称"]


def migrate(xlsx_path: Path) -> None:
    if not xlsx_path.exists():
        raise FileNotFoundError(f"基金信息表未找到: {xlsx_path}")

    wb = openpyxl.load_workbook(xlsx_path)
    print(f"迁移前 sheet 列表: {wb.sheetnames}")

    # 收集所有旧 sheet 的数据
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

        # 第一行是表头，从第二行开始
        headers = [str(c).strip() if c is not None else "" for c in rows[0]]
        print(f"  读取 {old_sheet_name}: 表头={headers}, 数据行={len(rows) - 1}")

        # 找到列索引
        col_map = {h: i for i, h in enumerate(headers) if h}
        code_idx = col_map.get("基金代码")
        tables_idx = col_map.get("采集到的sheet名称")

        if code_idx is None:
            print(f'    警告: {old_sheet_name} 缺少"基金代码"列，跳过')
            continue

        count = 0
        for row in rows[1:]:
            if all(c is None or str(c).strip() == "" for c in row):
                continue
            code = str(row[code_idx]).strip() if row[code_idx] is not None else ""
            if not code or code == "None":
                continue
            tables = ""
            if tables_idx is not None and tables_idx < len(row) and row[tables_idx] is not None:
                tables = str(row[tables_idx]).strip()
            merged_rows.append([code, report_type, tables])
            count += 1
        print(f"    提取 {count} 条记录（报告类型={report_type}）")

    # 如果新 sheet 已存在则删除重建
    if NEW_SHEET_NAME in wb.sheetnames:
        print(f"  删除已存在的 {NEW_SHEET_NAME} sheet")
        del wb[NEW_SHEET_NAME]

    # 创建新 sheet（放在"基金类别信息"之后）
    new_ws = wb.create_sheet(NEW_SHEET_NAME)
    new_ws.append(NEW_HEADERS)
    for row_data in merged_rows:
        new_ws.append(row_data)

    # 调整 sheet 顺序：基金类别信息 → 基金表格信息 → 其余
    desired_order = ["基金类别信息", NEW_SHEET_NAME]
    existing = [s for s in wb.sheetnames if s not in desired_order]
    final_order = [s for s in desired_order if s in wb.sheetnames] + existing
    wb._sheets = [wb[name] for name in final_order]

    # 删除旧 sheet
    for old_sheet_name in OLD_SHEET_MAP:
        if old_sheet_name in wb.sheetnames:
            del wb[old_sheet_name]
            print(f"  已删除旧 sheet: {old_sheet_name}")

    wb.save(xlsx_path)
    wb.close()

    print(f"\n迁移完成！")
    print(f"  新 sheet: {NEW_SHEET_NAME}, 共 {len(merged_rows)} 条数据")
    print(f"  迁移后 sheet 列表: {final_order}")

    # 按报告类型统计
    from collections import Counter
    type_counts = Counter(r[1] for r in merged_rows)
    for rt, cnt in type_counts.items():
        print(f"    {rt}: {cnt} 条")


if __name__ == "__main__":
    repo_root = Path(__file__).resolve().parent.parent.parent
    xlsx = repo_root / "docs" / "rule_engine" / "基金信息表.xlsx"
    migrate(xlsx)
