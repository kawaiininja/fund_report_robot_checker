"""对真实 DB 跑双写一致性检查；违规时退出码 1（供 CI / 手工核查）。

用法：cd backend && PYTHONPATH=. python scripts/check_recon_dual_write_consistency.py
"""

from __future__ import annotations

import json
import sys

from app.core.database import SessionLocal
from app.services.ufa.recon_consistency import (
    check_dual_write_consistency,
    has_violations,
)


def main() -> int:
    db = SessionLocal()
    try:
        report = check_dual_write_consistency(db)
    finally:
        db.close()
    print(json.dumps(report, ensure_ascii=False, indent=2))
    if has_violations(report):
        print("双写一致性违规：存在孤儿 rule_no 或白名单外分叉", file=sys.stderr)
        return 1
    print("双写一致性检查通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
