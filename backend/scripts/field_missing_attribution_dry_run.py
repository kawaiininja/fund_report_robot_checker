"""field_missing 归因干跑验证（只读，不写库）。

对本地库现存全部 field_missing 勾稽行，用真实 raw_text 重放归因算法，
预测重跑后每行的新状态，打印明细与汇总。用于实施后的实证闭环。

用法（必须从 backend/ 目录运行，否则触发配置加载的生产校验）：
    cd backend && python scripts/field_missing_attribution_dry_run.py
"""

from __future__ import annotations

import uuid

from app.core.database import SessionLocal  # 与 recon_diagnostic.py 保持一致
from app.models.models import (
    UFAExtractionRun,
    UFAReconciliationResult,
    UFAReconciliationRun,
)
from app.services.ufa.pg_data_loader import PostgresDataLoader
from app.services.ufa.pg_sink import PostgresReconciliationSink
from fund_extractor.reconciliation.engine import ReconciliationEngine
from fund_extractor.reconciliation.missing_field_attribution import (
    attribute_field_missing_results,
)
from fund_extractor.reconciliation.models import ReconciliationResult


def main() -> None:
    db = SessionLocal()
    try:
        loader = PostgresDataLoader(db)
        # sink 仅用于满足 engine 构造签名（reconcile_run 不被调用，不会写盘）
        engine = ReconciliationEngine(
            data_loader=loader,
            sink=PostgresReconciliationSink(db, uuid.uuid4()),
            raw_text_resolver=loader.load_search_corpus,
        )
        rows = (
            db.query(UFAReconciliationResult, UFAExtractionRun)
            .join(
                UFAReconciliationRun,
                UFAReconciliationResult.run_id == UFAReconciliationRun.id,
            )
            .join(
                UFAExtractionRun,
                UFAReconciliationRun.extract_run_id == UFAExtractionRun.id,
            )
            .filter(UFAReconciliationResult.status == "field_missing")
            .all()
        )
        stats = {"total": 0, "flip": 0, "keep": 0, "keep_reasons": {}}
        for row, extract_run in rows:
            stats["total"] += 1
            missing = (row.extra or {}).get("missing_fields") or [
                part.strip()
                for part in (row.message or "").replace("缺失字段:", "").split(",")
                if part.strip()
            ]
            meta = loader.load_run_meta(str(extract_run.id))
            self_canonical = engine._self_period_canonical_prefixes(meta)
            prefixes = engine._extract_cross_period_prefixes([row.formula]) - self_canonical
            history = loader.resolve_cross_period_runs(meta, prefixes)
            sim = ReconciliationResult(
                formula=row.formula, status="field_missing", missing_fields=missing,
            )
            attribute_field_missing_results(
                [sim],
                self_prefix_tokens=engine._self_period_prefix_tokens(meta),
                history_run_ids={p: m.run_id for p, m in history.items()},
                current_run_id=str(extract_run.id),
                corpus_resolver=loader.load_search_corpus,
            )
            tag = f"{extract_run.fund_code}/{extract_run.period}"
            if sim.status == "skipped":
                stats["flip"] += 1
                print(f"[FLIP] {tag} {row.rule_code} -> {sim.attribution_reason} ({sim.message})")
            else:
                stats["keep"] += 1
                reason = sim.attribution_reason or "disclosed"
                stats["keep_reasons"][reason] = stats["keep_reasons"].get(reason, 0) + 1
                print(f"[KEEP] {tag} {row.rule_code} ({reason})")
        print(
            f"\n汇总: 共 {stats['total']} 条 field_missing, "
            f"预测改写 skipped {stats['flip']} 条, 保留 {stats['keep']} 条 "
            f"{stats['keep_reasons']}"
        )
    finally:
        db.close()


if __name__ == "__main__":
    main()
