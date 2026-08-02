"""年报钩稽规则 → 中报/季报规则翻译（阶段 B 入口）。

读取 recon_audit_detail 中的年报基准规则（tag 含「年报」或未标记），
用 report_canonicals_v1.json 映射翻译，输出翻译结果 JSON。

用法：
    cd backend && PYTHONPATH=. python scripts/translate_recon_rules.py --target 中报
    cd backend && PYTHONPATH=. python scripts/translate_recon_rules.py --target 季报
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
from collections import Counter
from dataclasses import asdict
from pathlib import Path

logging.basicConfig(level=logging.INFO, format="%(message)s")
logger = logging.getLogger(__name__)

BACKEND_ROOT = Path(__file__).resolve().parent.parent
REPO_ROOT = BACKEND_ROOT.parent
sys.path.insert(0, str(BACKEND_ROOT / "src"))

from fund_extractor.reconciliation.report_rule_translator import (  # noqa: E402
    GENERATED, RuleTranslator,
)
from fund_extractor.reconciliation.report_token import (  # noqa: E402
    ANNUAL_HISTORY_PREFIXES, QUARTER_PREFIXES, split_period_prefix,
)

CANONICALS = BACKEND_ROOT / "src" / "fund_extractor" / "config" / "report_canonicals_v1.json"


def load_annual_baseline(db) -> list:
    """年报基准规则：tag 含年报或未标记，且不含中报/季报 period 前缀引用。"""
    from app.models.models import ReconAuditDetail
    from fund_extractor.reconciliation.report_rule_translator import collect_field_refs
    from fund_extractor.reconciliation.formula_parser import FormulaParser, FormulaParseError

    parser = FormulaParser()
    baseline, skipped_foreign = [], 0
    for row in db.query(ReconAuditDetail).all():
        tags = row.applicable_report_types or []
        if tags and "年报" not in tags:
            continue
        try:
            eq = parser.parse(row.standardized_formula)
        except FormulaParseError:
            continue
        refs: list[str] = []
        collect_field_refs(eq.left, refs)
        collect_field_refs(eq.right, refs)
        prefixes = {split_period_prefix(r)[0] for r in refs}
        if any(p and p not in ANNUAL_HISTORY_PREFIXES for p in prefixes):
            skipped_foreign += 1
            continue  # 引用中报_/一季报_ 等的规则不是年报锚定规则
        baseline.append(row)
    logger.info("年报基准规则 %d 条（跳过非年报锚定 %d 条）", len(baseline), skipped_foreign)
    return baseline


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--target", choices=["中报", "季报"], required=True)
    ap.add_argument("--out", default="")
    args = ap.parse_args()

    out_path = Path(args.out) if args.out else (
        REPO_ROOT / "output" / f"translated_rules_{args.target}.json")

    from app.core.database import SessionLocal

    translator = RuleTranslator(CANONICALS)
    db = SessionLocal()
    try:
        baseline = load_annual_baseline(db)
    finally:
        db.close()

    quarters = list(QUARTER_PREFIXES) if args.target == "季报" else [None]
    results = []
    counts = Counter()
    for row in baseline:
        for quarter in quarters:
            res = translator.translate(
                formula=row.standardized_formula,
                rule_sheet=row.rule_sheet,
                rule_no=row.rule_no,
                target_type=args.target,
                quarter=quarter,
            )
            counts[res.classification] += 1
            results.append(asdict(res))

    payload = {
        "target": args.target,
        "canonicals": str(CANONICALS),
        "summary": dict(counts),
        "items": results,
    }
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    generated = counts.get(GENERATED, 0)
    logger.info("目标 %s: 合计 %d 条翻译结果，可生成 %d 条；分类分布 %s",
                args.target, len(results), generated, dict(counts))
    logger.info("写出 %s", out_path)


if __name__ == "__main__":
    sys.exit(main())
