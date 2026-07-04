"""分类树 seed CLI 入口 —— 初始化 rule_category 表 6 大一级分类及其子节点。

核心逻辑在 scripts/rule_migration/category_seed.py（便于被 seed.py 导入）。

用法：
    cd backend && python scripts/rule_migration/002_seed_categories.py
"""
from scripts.rule_migration.category_seed import seed_categories

if __name__ == "__main__":
    n = seed_categories()
    print(f"分类树 seed 完成，共 {n} 个节点")
