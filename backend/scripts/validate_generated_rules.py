"""生成规则的验证闭环（阶段 D）：结构校验 + 历史 run dry-run + 人审报告。

对翻译产物中的「可生成」规则：
1. validate_recon_formula 语法/语义校验；
2. 用报告中心真实历史 run（指定报告类型的全部 run）经 ReconciliationEngine
   dry-run（内存 sink，不落库），统计每规则 pass/failed/field_missing 等状态；
3. 输出人审 Excel 到 output/validation_report_<target>.xlsx。

用法：
    cd backend && PYTHONPATH=. python scripts/validate_generated_rules.py --target 中报
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
from collections import Counter, defaultdict
from pathlib import Path

import pandas as pd

logging.basicConfig(level=logging.INFO, format="%(message)s")
logger = logging.getLogger(__name__)

BACKEND_ROOT = Path(__file__).resolve().parent.parent
REPO_ROOT = BACKEND_ROOT.parent
sys.path.insert(0, str(BACKEND_ROOT / "src"))

from fund_extractor.reconciliation.models import ReconciliationRule  # noqa: E402
from fund_extractor.reconciliation.report_rule_translator import GENERATED  # noqa: E402
from fund_extractor.reconciliation.report_token import QUARTER_PREFIXES  # noqa: E402


class InMemorySink:
    """ReconciliationSink Protocol 的内存实现：dry-run 不落库。"""

    def __init__(self):
        self.results = []
        self.rule_meta = []

    def ensure_schema(self) -> None:
        return

    def begin_reconciliation_run(self, extract_run_id: str, scope: str = "current") -> str:
        return f"mem-{extract_run_id}-{scope}"

    def write_reconciliation_results(self, recon_run_id, results, rule_meta=None):
        self.results.extend(results)
        self.rule_meta.extend(rule_meta or [{} for _ in results])

    def finish_reconciliation_run(self, recon_run_id, status, summary) -> None:
        return

    def close(self) -> None:
        return


def build_rules(items: list[dict]) -> list[ReconciliationRule]:
    rules = []
    for item in items:
        rules.append(ReconciliationRule(
            formula=item["formula"],
            rule_sheet=item["rule_sheet"],
            rule_no=f"G-{item['target']}-{item['source_rule_no']}",
            raw_formula=item["source_formula"],
            applicable_report_types=[item["target"]],
        ))
    return rules


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--target", choices=["中报", "季报"], required=True)
    ap.add_argument("--input", default="")
    args = ap.parse_args()

    input_path = Path(args.input) if args.input else (
        REPO_ROOT / "output" / f"translated_rules_{args.target}.json")
    payload = json.loads(input_path.read_text(encoding="utf-8"))
    items = [i for i in payload["items"] if i["classification"] == GENERATED]
    logger.info("可生成规则 %d 条", len(items))

    from app.core.database import SessionLocal
    from app.models.models import UFAExtractionRun
    from app.services.ufa.rule_change import validate_recon_formula
    from app.services.ufa.pg_data_loader import PostgresDataLoader
    from fund_extractor.reconciliation.engine import ReconciliationEngine

    # 1. 结构校验
    invalid = []
    for item in items:
        r = validate_recon_formula(item["formula"])
        if not r["valid"]:
            invalid.append((item, r["error"]))
    logger.info("语法校验: %d/%d 通过", len(items) - len(invalid), len(items))
    for item, err in invalid[:10]:
        logger.warning("  [语法失败] %s ← %s: %s", item["target"], item["source_rule_no"], err)

    valid_items = [i for i in items if all(i is not x for x, _ in invalid)]
    current_rules = build_rules([i for i in valid_items if i["rule_sheet"] == "当期勾稽"])
    cross_rules = build_rules([i for i in valid_items if i["rule_sheet"] == "跨期勾稽"])

    # 2. 历史 run dry-run
    db = SessionLocal()
    status_by_rule: dict[str, Counter] = defaultdict(Counter)
    runs_info = []
    try:
        runs = db.query(UFAExtractionRun).filter(
            UFAExtractionRun.report_type == args.target).all()
        logger.info("%s 历史 run: %d 个", args.target, len(runs))
        for run in runs:
            runs_info.append({"run_id": str(run.id), "fund": run.fund_code,
                              "period": run.period})
            loader = PostgresDataLoader(db)
            for scope, rules in (("current", current_rules), ("cross", cross_rules)):
                if not rules:
                    continue
                sink = InMemorySink()
                engine = ReconciliationEngine(data_loader=loader, sink=sink)
                try:
                    engine.reconcile_run(str(run.id), rules, scope=scope)
                except Exception as exc:  # 单个 run 失败不阻断整体报告
                    logger.warning("run %s scope=%s dry-run 异常: %s", run.id, scope, exc)
                    db.rollback()
                    continue
                for result, meta in zip(sink.results, sink.rule_meta):
                    rule_no = str(meta.get("rule_no") or "")
                    status_by_rule[rule_no][result.status] += 1
            db.rollback()  # dry-run 不保留任何会话状态
    finally:
        db.close()

    # 3. 人审报告
    rows = []
    for item in valid_items:
        rule_no = f"G-{item['target']}-{item['source_rule_no']}"
        stats = status_by_rule.get(rule_no, Counter())
        rows.append({
            "rule_no": rule_no,
            "sheet": item["rule_sheet"],
            "源年报规则": item["source_rule_no"],
            "pass": stats.get("pass", 0),
            "failed": stats.get("failed", 0),
            "field_missing": stats.get("field_missing", 0),
            "skipped": stats.get("skipped", 0),
            "其他": sum(v for k, v in stats.items() if k not in ("pass", "failed", "field_missing", "skipped")),
            "生成公式": item["formula"],
            "源公式": item["source_formula"],
        })
    summary = Counter()
    for row in rows:
        if row["failed"]:
            summary["有失败"] += 1
        elif row["pass"]:
            summary["全部通过/有通过"] += 1
        elif row["field_missing"]:
            summary["仅缺字段"] += 1
        else:
            summary["未执行"] += 1

    out_path = REPO_ROOT / "output" / f"validation_report_{args.target}.xlsx"
    with pd.ExcelWriter(out_path, engine="openpyxl") as writer:
        pd.DataFrame([{"指标": k, "规则数": v} for k, v in summary.most_common()]
                     ).to_excel(writer, sheet_name="汇总", index=False)
        pd.DataFrame(rows).sort_values(
            ["failed", "pass"], ascending=[False, False]
        ).to_excel(writer, sheet_name="规则明细", index=False)
        pd.DataFrame(runs_info).to_excel(writer, sheet_name="dry-run样本", index=False)
        pd.DataFrame([{
            "target": i["target"], "源规则": i["source_rule_no"],
            "公式": i["formula"], "错误": e,
        } for i, e in invalid]).to_excel(writer, sheet_name="语法失败", index=False)

    logger.info("dry-run 汇总: %s", dict(summary))
    logger.info("写出 %s", out_path)


if __name__ == "__main__":
    sys.exit(main())
