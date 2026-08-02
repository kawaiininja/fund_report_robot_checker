"""从报告中心真实抽取数据挖掘年报/中报/季报口径映射（阶段 A）。

输入：ufa_extraction_run + ufa_field_value（按 report_type 聚合 ufa_address 并集）。
产出：
  - backend/src/fund_extractor/config/report_canonicals_v1.json  机读映射（人工确认后供翻译器使用）
  - output/report_canonicals_review.xlsx                          人审报表（表映射/尾部差异/覆盖度风险）

用法：
    cd backend && PYTHONPATH=. python scripts/mine_report_canonicals.py
"""

from __future__ import annotations

import json
import logging
import sys
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

logging.basicConfig(level=logging.INFO, format="%(message)s")
logger = logging.getLogger(__name__)

BACKEND_ROOT = Path(__file__).resolve().parent.parent
REPO_ROOT = BACKEND_ROOT.parent
sys.path.insert(0, str(BACKEND_ROOT / "src"))

from fund_extractor.reconciliation.report_token import (  # noqa: E402
    ANNUAL_FLOW_LABEL_RE,
    ANNUAL_HISTORY_PREFIXES,
    NOISE_TABLE_BODIES,
    WS_RE,
    norm_body,
    parse_token,
    split_period_prefix,
)

REPORT_TYPES = ("年报", "中报", "季报")
JSON_OUT = BACKEND_ROOT / "src" / "fund_extractor" / "config" / "report_canonicals_v1.json"
EXCEL_OUT = REPO_ROOT / "output" / "report_canonicals_review.xlsx"


def collect_canonicals(db) -> dict:
    """按报告类型聚合真实口径：{report_type: {body_key: {...}}}。"""
    from app.models.models import UFAExtractionRun, UFAFieldValue

    rows = (
        db.query(UFAExtractionRun.report_type, UFAExtractionRun.id, UFAFieldValue.ufa_address)
        .join(UFAFieldValue, UFAFieldValue.run_id == UFAExtractionRun.id)
        .all()
    )
    run_ids_by_type: dict[str, set] = defaultdict(set)
    tables: dict[str, dict] = {rt: defaultdict(lambda: {
        "chapters": Counter(), "tails": set(),
        "runs": set(), "example": "",
    }) for rt in REPORT_TYPES}
    noise = Counter()

    for report_type, run_id, address in rows:
        rt = (report_type or "").strip()
        if rt not in REPORT_TYPES:
            rt = "季报" if "季报" in rt else rt
        if rt not in REPORT_TYPES:
            continue
        run_ids_by_type[rt].add(str(run_id))
        raw = WS_RE.sub(" ", (address or "").strip())
        head = raw.split("_", 1)[0]
        if any(word in head for word in NOISE_TABLE_BODIES):
            noise["noise_table"] += 1
            continue
        parsed = parse_token(raw)
        if not parsed:
            noise["unparsable"] += 1
            continue
        chapter, body, tail = parsed
        key = norm_body(body)
        if not key:
            noise["empty_body"] += 1
            continue
        slot = tables[rt][key]
        slot["chapters"][chapter] += 1
        slot["runs"].add(str(run_id))
        slot["example"] = slot["example"] or f"{chapter} {body}"
        if tail:
            slot["tails"].add(tail)

    logger.info("噪声剔除: %s", dict(noise))
    return {
        rt: {"run_count": len(run_ids_by_type[rt]), "tables": tables[rt]}
        for rt in REPORT_TYPES
    }


def majority_chapter(chapters: Counter) -> str:
    return chapters.most_common(1)[0][0] if chapters else ""


def build_table_mapping(canonicals: dict, annual_rule_tables: set[str]) -> dict:
    """年报表 → 中报/季报表 映射，含状态与尾部映射差异。"""
    mapping: dict[str, dict] = {}

    for body_key, slot in sorted(canonicals["年报"]["tables"].items()):
        annual_chapter = majority_chapter(slot["chapters"])
        body_example = slot["example"].split(" ", 1)[1] if " " in slot["example"] else slot["example"]
        annual_table = f"{annual_chapter} {body_example}"
        entry: dict = {
            "body_key": body_key,
            "annual_chapter": annual_chapter,
            "annual_table": annual_table,
            "annual_runs": len(slot["runs"]),
            "referenced_by_rules": body_key in annual_rule_tables,
            "targets": {},
            "status": "ok",
        }
        for target_type in ("中报", "季报"):
            target_slot = canonicals[target_type]["tables"].get(body_key)
            if not target_slot:
                entry["targets"][target_type] = None
                continue
            tgt_chapter = majority_chapter(target_slot["chapters"])
            tgt_body = target_slot["example"].split(" ", 1)[1] if " " in target_slot["example"] else target_slot["example"]
            run_count = max(canonicals[target_type]["run_count"], 1)
            confidence = round(len(target_slot["runs"]) / run_count, 2)
            annual_tails = slot["tails"]
            target_tails = target_slot["tails"]
            missing = sorted(annual_tails - target_tails)
            untranslatable = [t for t in missing if ANNUAL_FLOW_LABEL_RE.search(t)]
            entry["targets"][target_type] = {
                "table": f"{tgt_chapter} {tgt_body}",
                "chapter": tgt_chapter,
                "confidence": confidence,
                "ambiguous_chapter": len(target_slot["chapters"]) > 1,
                "chapters_seen": dict(target_slot["chapters"]),
                "tails": {
                    "direct": sorted(annual_tails & target_tails),
                    "untranslatable_flow": sorted(untranslatable),
                    "unmatched": sorted(t for t in missing if t not in untranslatable),
                    "target_only": sorted(target_tails - annual_tails),
                },
            }
        statuses = []
        for target_type in ("中报", "季报"):
            tgt = entry["targets"][target_type]
            if tgt is None:
                statuses.append("missing")
            elif tgt["ambiguous_chapter"]:
                statuses.append("ambiguous")
            elif tgt["confidence"] < 1.0:
                statuses.append("low_confidence")
            else:
                statuses.append("ok")
        entry["status"] = "ok" if all(s == "ok" for s in statuses) else (
            "missing" if all(s == "missing" for s in statuses) else "/".join(statuses)
        )
        mapping[annual_table] = entry
    return mapping


def collect_annual_rule_tables(db) -> set[str]:
    """现有年报规则引用的年报表集合（用于交叉验证挖掘覆盖度）。

    只统计无 period 前缀（年报当前侧）与 去年报/前年报 前缀（年报历史侧）的引用；
    一季报_/中报_ 等前缀指向其他报告类型的表，不计入。
    """
    from app.models.models import ReconAuditDetail
    from fund_extractor.reconciliation.formula_ast import BinaryOp, FieldRef, FunctionCall
    from fund_extractor.reconciliation.formula_parser import FormulaParser, FormulaParseError

    parser = FormulaParser()
    tables: set[str] = set()
    failures = 0

    def walk(expr):
        if isinstance(expr, FieldRef):
            prefix, _ = split_period_prefix(expr.token)
            if prefix and prefix not in ANNUAL_HISTORY_PREFIXES:
                return
            parsed = parse_token(expr.token)
            if parsed:
                tables.add(norm_body(parsed[1]))
        elif isinstance(expr, BinaryOp):
            walk(expr.left)
            walk(expr.right)
        elif isinstance(expr, FunctionCall):
            for arg in expr.args:
                walk(arg)

    for row in db.query(ReconAuditDetail).all():
        tags = row.applicable_report_types or []
        if tags and "年报" not in tags:
            continue  # 只校验年报基准规则（含未标记的）
        try:
            eq = parser.parse(row.standardized_formula)
        except FormulaParseError:
            failures += 1
            continue
        walk(eq.left)
        walk(eq.right)
    if failures:
        logger.warning("年报规则解析失败 %d 条", failures)
    return tables


def main():
    from app.core.database import SessionLocal

    db = SessionLocal()
    try:
        canonicals = collect_canonicals(db)
        for rt in REPORT_TYPES:
            info = canonicals[rt]
            logger.info("%s: %d runs, %d 表", rt, info["run_count"], len(info["tables"]))

        annual_rule_tables = collect_annual_rule_tables(db)
        logger.info("年报规则引用表（去份额归一后）: %d", len(annual_rule_tables))

        mapping = build_table_mapping(canonicals, annual_rule_tables)

        annual_missing = sorted(annual_rule_tables - set(canonicals["年报"]["tables"].keys()))
        if annual_missing:
            logger.warning("规则引用但年报快照缺失的表 %d 个（覆盖度风险）: %s",
                           len(annual_missing), annual_missing[:10])

        payload = {
            "version": "v1",
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "sources": {
                rt: {
                    "run_count": canonicals[rt]["run_count"],
                    "table_count": len(canonicals[rt]["tables"]),
                } for rt in REPORT_TYPES
            },
            "rule_referenced_tables_missing_in_annual_snapshot": annual_missing,
            "tables": mapping,
        }
        JSON_OUT.parent.mkdir(parents=True, exist_ok=True)
        JSON_OUT.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        logger.info("写出 %s", JSON_OUT)

        write_review_excel(mapping, canonicals, annual_missing)
        logger.info("写出 %s", EXCEL_OUT)

        counts = Counter(e["status"] for e in mapping.values())
        logger.info("表映射状态分布: %s", dict(counts))
    finally:
        db.close()


def write_review_excel(mapping: dict, canonicals: dict, annual_missing: list[str]):
    rows_table, rows_tail = [], []
    for annual_table, e in mapping.items():
        row = {
            "年报表": annual_table,
            "规则引用": "是" if e["referenced_by_rules"] else "",
            "年报run数": e["annual_runs"],
            "状态": e["status"],
        }
        for tt in ("中报", "季报"):
            tgt = e["targets"][tt]
            row[f"{tt}表"] = tgt["table"] if tgt else "（缺失）"
            row[f"{tt}置信度"] = tgt["confidence"] if tgt else ""
            row[f"{tt}歧义"] = "是" if tgt and tgt["ambiguous_chapter"] else ""
            if tgt:
                tails = tgt["tails"]
                for tail in tails["untranslatable_flow"] + tails["unmatched"]:
                    rows_tail.append({
                        "年报表": annual_table, "目标": tt, "年报尾部": tail,
                        "分类": "流量不可译" if tail in tails["untranslatable_flow"] else "未命中",
                        "目标表": tgt["table"],
                    })
        rows_table.append(row)

    with pd.ExcelWriter(EXCEL_OUT, engine="openpyxl") as writer:
        pd.DataFrame(rows_table).sort_values(
            ["规则引用", "状态", "年报表"], ascending=[False, True, True]
        ).to_excel(writer, sheet_name="表映射", index=False)
        pd.DataFrame(rows_tail).to_excel(writer, sheet_name="尾部差异", index=False)
        pd.DataFrame({"规则引用但年报快照缺失的表": annual_missing}).to_excel(
            writer, sheet_name="覆盖度风险", index=False)
        pd.DataFrame([
            {"报告类型": rt, "run数": canonicals[rt]["run_count"],
             "表数": len(canonicals[rt]["tables"])}
            for rt in REPORT_TYPES
        ]).to_excel(writer, sheet_name="概览", index=False)


if __name__ == "__main__":
    sys.exit(main())
