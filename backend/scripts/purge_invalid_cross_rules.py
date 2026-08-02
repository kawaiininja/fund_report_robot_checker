"""清除语义校验注定失败的跨期垃圾规则（方案 A）。

背景：规则库（recon_audit_detail）中存在窗口/份额/指标错配的跨期规则
（如 UFA-313：过去三个月标准差 = 二季报_..._过去三年基准标准差；UFA-2：
份额一主代码 = 去年报份额二主代码），是 LHS×RHS 笛卡尔积生成物，在任何
报告类型上都不可能成立。它们历史上被"历史报告缺失跳过"掩盖，中报 run 上
二季报_ 自期别名解析生效后进入语义校验，以 formula_parse_failed 暴露
（2024 中报 cross run 50 条）。

本脚本用引擎同款 validate_formula_semantics 全量扫描 recon_audit_detail 的
跨期勾稽规则，删除全部命中项（含 G- 生成规则——它们是垃圾源规则的忠实
翻译，源删除后重新生成不会再产生），双写删除 recon_cross_rule（UI），
完成后热重载。

用法：
    cd backend && PYTHONPATH=. python scripts/purge_invalid_cross_rules.py          # dry-run
    cd backend && PYTHONPATH=. python scripts/purge_invalid_cross_rules.py --apply
"""

from __future__ import annotations

import argparse
import logging
import sys
from collections import Counter
from pathlib import Path

logging.basicConfig(level=logging.INFO, format="%(message)s")
logger = logging.getLogger(__name__)

BACKEND_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND_ROOT / "src"))

from fund_extractor.reconciliation.formula_semantics import (  # noqa: E402
    validate_formula_semantics,
)


def semantic_warning_types(formula: str, rule_no: str = "",
                           rule_sheet: str = "跨期勾稽") -> list[str]:
    """公式命中的语义错配类型列表；空列表 = 规则语义合法。"""
    return [
        w["warning_type"]
        for w in validate_formula_semantics(formula, rule_no=rule_no, rule_sheet=rule_sheet)
    ]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true", help="实际删库（默认 dry-run）")
    args = ap.parse_args()

    from app.core.database import SessionLocal
    from app.models import models as m

    db = SessionLocal()
    try:
        rows = (
            db.query(m.ReconAuditDetail)
            .filter(m.ReconAuditDetail.rule_sheet == "跨期勾稽")
            .all()
        )
        invalid, generated_invalid = [], []
        for row in rows:
            types = semantic_warning_types(
                row.standardized_formula, rule_no=str(row.rule_no))
            if not types:
                continue
            if str(row.rule_no).startswith("G-"):
                generated_invalid.append((row, types))
            else:
                invalid.append((row, types))

        all_invalid = invalid + generated_invalid
        type_counts = Counter(t for _, types in all_invalid for t in types)
        logger.info("跨期勾稽规则共 %d 条；语义无效 %d 条（人工 %d + G- 翻译 %d）（%s）",
                    len(rows), len(all_invalid), len(invalid),
                    len(generated_invalid), dict(type_counts))
        for row, types in invalid[:15]:
            logger.info("  [删除] UFA-%s %s: %s",
                        row.rule_no, types, row.standardized_formula[:70])
        for row, types in generated_invalid[:5]:
            logger.info("  [删除] %s %s: %s",
                        row.rule_no, types, row.standardized_formula[:70])
        if not args.apply:
            logger.info("dry-run 模式，未删库。加 --apply 实际删除。")
            return 0

        delete_nos = {row.rule_no for row, _ in all_invalid}
        for row, _ in all_invalid:
            db.delete(row)
        ui_deleted = (
            db.query(m.ReconCrossRule)
            .filter(m.ReconCrossRule.rule_no.in_(delete_nos))
            .delete(synchronize_session=False)
        )
        db.commit()
        logger.info("删除完成: recon_audit_detail %d 条, recon_cross_rule %d 条",
                    len(all_invalid), ui_deleted)

        from app.services.ufa.rule_change import notify_rules_changed
        result = notify_rules_changed(db, None, f"清除语义无效跨期规则 {len(all_invalid)} 条")
        logger.info("规则热重载: %s", result)
        return 0
    finally:
        db.close()


if __name__ == "__main__":
    raise SystemExit(main())
