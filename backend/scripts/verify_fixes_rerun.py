#!/usr/bin/env python3
"""重跑 Channel U 验证三个修复生效（issue c96025c4 + ebf8a36d）。

用法:
    cd backend
    python scripts/verify_fixes_rerun.py

验证目标:
    修复 1（全/半角兜底, store.py）+ 修复 2（双规则覆盖, extraction_rules）:
      report d668a83b（季报 007213 2024Q1）
        - 报告期期初基金份额总额 应被抽出（修复 2）
        - UFA-478 的「减:赎回」字段应能命中（修复 1，不再 field_missing）
    修复 3（3.1 借表头, field_extractor/special_tables）:
      report 6da15f1f（中报 007213 2024）
        - 3.1 本期已实现收益 应以「（份额一）_本期」形式抽出（修复 3）
        - UFA-279 应能命中该字段（不再 field_missing）
"""
from __future__ import annotations

import sys
from pathlib import Path

_BACKEND = Path(__file__).resolve().parents[1]
if str(_BACKEND) not in sys.path:
    sys.path.insert(0, str(_BACKEND))

import logging  # noqa: E402

logging.basicConfig(level=logging.WARNING)
for name in ("sqlalchemy.engine", "app.services.ufa", "fund_extractor"):
    logging.getLogger(name).setLevel(logging.WARNING)

from app.core.config import settings  # noqa: E402
from app.core.database import SessionLocal  # noqa: E402
from app.models.models import Report, UFAExtractionRun, UFAFieldValue, UFAReconciliationResult, UFAReconciliationRun  # noqa: E402
from app.services.channel_u_service import run_channel_u  # noqa: E402

# 修复 1/2 需要的规则加载（与生产 lifespan 一致）
from app.services.ufa.rules_manager import get_ufa_rules_manager  # noqa: E402

TARGETS = [
    {
        "report_id": "d668a83b-4ed5-43d0-80de-d0ce635e1ce3",
        "label": "季报 007213 2024Q1（c96025c4: 修复1+2）",
        "expect_fields": [
            "6 开放式基金份额变动_报告期期初基金份额总额_（份额一）",
            "6 开放式基金份额变动_减：报告期期间基金总赎回份额_（份额一）",
        ],
        "expect_rule": "UFA-478",
    },
    {
        "report_id": "6da15f1f-8592-4687-8b1f-85c97a7538ac",
        "label": "中报 007213 2024（ebf8a36d: 修复3）",
        "expect_fields": [
            # build_ufa_key 顺序: table_share_item_period
            "3.1 主要会计数据和财务指标_（份额一）_本期已实现收益_本期",
        ],
        "expect_rule": "UFA-279",
    },
]


def resolve_file_path(file_url: str) -> Path:
    # file_url 形如 /uploads/xxx.docx → UPLOAD_DIR/xxx.docx
    name = file_url.rsplit("/", 1)[-1]
    return Path(settings.UPLOAD_DIR) / name


def main() -> int:
    # 加载 UFA 规则（DB-only，与 lifespan 一致）
    get_ufa_rules_manager().load_at_startup()

    db = SessionLocal()
    try:
        for tgt in TARGETS:
            print(f"\n=== {tgt['label']} ===")
            report = db.query(Report).filter(Report.id == tgt["report_id"]).first()
            if report is None:
                print(f"  ERROR: report {tgt['report_id']} 不存在")
                continue
            file_path = resolve_file_path(report.file_url)
            if not file_path.exists():
                print(f"  ERROR: 文件不存在 {file_path}")
                continue

            print(f"  report_id={report.id} file={file_path.name}")
            result = run_channel_u(db=db, report=report, file_path=file_path)
            db.commit()
            if result is None:
                print("  ERROR: run_channel_u 返回 None")
                continue

            extract_run = (
                db.query(UFAExtractionRun)
                .filter(UFAExtractionRun.id == result.extract_run_id)
                .one()
            )
            print(f"  新 extraction_run={extract_run.id} status={extract_run.status}")

            # 1) 验证目标字段是否抽出
            print("  --- 字段抽取验证 ---")
            for addr in tgt["expect_fields"]:
                # ufa_address 在 DB 里可能带前缀也可能不带；用 LIKE 末尾匹配
                like = f"%{addr.split('_', 1)[1]}" if "_" in addr else f"%{addr}"
                rows = (
                    db.query(UFAFieldValue)
                    .filter(UFAFieldValue.run_id == extract_run.id)
                    .filter(UFAFieldValue.ufa_address.like(f"%{addr}"))
                    .all()
                )
                if rows:
                    for r in rows:
                        print(f"    [OK] {r.ufa_address} = {r.raw_value} (numeric={r.numeric_value})")
                else:
                    print(f"    [MISS] 未抽到含「{addr}」的字段")

            # 2) 验证目标规则不再 field_missing
            print("  --- 勾稽规则验证 ---")
            recon_runs = (
                db.query(UFAReconciliationRun)
                .filter(UFAReconciliationRun.extract_run_id == extract_run.id)
                .all()
            )
            recon_ids = [r.id for r in recon_runs]
            rule_results = (
                db.query(UFAReconciliationResult)
                .filter(UFAReconciliationResult.run_id.in_(recon_ids))
                .filter(UFAReconciliationResult.rule_code == tgt["expect_rule"])
                .all()
            )
            if not rule_results:
                print(f"    规则 {tgt['expect_rule']}：未执行（可能不在 scope）")
            for rr in rule_results:
                extra = rr.extra or {}
                missing = extra.get("missing_fields") or extra.get("missing")
                print(
                    f"    规则 {tgt['expect_rule']}: status={rr.status} "
                    f"left={rr.left_value} right={rr.right_value} "
                    f"diff={rr.diff_value} missing={missing}"
                )
                print(f"      message={rr.message}")
        return 0
    finally:
        db.close()


if __name__ == "__main__":
    raise SystemExit(main())
