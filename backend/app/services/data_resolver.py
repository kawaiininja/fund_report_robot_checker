"""从 SQL 提取表 + JSON + sections 构建 StandardizedReportData。"""

from __future__ import annotations

import json
import logging
import uuid
from typing import Any

from sqlalchemy.orm import Session

from app.models.models import (
    ExtractedBasicInfo,
    ExtractedFinancialIndicator,
    ExtractedNavPerformance,
    ExtractedPortfolio,
    ExtractedShareChange,
    Report,
)
from app.services.rule_models import (
    BalanceSheetData,
    EquityChangeData,
    FinancialIndicatorClass,
    HolderStructure,
    IncomeStatementData,
    NavPerformancePeriod,
    PortfolioSummary,
    ShareChangeClass,
    StandardizedReportData,
    Top10Stock,
)

logger = logging.getLogger(__name__)

_INDICATOR_MAP = {
    "期末基金份额净值": "nav_per_share_end",
    "期末基金资产净值": "nav_end",
    "本期利润": "profit",
    "本期已实现收益": "realized_income",
    "期末可供分配利润": "distributable_profit",
    "期末可供分配基金份额利润": "distributable_profit_per_share",
    "未分配利润": "retained_earnings",
    "加权平均基金份额本期利润": "weighted_profit_per_share",
}


def _parse_amount(text: str) -> float | None:
    if not text:
        return None
    s = str(text).strip().replace(",", "").replace("，", "")
    try:
        return float(s)
    except ValueError:
        return None


def _class_key(share_class: str) -> str:
    sc = (share_class or "总").strip().upper()
    mapping = {
        "A": "class_a",
        "A类": "class_a",
        "C": "class_c",
        "C类": "class_c",
        "B": "class_b",
        "B类": "class_b",
        "E": "class_e",
        "E类": "class_e",
        "总": "total",
    }
    return mapping.get(sc, f"class_{sc.lower()}")


def load_standardized_data(
    db: Session,
    report_id: str | uuid.UUID,
    *,
    extracted_data: dict | None = None,
    sections: list[dict] | None = None,
) -> StandardizedReportData:
    """合并多数据源为标准报告数据对象。"""
    rid = uuid.UUID(str(report_id))
    report = db.query(Report).filter(Report.id == rid).first()

    if extracted_data is None and report and report.parsed_structure:
        extracted_data = report.parsed_structure.get("extracted_data") or {}

    extracted_data = extracted_data or {}
    data = StandardizedReportData()

    # report_info
    info = dict(extracted_data.get("report_info") or {})
    basic = db.query(ExtractedBasicInfo).filter(ExtractedBasicInfo.report_id == rid).first()
    if basic:
        info.setdefault("fund_code", basic.fund_code)
        info.setdefault("fund_name", basic.fund_name)
        info.setdefault("report_date", basic.report_date)
        info.setdefault("fund_type", basic.fund_type)
        info.setdefault("report_type", basic.report_type)
        info.setdefault("share_class", basic.share_class)
    if report:
        info.setdefault("report_type", report.report_type)
    data.report_info = info

    # financial indicators from SQL rows
    fi_rows = db.query(ExtractedFinancialIndicator).filter(
        ExtractedFinancialIndicator.report_id == rid
    ).all()
    for row in fi_rows:
        ck = _class_key(row.share_class)
        if ck not in data.financial_indicators:
            data.financial_indicators[ck] = FinancialIndicatorClass()
        fi = data.financial_indicators[ck]
        attr = _INDICATOR_MAP.get(row.indicator_name.strip())
        if attr:
            val = _parse_amount(row.amounts)
            if val is not None:
                setattr(fi, attr, val)

    # merge JSON financial_indicators
    json_fi = extracted_data.get("financial_indicators") or {}
    if isinstance(json_fi, dict):
        for ck, row in json_fi.items():
            if isinstance(row, dict):
                try:
                    data.financial_indicators[ck] = FinancialIndicatorClass(**row)
                except Exception:
                    pass

    # share changes
    sc_rows = db.query(ExtractedShareChange).filter(ExtractedShareChange.report_id == rid).all()
    for row in sc_rows:
        ck = _class_key(row.share_class)
        data.share_changes[ck] = ShareChangeClass(
            opening_shares=_parse_amount(row.begin_share),
            subscription_shares=_parse_amount(row.subscription),
            redemption_shares=_parse_amount(row.redemption),
            closing_shares=_parse_amount(row.end_share),
        )
    json_sc = extracted_data.get("share_changes") or {}
    if isinstance(json_sc, dict):
        for ck, row in json_sc.items():
            if isinstance(row, dict) and ck not in data.share_changes:
                try:
                    data.share_changes[ck] = ShareChangeClass(**row)
                except Exception:
                    pass

    # nav performance
    nav_rows = db.query(ExtractedNavPerformance).filter(
        ExtractedNavPerformance.report_id == rid
    ).all()
    for row in nav_rows:
        ck = _class_key(row.share_class)
        data.nav_performance.setdefault(ck, []).append(
            NavPerformancePeriod(
                period=row.period,
                nav_growth_rate=_parse_amount(row.nav_growth_rate),
                benchmark_return=_parse_amount(row.benchmark_return),
                diff_1_3=_parse_amount(row.difference_1),
                nav_growth_std=_parse_amount(row.nav_growth_rate_std),
                benchmark_std=_parse_amount(row.benchmark_return_std),
                diff_2_4=_parse_amount(row.difference_2),
            )
        )
    json_np = extracted_data.get("nav_performance") or {}
    if isinstance(json_np, dict):
        for ck, periods in json_np.items():
            if ck not in data.nav_performance and isinstance(periods, list):
                data.nav_performance[ck] = [
                    NavPerformancePeriod(**p) if isinstance(p, dict) else NavPerformancePeriod()
                    for p in periods
                ]

    # portfolio
    port_rows = db.query(ExtractedPortfolio).filter(ExtractedPortfolio.report_id == rid).all()
    total_portfolio = sum(_parse_amount(r.amount) or 0 for r in port_rows)
    stock_total = sum(
        _parse_amount(r.amount) or 0
        for r in port_rows
        if "股票" in r.item and "基金" not in r.item
    )
    bond_total = sum(
        _parse_amount(r.amount) or 0
        for r in port_rows
        if "债券" in r.item
    )
    data.portfolio = PortfolioSummary(
        total_fair_value=total_portfolio or None,
        stock_investment=stock_total or None,
        bond_investment=bond_total or None,
        items={r.item: _parse_amount(r.amount) for r in port_rows},
    )

    # top10 from JSON
    for row in extracted_data.get("top10_stocks") or []:
        if isinstance(row, dict):
            try:
                data.top10_stocks.append(Top10Stock(**row))
            except Exception:
                pass

    # balance sheet / income / equity from JSON extension
    bs = extracted_data.get("balance_sheet") or {}
    if isinstance(bs, dict):
        data.balance_sheet = BalanceSheetData(**{k: _parse_amount(v) if not isinstance(v, (int, float)) else v for k, v in bs.items()})

    inc = extracted_data.get("income_statement") or {}
    if isinstance(inc, dict):
        data.income_statement = IncomeStatementData(**{k: _parse_amount(v) if not isinstance(v, (int, float)) else v for k, v in inc.items()})

    eq = extracted_data.get("equity_changes") or {}
    if isinstance(eq, dict):
        data.equity_changes = EquityChangeData(**{k: _parse_amount(v) if not isinstance(v, (int, float)) else v for k, v in eq.items()})

    # fallback: parse sections text for balance sheet
    if sections and data.balance_sheet.total_equity is None:
        _fill_from_sections(data, sections)

    return data


def _fill_from_sections(data: StandardizedReportData, sections: list[dict]) -> None:
    from app.services.rule_utils import extract_balance_sheet_totals

    for sec in sections:
        title = sec.get("title", "")
        if "资产负债表" not in title:
            continue
        totals = extract_balance_sheet_totals(sec.get("full_text", ""))
        if totals["total_assets"] is not None:
            data.balance_sheet.total_assets = totals["total_assets"]
        if totals["total_liabilities"] is not None:
            data.balance_sheet.total_liabilities = totals["total_liabilities"]
        if totals["total_equity"] is not None:
            data.balance_sheet.total_equity = totals["total_equity"]
        break

    for sec in sections:
        title = sec.get("title", "")
        if "净资产变动" not in title and "所有者权益变动" not in title:
            continue
        text = sec.get("full_text", "")
        for line in text.split("\n"):
            # 仅匹配"本期期末"行（本期表）。sections full_text 顺序：本期表在前、
            # 上年度可比期间表在后。取第一个匹配即跳出，避免被后者覆盖导致时点错位。
            if "本期期末" in line and ("净资产" in line or "所有者权益" in line):
                from app.services.rule_utils import parse_line_value
                v = parse_line_value(line)
                if v is not None:
                    data.equity_changes.closing_net_assets = v
                    break
        break
