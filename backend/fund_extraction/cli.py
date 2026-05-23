"""CLI: python -m fund_extraction.cli"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import sys
from pathlib import Path

# 确保 backend 在 path 上以便 import app.*
_BACKEND = Path(__file__).resolve().parent.parent
if str(_BACKEND) not in sys.path:
    sys.path.insert(0, str(_BACKEND))

from fund_extraction.exporters import save_to_excel, save_to_sqlite
from fund_extraction.llm_channel import extract_via_llm
from fund_extraction.merger import merge_documents, write_conflicts
from fund_extraction.models import DocumentExtractionResult, ExtractionBatchResult
from fund_extraction.rule_extractor import FundDataRuleExtractor
from fund_extraction.stats import compute_stats, write_stats_report

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
logger = logging.getLogger(__name__)


async def _process_file(
    file_path: Path,
    *,
    skip_llm: bool,
    llm_only: bool,
) -> tuple[DocumentExtractionResult, list[dict]]:
    rule_doc = None
    llm_doc = None
    conflicts: list[dict] = []

    if not llm_only:
        rule_doc = FundDataRuleExtractor().extract_file(file_path)

    if not skip_llm:
        llm_doc = await extract_via_llm(file_path)

    if llm_only and llm_doc:
        return llm_doc, conflicts
    if skip_llm and rule_doc:
        return rule_doc, conflicts

    merged, conflicts = merge_documents(rule_doc, llm_doc)
    return merged, conflicts


async def run_batch(args: argparse.Namespace) -> int:
    input_dir = Path(args.input_dir)
    output_dir = Path(args.output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    fund_types = None
    if args.fund_types:
        fund_types = [x.strip() for x in args.fund_types.split(",") if x.strip()]

    extractor = FundDataRuleExtractor()
    if args.llm_only:
        files = []
        for docx in sorted(input_dir.rglob("*.docx")):
            if docx.name.startswith("~$"):
                continue
            if args.huaan_only and "华安基金" not in str(docx):
                continue
            if fund_types and not any(ft in str(docx) for ft in fund_types):
                continue
            files.append(docx)
            if args.limit and len(files) >= args.limit:
                break
    else:
        files = []
        for docx in sorted(input_dir.rglob("*.docx")):
            if docx.name.startswith("~$"):
                continue
            if args.huaan_only and "华安基金" not in str(docx):
                continue
            if fund_types and not any(ft in str(docx) for ft in fund_types):
                continue
            files.append(docx)
            if args.limit and len(files) >= args.limit:
                break

    all_docs: list[DocumentExtractionResult] = []
    all_conflicts: list[dict] = []

    for fp in files:
        logger.info("处理: %s", fp.name)
        doc, conflicts = await _process_file(fp, skip_llm=args.skip_llm, llm_only=args.llm_only)
        all_docs.append(doc)
        all_conflicts.extend(conflicts)

    if args.debug_dir:
        debug = Path(args.debug_dir)
        debug.mkdir(parents=True, exist_ok=True)
        for doc in all_docs:
            out = debug / (Path(doc.file_path).stem + ".json")
            out.write_text(json.dumps(doc.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")

    excel_path = save_to_excel(all_docs, output_dir / "fund_data_v2.xlsx")
    sqlite_path = save_to_sqlite(all_docs, output_dir / "fund_data_v2.db")
    write_conflicts(output_dir / "conflicts.jsonl", all_conflicts)

    stats = compute_stats(all_docs, all_conflicts)
    write_stats_report(stats, output_dir)

    batch = ExtractionBatchResult(documents=all_docs, conflicts=all_conflicts, stats=stats)
    (output_dir / "batch_summary.json").write_text(
        json.dumps({"stats": stats, "document_count": len(all_docs)}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    logger.info("完成: %d 份文档", len(all_docs))
    logger.info("Excel: %s", excel_path)
    logger.info("SQLite: %s", sqlite_path)
    logger.info("冲突: %d", len(all_conflicts))
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="基金定期报告数据批量提取")
    parser.add_argument("--input-dir", required=True, help="docx 根目录")
    parser.add_argument("--output-dir", default="./output", help="输出目录")
    parser.add_argument(
        "--fund-types",
        default="",
        help="逗号分隔基金类型目录名，如 QDII,主动权益类",
    )
    parser.add_argument("--limit", type=int, default=0, help="最多处理文件数，0=不限")
    parser.add_argument("--skip-llm", action="store_true", help="仅规则通道")
    parser.add_argument("--llm-only", action="store_true", help="仅 LLM 通道")
    parser.add_argument("--no-huaan-filter", action="store_true", help="不过滤华安基金路径")
    parser.add_argument("--debug-dir", default="", help="每文件 JSON debug 目录")
    args = parser.parse_args()
    args.huaan_only = not args.no_huaan_filter
    if args.skip_llm and args.llm_only:
        logger.error("不能同时指定 --skip-llm 与 --llm-only")
        return 1
    return asyncio.run(run_batch(args))


if __name__ == "__main__":
    raise SystemExit(main())
