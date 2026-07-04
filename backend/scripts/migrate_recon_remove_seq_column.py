"""
迁移脚本：移除"勾稽规则表.xlsx"所有 sheet 中的"序号"列。

原因：Excel 自带的"序号"列与前端自动生成的序号列重复，导致 UI 出现两列序号。

用法：
    cd backend && python scripts/migrate_recon_remove_seq_column.py
"""

from pathlib import Path

import openpyxl


XLSX_NAME = "勾稽规则表.xlsx"
SEQ_COL_NAME = "序号"


def migrate(xlsx_path: Path) -> None:
    if not xlsx_path.exists():
        raise FileNotFoundError(f"勾稽规则表未找到: {xlsx_path}")

    wb = openpyxl.load_workbook(xlsx_path)
    print(f"处理前 sheets: {wb.sheetnames}")

    for sheet_name in wb.sheetnames:
        ws = wb[sheet_name]
        headers = [str(c.value).strip() if c.value else "" for c in ws[1]]

        if SEQ_COL_NAME not in headers:
            print(f"  {sheet_name}: 无'{SEQ_COL_NAME}'列，跳过")
            continue

        seq_col_idx = headers.index(SEQ_COL_NAME)  # 0-based

        # 删除整列（序号列）
        ws.delete_cols(seq_col_idx + 1, 1)  # openpyxl delete_cols 是 1-based

        # 验证删除后表头
        new_headers = [str(c.value).strip() if c.value else "" for c in ws[1]]
        removed_count = ws.max_row - 1
        print(f"  {sheet_name}: 已删除'{SEQ_COL_NAME}'列（原第{seq_col_idx + 1}列），剩余表头: {new_headers}")

    wb.save(xlsx_path)
    wb.close()

    print(f"\n迁移完成！")

    # 验证
    wb2 = openpyxl.load_workbook(xlsx_path, read_only=True, data_only=True)
    for name in wb2.sheetnames:
        ws = wb2[name]
        headers = [str(c.value).strip() if c.value else "" for c in ws[1]]
        print(f"  {name}: 表头={headers}, 数据行={ws.max_row - 1}")
    wb2.close()


if __name__ == "__main__":
    repo_root = Path(__file__).resolve().parent.parent.parent
    xlsx = repo_root / "docs" / "rule_engine" / XLSX_NAME
    migrate(xlsx)
