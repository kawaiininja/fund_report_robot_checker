"""提取规则导入 CLI 入口 —— 从 Excel 导入 extraction_rule 表。

核心逻辑在 app/services/rule_migration/extraction_rule_importer.py。

用法：
    cd backend && python scripts/rule_migration/003_import_extraction_rules.py <excel_path>
    cd backend && python scripts/rule_migration/003_import_extraction_rules.py  # 使用 UFA_RULES_DIR
"""
import sys
from pathlib import Path

from app.core.config import settings
from app.core.database import SessionLocal
from app.services.rule_migration.extraction_rule_importer import (
    import_extraction_rules_from_excel,
)


def main():
    if len(sys.argv) > 1:
        excel_path = Path(sys.argv[1])
    else:
        rules_dir = settings.UFA_RULES_DIR
        if not rules_dir:
            print("错误：未指定 Excel 路径，且 UFA_RULES_DIR 未配置")
            sys.exit(1)
        excel_path = Path(rules_dir) / "表格提取规则表.xlsx"

    if not excel_path.exists():
        print(f"错误：Excel 文件不存在: {excel_path}")
        sys.exit(1)

    db = SessionLocal()
    try:
        result = import_extraction_rules_from_excel(db, excel_path)
        print(f"提取规则导入完成：")
        print(f"  总行数: {result.total_rows}")
        print(f"  新建: {result.imported}")
        print(f"  更新: {result.updated}")
        print(f"  跳过(幂等): {result.skipped}")
        print(f"  错误: {len(result.errors)}")
        print(f"  批次ID: {result.import_batch_id}")
        if result.errors:
            print("  错误明细:")
            for err in result.errors[:10]:
                print(f"    - {err['report_type']}/{err['table_name']}: {err['error']}")
    finally:
        db.close()


if __name__ == "__main__":
    main()
