"""LLM 通道：包装 app.services.extraction。"""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path

from .docx_reader import DocxDocumentReader
from .meta import build_meta
from .models import (
    BasicInfo,
    DocumentExtractionResult,
    FinancialRow,
    FundExpenseRow,
    HolderInfoRow,
    NavPerformanceRow,
    PortfolioRow,
    ShareChangeRow,
)
from .normalize import clean_cell

logger = logging.getLogger(__name__)


def _flatten_share_changes(data: dict | list | None, meta: dict) -> list[ShareChangeRow]:
    if not data:
        return []
    base = {
        "fund_code": meta.get("fund_code", ""),
        "fund_name": meta.get("fund_name", ""),
        "report_date": meta.get("report_date", ""),
    }
    rows: list[ShareChangeRow] = []
    if isinstance(data, dict):
        for class_key, block in data.items():
            if not isinstance(block, dict):
                continue
            sc = meta.get("share_class", "总")
            if class_key.startswith("class_"):
                sc = class_key.replace("class_", "").upper()
            rows.append(
                ShareChangeRow(
                    **base,
                    share_class=sc,
                    begin_share=_str(block.get("opening_shares") or block.get("begin_share")),
                    end_share=_str(block.get("closing_shares") or block.get("end_share")),
                    subscription_share=_str(block.get("subscription_shares") or block.get("subscription_share")),
                    redemption_share=_str(block.get("redemption_shares") or block.get("redemption_share")),
                    change_amount=_str(block.get("change_amount", "")),
                )
            )
        return rows
    if isinstance(data, list):
        for item in data:
            if isinstance(item, dict):
                rows.append(
                    ShareChangeRow(
                        **base,
                        share_class=item.get("share_class", meta.get("share_class", "总")),
                        begin_share=_str(item.get("begin_share") or item.get("beginning")),
                        end_share=_str(item.get("end_share") or item.get("ending")),
                        subscription_share=_str(item.get("subscription_share") or item.get("subscription")),
                        redemption_share=_str(item.get("redemption_share") or item.get("redemption")),
                        change_amount=_str(item.get("change_amount", "")),
                    )
                )
    return rows


def _str(v) -> str:
    if v is None:
        return ""
    return str(v)


def _llm_dict_to_document(file_path: str, extracted: dict, meta: dict) -> DocumentExtractionResult:
    info = extracted.get("report_info") or {}
    basic = BasicInfo(
        file_path=file_path,
        file_name=Path(file_path).name,
        fund_code=info.get("fund_code") or meta.get("fund_code", ""),
        fund_name=info.get("fund_name") or info.get("fund_short_name") or meta.get("fund_name", ""),
        report_date=info.get("report_date") or meta.get("report_date", ""),
        fund_type=info.get("fund_type") or meta.get("fund_type", ""),
        share_class=info.get("share_class") or meta.get("share_class", "总"),
        report_type=info.get("report_type") or meta.get("report_type", ""),
    )
    base = basic.to_dict()

    financial: list[FinancialRow] = []
    fin = extracted.get("financial_indicators")
    if isinstance(fin, dict):
        for name, val in fin.items():
            if isinstance(val, dict):
                amounts = " | ".join(_str(v) for v in val.values())
            else:
                amounts = _str(val)
            financial.append(
                FinancialRow(
                    fund_code=base["fund_code"],
                    fund_name=base["fund_name"],
                    report_date=base["report_date"],
                    share_class=base["share_class"],
                    indicator_name=name,
                    amounts=amounts,
                    percentages="",
                )
            )
    elif isinstance(fin, list):
        for row in fin:
            if isinstance(row, dict):
                financial.append(
                    FinancialRow(
                        fund_code=base["fund_code"],
                        fund_name=base["fund_name"],
                        report_date=base["report_date"],
                        share_class=row.get("share_class", base["share_class"]),
                        indicator_name=_str(row.get("indicator_name") or row.get("name")),
                        amounts=_str(row.get("amounts") or row.get("amount")),
                        percentages=_str(row.get("percentages") or row.get("percentage")),
                    )
                )

    nav_rows: list[NavPerformanceRow] = []
    nav = extracted.get("nav_performance")
    if isinstance(nav, list):
        for row in nav:
            if isinstance(row, dict):
                nav_rows.append(
                    NavPerformanceRow(
                        fund_code=base["fund_code"],
                        fund_name=base["fund_name"],
                        report_date=base["report_date"],
                        share_class=row.get("share_class", base["share_class"]),
                        period=_str(row.get("period")),
                        nav_growth_rate=_str(row.get("nav_growth_rate")),
                        nav_growth_rate_std=_str(row.get("nav_growth_rate_std")),
                        benchmark_return=_str(row.get("benchmark_return")),
                        benchmark_return_std=_str(row.get("benchmark_return_std")),
                        difference_1=_str(row.get("difference_1")),
                        difference_2=_str(row.get("difference_2")),
                    )
                )

    portfolio: list[PortfolioRow] = []
    for key in ("top10_stocks", "portfolio"):
        items = extracted.get(key) or []
        if isinstance(items, list):
            for i, row in enumerate(items):
                if isinstance(row, dict):
                    portfolio.append(
                        PortfolioRow(
                            fund_code=base["fund_code"],
                            fund_name=base["fund_name"],
                            report_date=base["report_date"],
                            share_class=row.get("share_class", base["share_class"]),
                            table_index=i,
                            item=_str(row.get("stock_name") or row.get("item") or row.get("name")),
                            amount=_str(row.get("amount") or row.get("holdings")),
                            percentage=_str(row.get("ratio") or row.get("percentage")),
                        )
                    )

    share_rows = _flatten_share_changes(extracted.get("share_changes"), base)

    return DocumentExtractionResult(
        file_path=file_path,
        source="llm",
        basic_info=basic,
        financial_indicators=financial,
        nav_performance=nav_rows,
        portfolio=portfolio,
        share_changes=share_rows,
        fund_expenses=[],
        holder_info=[],
    )


async def extract_via_llm(file_path: str | Path) -> DocumentExtractionResult | None:
    path = Path(file_path)
    try:
        from app.core.config import settings
        if not getattr(settings, "LLM_API_KEY", None) and not getattr(settings, "llm_api_key", None):
            import os
            if not os.environ.get("LLM_API_KEY"):
                logger.warning("LLM_API_KEY 未配置，跳过 LLM 通道")
                return None
    except Exception:
        import os
        if not os.environ.get("LLM_API_KEY"):
            logger.warning("LLM_API_KEY 未配置，跳过 LLM 通道")
            return None

    from app.services.extraction import extract_structured_data

    reader = DocxDocumentReader(path)
    parsed = reader.load()
    meta = build_meta(path, reader.paragraphs, reader.tables)
    report_type = meta.get("report_type") or "季报"

    try:
        full = await extract_structured_data(
            parsed.get("sections") or [],
            raw_text=parsed.get("raw_text") or "",
            report_type=report_type,
        )
        extracted = full.to_parsed_structure_data()
        return _llm_dict_to_document(str(path), extracted, meta)
    except Exception as e:
        logger.exception("LLM 提取失败: %s", path)
        return DocumentExtractionResult(file_path=str(path), source="llm", errors=[str(e)])


def extract_via_llm_sync(file_path: str | Path) -> DocumentExtractionResult | None:
    return asyncio.run(extract_via_llm(file_path))
