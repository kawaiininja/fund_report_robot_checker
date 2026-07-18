"""DEPRECATED — 不再向 unified extraction_rule 影子表写入。

请改用：
    cd backend && PYTHONPATH=. python scripts/migrate_to_standalone_tables.py

该脚本将提取规则写入 ext_element_rule / ext_naming_rule / ext_rule_31。
"""
from __future__ import annotations

import sys


def main() -> int:
    print(
        "DEPRECATED: 003_import_extraction_rules.py 已停用，"
        "不再写入 unified extraction_rule。\n"
        "请改用: PYTHONPATH=. python scripts/migrate_to_standalone_tables.py"
    )
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
