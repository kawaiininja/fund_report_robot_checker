"""DEPRECATED — 不再向 unified reconciliation_rule 影子表写入。

请改用：
    cd backend && PYTHONPATH=. python scripts/migrate_to_standalone_tables.py

该脚本将勾稽规则写入 recon_* / recon_audit_detail。
"""
from __future__ import annotations

import sys


def main() -> int:
    print(
        "DEPRECATED: 005_import_reconciliation_rules.py 已停用，"
        "不再写入 unified reconciliation_rule。\n"
        "请改用: PYTHONPATH=. python scripts/migrate_to_standalone_tables.py"
    )
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
