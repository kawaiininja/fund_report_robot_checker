"""给年报专属的未标记跨期规则批量打 ["年报"] 标签。

背景：跨期规则的 applicable_report_types 为空历史语义=全类型适用，
年报章节公式（8.1/10/7.3 等）在中报 run 中与 G-中报 生成规则重复出现
（2024 中报 UFA-192/194/607/609…），且以年报编号展示。
本脚本对当前侧引用年报专属章节（7./8./9./10 开头）或分离式年度期间标签
（_本年度/_上年度/_前年度 结尾）的未标记跨期规则打 ["年报"]，
双写 recon_audit_detail（权威源）+ recon_cross_rule（UI 可见），完成后热重载。

用法：
    cd backend && PYTHONPATH=. python scripts/tag_annual_cross_rules.py          # dry-run
    cd backend && PYTHONPATH=. python scripts/tag_annual_cross_rules.py --apply
"""

from __future__ import annotations

import argparse
import logging
import re
import sys
from pathlib import Path

logging.basicConfig(level=logging.INFO, format="%(message)s")
logger = logging.getLogger(__name__)

BACKEND_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND_ROOT / "src"))

from fund_extractor.reconciliation.formula_parser import (  # noqa: E402
    FormulaParseError, FormulaParser,
)
from fund_extractor.reconciliation.report_rule_translator import (  # noqa: E402
    collect_field_refs,
)
from fund_extractor.reconciliation.report_token import split_period_prefix  # noqa: E402

# 年报专属章节：中报依次映射为 6./7./8./9.（见 config/chapter_mapping._ANNUAL_TO_SEMI）
_ANNUAL_CHAPTER_RE = re.compile(r"^(?:7\.|8\.|9\.|10(?:\.| ))")
# 分离式年度期间标签（…_上年度 结尾）：中报/季报对应表无这些列。
# 粘合式本年度（实收基金本年度）不排除：中报 6.3「本年度」列就是本期，合法。
_ANNUAL_PERIOD_SUFFIX_RE = re.compile(
    r"_(?:本年度|上年度|前年度)(?:（份额[一二三四五六]）)?$"
)

_parser = FormulaParser()


def is_annual_anchored(formula: str) -> bool:
    """未标记跨期规则是否年报锚定（当前侧引用年报专属章节/期间标签）。"""
    try:
        equation = _parser.parse(formula)
    except FormulaParseError:
        return False
    refs: list[str] = []
    collect_field_refs(equation.left, refs)
    collect_field_refs(equation.right, refs)
    unprefixed = [r for r in refs if not split_period_prefix(r)[0]]
    return any(
        _ANNUAL_CHAPTER_RE.match(ref) or _ANNUAL_PERIOD_SUFFIX_RE.search(ref)
        for ref in unprefixed
    )


def _effectively_untagged(tags) -> bool:
    return not tags


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true", help="实际写库（默认 dry-run）")
    args = ap.parse_args()

    from app.core.database import SessionLocal
    from app.models import models as m

    db = SessionLocal()
    try:
        detail_rows = (
            db.query(m.ReconAuditDetail)
            .filter(m.ReconAuditDetail.rule_sheet == "跨期勾稽")
            .all()
        )
        to_tag = [
            row for row in detail_rows
            if not row.rule_no.startswith("G-")
            and _effectively_untagged(row.applicable_report_types)
            and is_annual_anchored(row.standardized_formula)
        ]
        logger.info("未标记跨期规则 %d 条，其中年报锚定 %d 条",
                    sum(1 for r in detail_rows
                        if not r.rule_no.startswith("G-")
                        and _effectively_untagged(r.applicable_report_types)),
                    len(to_tag))
        for row in to_tag[:15]:
            logger.info("  [打标] %s: %s", row.rule_no, row.standardized_formula[:80])
        if not args.apply:
            logger.info("dry-run 模式，未写库。加 --apply 实际写入。")
            return 0

        tagged_nos = {row.rule_no for row in to_tag}
        for row in to_tag:
            row.applicable_report_types = ["年报"]
        ui_updated = 0
        for ui_row in db.query(m.ReconCrossRule).all():
            if ui_row.rule_no in tagged_nos and _effectively_untagged(
                    ui_row.applicable_report_types):
                ui_row.applicable_report_types = ["年报"]
                ui_updated += 1
        db.commit()
        logger.info("打标完成: recon_audit_detail %d 条, recon_cross_rule %d 条",
                    len(to_tag), ui_updated)

        from app.services.ufa.rule_change import notify_rules_changed
        result = notify_rules_changed(db, None, f"跨期规则打年报标签 {len(to_tag)} 条")
        logger.info("规则热重载: %s", result)
        return 0
    finally:
        db.close()


if __name__ == "__main__":
    raise SystemExit(main())
