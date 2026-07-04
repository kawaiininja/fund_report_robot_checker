"""分类规则导入 CLI 入口 —— 从 filename_parser 提取分类逻辑，落库到 classification_rule 表。

核心逻辑在 app/services/rule_migration/classification_rule_importer.py。

用法：
    cd backend && python scripts/rule_migration/004_import_classification_rules.py
"""
from app.core.database import SessionLocal
from app.services.rule_migration.classification_rule_importer import (
    import_classification_rules,
)


def main():
    db = SessionLocal()
    try:
        result = import_classification_rules(db)
        print(f"分类规则导入完成：")
        print(f"  总行数: {result.total_rows}")
        print(f"  新建: {result.imported}")
        print(f"  更新: {result.updated}")
        print(f"  跳过(幂等): {result.skipped}")
        print(f"  错误: {len(result.errors)}")
        print(f"  批次ID: {result.import_batch_id}")
        print(f"  production_enabled: 全部 false（阶段二灰度预览，需黄金回归通过后启用）")
        if result.errors:
            print("  错误明细:")
            for err in result.errors[:10]:
                print(f"    - {err['code']}: {err['error']}")
    finally:
        db.close()


if __name__ == "__main__":
    main()
