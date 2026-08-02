"""生成的中报/季报钩稽规则落库（阶段 C）。

默认 --dry-run-only：只打印将写入的内容与冲突清单。
--apply：双写 recon_audit_detail（权威源）+ recon_current_rule/recon_cross_rule（UI 可见），
幂等（先删 rule_no 以 G-<目标>- 开头的行再插入），完成后 notify_rules_changed 热重载。

用法：
    cd backend && PYTHONPATH=. python scripts/materialize_generated_recon_rules.py --target 中报
    cd backend && PYTHONPATH=. python scripts/materialize_generated_recon_rules.py --target 中报 --apply
"""

from __future__ import annotations

import argparse
import json
import logging
import re
import sys
from collections import Counter
from pathlib import Path

logging.basicConfig(level=logging.INFO, format="%(message)s")
logger = logging.getLogger(__name__)

BACKEND_ROOT = Path(__file__).resolve().parent.parent
REPO_ROOT = BACKEND_ROOT.parent
sys.path.insert(0, str(BACKEND_ROOT / "src"))

from fund_extractor.reconciliation.report_rule_translator import GENERATED  # noqa: E402
from fund_extractor.reconciliation.report_token import (  # noqa: E402
    PERIOD_PREFIXES, QUARTER_PREFIXES, WS_RE,
)

SHEET_META_MODEL = {"当期勾稽": "ReconCurrentRule", "跨期勾稽": "ReconCrossRule"}

_PREFIX_RE = re.compile(
    rf"^({'|'.join(sorted(PERIOD_PREFIXES, key=len, reverse=True))})_")


def normalize_formula(formula: str) -> str:
    """去 period 前缀与空白后比对，用于与手工规则去重。"""
    text = WS_RE.sub("", formula or "")
    return _PREFIX_RE.sub("", text)


def generated_rule_no(target_label: str, source_rule_no: str) -> str:
    return f"G-{target_label}-{source_rule_no}"[:20]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--target", choices=["中报", "季报"], required=True)
    ap.add_argument("--input", default="", help="翻译结果 JSON（默认 output/translated_rules_<target>.json）")
    ap.add_argument("--apply", action="store_true", help="实际写库（默认 dry-run）")
    args = ap.parse_args()

    input_path = Path(args.input) if args.input else (
        REPO_ROOT / "output" / f"translated_rules_{args.target}.json")
    payload = json.loads(input_path.read_text(encoding="utf-8"))
    items = [i for i in payload["items"] if i["classification"] == GENERATED]
    logger.info("翻译结果 %s: 可生成 %d 条", input_path.name, len(items))

    from app.core.database import SessionLocal
    from app.models import models as m

    db = SessionLocal()
    try:
        # 源规则元数据（继承 problem_type/severity/基金类型等）
        source_rows = {
            (r.rule_sheet, r.rule_no): r for r in db.query(m.ReconAuditDetail).all()
        }
        # 现有手工规则（排除历史生成的 G-* 行），用于去重。
        # 手工规则仅在适用于该目标时阻断（空标签=全类型适用）。
        existing_manual = [
            r for r in db.query(m.ReconAuditDetail).all()
            if not r.rule_no.startswith("G-")
        ]
        manual_index: dict[tuple[str, str], list[set]] = {}
        for r in existing_manual:
            key = (r.rule_sheet, normalize_formula(r.standardized_formula))
            manual_index.setdefault(key, []).append(set(r.applicable_report_types or []))

        to_insert, conflicts, seen = [], [], set()
        for item in items:
            norm = normalize_formula(item["formula"])
            key = (item["rule_sheet"], item["target"], norm)
            if key in seen:
                conflicts.append((item, "生成结果内部重复"))
                continue
            seen.add(key)
            manual_tag_sets = manual_index.get((item["rule_sheet"], norm), [])
            if any(not tags or item["target"] in tags for tags in manual_tag_sets):
                conflicts.append((item, "与现有手工规则等价，手工优先"))
                continue
            src = source_rows.get((item["rule_sheet"], item["source_rule_no"]))
            to_insert.append((item, src))

        logger.info("去重后待写入 %d 条；冲突跳过 %d 条", len(to_insert), len(conflicts))
        for item, why in conflicts[:20]:
            logger.info("  [跳过] %s %s ← 年报 %s: %s",
                        item["rule_sheet"], item["target"], item["source_rule_no"], why)

        counts = Counter(i["rule_sheet"] for i, _ in to_insert)
        logger.info("待写入分布: %s", dict(counts))
        if not args.apply:
            logger.info("dry-run 模式，未写库。加 --apply 实际写入。")
            return

        # 幂等：清理本目标历史生成行（两张表同步）
        target_labels = [args.target] if args.target == "中报" else list(QUARTER_PREFIXES.values())
        deleted = 0
        for label in target_labels:
            like = f"G-{label}-%"
            deleted += db.query(m.ReconAuditDetail).filter(
                m.ReconAuditDetail.rule_no.like(like)).delete(synchronize_session=False)
            deleted += db.query(m.ReconCurrentRule).filter(
                m.ReconCurrentRule.rule_no.like(like)).delete(synchronize_session=False)
            deleted += db.query(m.ReconCrossRule).filter(
                m.ReconCrossRule.rule_no.like(like)).delete(synchronize_session=False)
        logger.info("清理历史生成行 %d 条", deleted)

        for item, src in to_insert:
            rule_no = generated_rule_no(item["target"], item["source_rule_no"])
            tags = [item["target"]]
            db.add(m.ReconAuditDetail(
                rule_sheet=item["rule_sheet"],
                rule_no=rule_no,
                standardized_formula=item["formula"],
                raw_formula=src.standardized_formula if src else item["source_formula"],
                problem_type=src.problem_type if src else None,
                severity=src.severity if src else None,
                applicable_fund_types=src.applicable_fund_types if src else None,
                excluded_fund_types=src.excluded_fund_types if src else None,
                applicable_report_types=tags,
            ))
            meta_model = getattr(m, SHEET_META_MODEL[item["rule_sheet"]])
            db.add(meta_model(
                rule_no=rule_no,
                formula=item["formula"],
                applicable_report_types=tags,
                remark=f"由年报规则 {item['source_rule_no']} 自动生成",
            ))

        db.commit()
        logger.info("写入完成: %d 条（双写 recon_audit_detail + 元数据表）", len(to_insert))

        from app.services.ufa.rule_change import notify_rules_changed
        result = notify_rules_changed(db, None, f"生成{args.target}钩稽规则 {len(to_insert)} 条")
        logger.info("规则热重载: %s", result)
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


if __name__ == "__main__":
    sys.exit(main())
