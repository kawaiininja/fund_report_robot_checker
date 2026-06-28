"""将 LLM 提取结果持久化到专用 SQL 表"""

from __future__ import annotations

import logging
import uuid
from typing import Any

from sqlalchemy.orm import Session

from ..models.models import (
    ExtractedBasicInfo,
    ExtractedFinancialIndicator,
    ExtractedNavPerformance,
    ExtractedPortfolio,
    ExtractedShareChange,
    Report,
)

logger = logging.getLogger(__name__)


def _as_text(value: Any) -> str:
    if value is None:
        return ""
    return str(value)


def persist_extracted_data(
    db: Session,
    report_id: str | uuid.UUID,
    extracted_data: dict,
    *,
    file_path: str = "",
    file_name: str = "",
    fund_type: str = "",
) -> None:
    """写入提取表；同一 report 重复提取时先清除旧记录。"""
    rid = uuid.UUID(str(report_id))

    db.query(ExtractedBasicInfo).filter(ExtractedBasicInfo.report_id == rid).delete()
    db.query(ExtractedFinancialIndicator).filter(ExtractedFinancialIndicator.report_id == rid).delete()
    db.query(ExtractedNavPerformance).filter(ExtractedNavPerformance.report_id == rid).delete()
    db.query(ExtractedPortfolio).filter(ExtractedPortfolio.report_id == rid).delete()
    db.query(ExtractedShareChange).filter(ExtractedShareChange.report_id == rid).delete()

    report = db.query(Report).filter(Report.id == rid).first()
    report_info = extracted_data.get("report_info") or {}
    fund_code = report_info.get("fund_code") or (report.fund.code if report and report.fund else "")
    fund_name = report_info.get("fund_name") or report_info.get("fund_short_name") or (
        report.fund.name if report and report.fund else ""
    )
    report_date = report_info.get("report_date") or (
        str(report.period_end) if report and report.period_end else ""
    )
    resolved_fund_type = report_info.get("fund_type") or fund_type or (
        report.fund.type if report and report.fund else ""
    )
    share_class = report_info.get("share_class") or "总"
    report_type = report_info.get("report_type") or (report.report_type if report else "")

    db.add(
        ExtractedBasicInfo(
            report_id=rid,
            file_path=file_path,
            file_name=file_name,
            fund_code=_as_text(fund_code),
            fund_name=_as_text(fund_name),
            report_date=_as_text(report_date),
            fund_type=_as_text(resolved_fund_type),
            share_class=_as_text(share_class),
            report_type=_as_text(report_type),
        )
    )

    financial_rows = extracted_data.get("financial_indicators") or []
    if isinstance(financial_rows, dict):
        financial_rows = [financial_rows]
    for row in financial_rows:
        if not isinstance(row, dict):
            continue
        db.add(
            ExtractedFinancialIndicator(
                report_id=rid,
                fund_code=_as_text(fund_code),
                fund_name=_as_text(fund_name),
                report_date=_as_text(report_date),
                share_class=_as_text(row.get("share_class") or share_class),
                indicator_name=_as_text(row.get("indicator_name") or row.get("name")),
                amounts=_as_text(row.get("amounts") or row.get("amount")),
                percentages=_as_text(row.get("percentages") or row.get("percentage")),
            )
        )

    nav_rows = extracted_data.get("nav_performance") or []
    if isinstance(nav_rows, dict):
        nav_rows = [nav_rows]
    for row in nav_rows:
        if not isinstance(row, dict):
            continue
        db.add(
            ExtractedNavPerformance(
                report_id=rid,
                fund_code=_as_text(fund_code),
                fund_name=_as_text(fund_name),
                report_date=_as_text(report_date),
                share_class=_as_text(row.get("share_class") or share_class),
                period=_as_text(row.get("period")),
                nav_growth_rate=_as_text(row.get("nav_growth_rate")),
                nav_growth_rate_std=_as_text(row.get("nav_growth_rate_std")),
                benchmark_return=_as_text(row.get("benchmark_return")),
                benchmark_return_std=_as_text(row.get("benchmark_return_std")),
                difference_1=_as_text(row.get("difference_1")),
                difference_2=_as_text(row.get("difference_2")),
            )
        )

    top10_rows = extracted_data.get("top10_stocks") or []
    for row in top10_rows:
        if not isinstance(row, dict):
            continue
        db.add(
            ExtractedPortfolio(
                report_id=rid,
                fund_code=_as_text(fund_code),
                fund_name=_as_text(fund_name),
                report_date=_as_text(report_date),
                share_class=_as_text(row.get("share_class") or share_class),
                item=_as_text(row.get("stock_name") or row.get("item") or row.get("name")),
                amount=_as_text(row.get("amount") or row.get("holdings")),
                percentage=_as_text(row.get("ratio") or row.get("percentage")),
            )
        )

    share_rows = extracted_data.get("share_changes") or []
    if isinstance(share_rows, dict):
        share_rows = [share_rows]
    for row in share_rows:
        if not isinstance(row, dict):
            continue
        db.add(
            ExtractedShareChange(
                report_id=rid,
                fund_code=_as_text(fund_code),
                fund_name=_as_text(fund_name),
                report_date=_as_text(report_date),
                share_class=_as_text(row.get("share_class") or share_class),
                begin_share=_as_text(row.get("begin_share") or row.get("beginning")),
                end_share=_as_text(row.get("end_share") or row.get("ending")),
                subscription_share=_as_text(row.get("subscription_share") or row.get("subscription")),
                redemption_share=_as_text(row.get("redemption_share") or row.get("redemption")),
                change_amount=_as_text(row.get("change_amount") or row.get("change")),
            )
        )

    db.flush()
    logger.info("[ExtractionPersist] report_id=%s 已写入提取表", report_id)
