"""修复 4 条季报规则（G-一/二/三/四季报-7）的 SUM 枚举式公式。

背景（issue 198f3059）：recon_audit_detail.standardized_formula 中这 4 条规则
把「父级总额 = SUM(子级份额)」写成了两参数枚举 SUM(…（份额一）, …（份额二）)，
evaluator 对多参数 SUM 逐项精确求值、不走兄弟份额聚合，4 季报新增 I 类份额
（份额三）后求和漏掉该份额，UFA-G-四季报-7 误报差值 297,860.74。

修复：改回单参数 SUM(…（份额一）)，由 _share_sibling_values 按当期实际抽取到的
兄弟份额动态聚合，兼容份额类别增减。目标公式直接取 recon_current_rule 镜像
（镜像已是单参数正确形态），修复后双写天然一致。

用法：
    cd backend && /opt/anaconda3/bin/python3.12 scripts/fix_quarterly_share_sum_rules.py
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

_BACKEND = Path(__file__).resolve().parent.parent
if str(_BACKEND) not in sys.path:
    sys.path.insert(0, str(_BACKEND))

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.models import ReconAuditDetail, ReconCurrentRule
from app.services.ufa.rule_change import notify_rules_changed, validate_recon_formula

RULE_NOS = ["G-一季报-7", "G-二季报-7", "G-三季报-7", "G-四季报-7"]
# 待修复的枚举形态：SUM(…（份额一）,…（份额二）)
_ENUM_SUM_RE = re.compile(r"SUM\([^)]*（份额一）[^)]*（份额二）[^)]*\)")


def main() -> int:
    engine = create_engine(settings.DATABASE_URL)
    db = Session(engine)

    print("[1] 修复 recon_audit_detail.standardized_formula（对齐镜像单参数形态）")
    for rule_no in RULE_NOS:
        detail = db.query(ReconAuditDetail).filter(
            ReconAuditDetail.rule_sheet == "当期勾稽",
            ReconAuditDetail.rule_no == rule_no,
        ).one()
        mirror = db.query(ReconCurrentRule).filter(
            ReconCurrentRule.rule_no == rule_no,
        ).one()

        if not _ENUM_SUM_RE.search(detail.standardized_formula):
            print(f"    - {rule_no}: 非枚举形态，跳过")
            continue
        new_formula = mirror.formula
        if _ENUM_SUM_RE.search(new_formula):
            print(f"    ✗ {rule_no}: 镜像公式仍是枚举形态: {new_formula}")
            return 1

        check = validate_recon_formula(new_formula, rule_no=rule_no, rule_sheet="当期勾稽")
        if not check["valid"]:
            print(f"    ✗ {rule_no} 新公式语法校验失败: {check['error']}")
            return 1
        if check["warnings"]:
            print(f"    {rule_no} 语义警告: {check['warnings']}")

        print(f"    {rule_no}:")
        print(f"      旧: {detail.standardized_formula}")
        print(f"      新: {new_formula}")
        detail.standardized_formula = new_formula
        # raw_formula 保留年报规则 7 的原始血缘，不覆盖。

    db.commit()
    print("    ✓ 已提交")

    print("\n[2] 热重载")
    result = notify_rules_changed(db, None, "fix 季报 G-*-7 下属分级份额 SUM 枚举→单参数动态聚合")
    print(f"    ✓ {result}")

    db.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
