"""Python 规则元数据迁移 CLI 入口。

核心逻辑在 scripts/rule_migration/python_rule_migration.py。

用法：
    cd backend && python scripts/rule_migration/006_migrate_python_rules.py
"""
from app.core.database import SessionLocal
from scripts.rule_migration.python_rule_migration import migrate_python_rules


def main():
    db = SessionLocal()
    try:
        result = migrate_python_rules(db)
        print(f"Python 规则元数据迁移完成：")
        print(f"  总数: {result.total}")
        print(f"  新建: {result.imported}")
        print(f"  跳过(幂等): {result.skipped}")
        print(f"  错误: {len(result.errors)}")
        if result.errors:
            for err in result.errors[:10]:
                print(f"    - {err['func_name']}: {err['error']}")
    finally:
        db.close()


if __name__ == "__main__":
    main()
