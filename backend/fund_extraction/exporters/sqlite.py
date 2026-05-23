"""SQLite 导出 — docs §6.2"""

from __future__ import annotations

import sqlite3
from pathlib import Path

from ..models import DocumentExtractionResult

DDL = """
CREATE TABLE IF NOT EXISTS basic_info (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    file_path TEXT,
    file_name TEXT,
    fund_code TEXT,
    fund_name TEXT,
    report_date TEXT,
    fund_type TEXT,
    share_class TEXT,
    report_type TEXT
);
CREATE TABLE IF NOT EXISTS financial_indicators (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    fund_code TEXT,
    fund_name TEXT,
    report_date TEXT,
    share_class TEXT,
    indicator_name TEXT,
    amounts TEXT,
    percentages TEXT
);
CREATE TABLE IF NOT EXISTS nav_performance (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    fund_code TEXT,
    fund_name TEXT,
    report_date TEXT,
    share_class TEXT,
    period TEXT,
    nav_growth_rate TEXT,
    nav_growth_rate_std TEXT,
    benchmark_return TEXT,
    benchmark_return_std TEXT,
    difference_1 TEXT,
    difference_2 TEXT
);
CREATE TABLE IF NOT EXISTS portfolio (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    fund_code TEXT,
    fund_name TEXT,
    report_date TEXT,
    share_class TEXT,
    table_index INTEGER,
    item TEXT,
    amount TEXT,
    percentage TEXT
);
CREATE TABLE IF NOT EXISTS share_changes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    fund_code TEXT,
    fund_name TEXT,
    report_date TEXT,
    share_class TEXT,
    begin_share TEXT,
    end_share TEXT,
    subscription_share TEXT,
    redemption_share TEXT,
    change_amount TEXT
);
CREATE TABLE IF NOT EXISTS fund_expenses (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    fund_code TEXT,
    fund_name TEXT,
    report_date TEXT,
    share_class TEXT,
    report_type TEXT,
    expense_type TEXT,
    amount TEXT,
    amount_prev TEXT,
    period TEXT
);
CREATE TABLE IF NOT EXISTS holder_info (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    fund_code TEXT,
    fund_name TEXT,
    report_date TEXT,
    share_class TEXT,
    holder_count TEXT,
    avg_share_per_holder TEXT,
    institution_share TEXT,
    institution_ratio TEXT,
    individual_share TEXT,
    individual_ratio TEXT
);
"""


def save_to_sqlite(documents: list[DocumentExtractionResult], db_path: str | Path) -> Path:
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        path.unlink()

    conn = sqlite3.connect(str(path))
    try:
        conn.executescript(DDL)
        for doc in documents:
            if doc.basic_info:
                b = doc.basic_info.to_dict()
                conn.execute(
                    """INSERT INTO basic_info (file_path,file_name,fund_code,fund_name,report_date,fund_type,share_class,report_type)
                       VALUES (?,?,?,?,?,?,?,?)""",
                    (
                        b["file_path"],
                        b["file_name"],
                        b["fund_code"],
                        b["fund_name"],
                        b["report_date"],
                        b["fund_type"],
                        b["share_class"],
                        b["report_type"],
                    ),
                )
            for row in doc.financial_indicators:
                d = row.to_dict()
                conn.execute(
                    """INSERT INTO financial_indicators (fund_code,fund_name,report_date,share_class,indicator_name,amounts,percentages)
                       VALUES (?,?,?,?,?,?,?)""",
                    (
                        d["fund_code"],
                        d["fund_name"],
                        d["report_date"],
                        d["share_class"],
                        d["indicator_name"],
                        d["amounts"],
                        d["percentages"],
                    ),
                )
            for row in doc.nav_performance:
                d = row.to_dict()
                conn.execute(
                    """INSERT INTO nav_performance (fund_code,fund_name,report_date,share_class,period,
                       nav_growth_rate,nav_growth_rate_std,benchmark_return,benchmark_return_std,difference_1,difference_2)
                       VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
                    (
                        d["fund_code"],
                        d["fund_name"],
                        d["report_date"],
                        d["share_class"],
                        d["period"],
                        d["nav_growth_rate"],
                        d["nav_growth_rate_std"],
                        d["benchmark_return"],
                        d["benchmark_return_std"],
                        d["difference_1"],
                        d["difference_2"],
                    ),
                )
            for row in doc.portfolio:
                d = row.to_dict()
                conn.execute(
                    """INSERT INTO portfolio (fund_code,fund_name,report_date,share_class,table_index,item,amount,percentage)
                       VALUES (?,?,?,?,?,?,?,?)""",
                    (
                        d["fund_code"],
                        d["fund_name"],
                        d["report_date"],
                        d["share_class"],
                        d["table_index"],
                        d["item"],
                        d["amount"],
                        d["percentage"],
                    ),
                )
            for row in doc.share_changes:
                d = row.to_dict()
                conn.execute(
                    """INSERT INTO share_changes (fund_code,fund_name,report_date,share_class,begin_share,end_share,
                       subscription_share,redemption_share,change_amount) VALUES (?,?,?,?,?,?,?,?,?)""",
                    (
                        d["fund_code"],
                        d["fund_name"],
                        d["report_date"],
                        d["share_class"],
                        d["begin_share"],
                        d["end_share"],
                        d["subscription_share"],
                        d["redemption_share"],
                        d["change_amount"],
                    ),
                )
            for row in doc.fund_expenses:
                d = row.to_dict()
                conn.execute(
                    """INSERT INTO fund_expenses (fund_code,fund_name,report_date,share_class,report_type,expense_type,amount,amount_prev,period)
                       VALUES (?,?,?,?,?,?,?,?,?)""",
                    (
                        d["fund_code"],
                        d["fund_name"],
                        d["report_date"],
                        d["share_class"],
                        d["report_type"],
                        d["expense_type"],
                        d["amount"],
                        d["amount_prev"],
                        d["period"],
                    ),
                )
            for row in doc.holder_info:
                d = row.to_dict()
                conn.execute(
                    """INSERT INTO holder_info (fund_code,fund_name,report_date,share_class,holder_count,avg_share_per_holder,
                       institution_share,institution_ratio,individual_share,individual_ratio) VALUES (?,?,?,?,?,?,?,?,?,?)""",
                    (
                        d["fund_code"],
                        d["fund_name"],
                        d["report_date"],
                        d["share_class"],
                        d["holder_count"],
                        d["avg_share_per_holder"],
                        d["institution_share"],
                        d["institution_ratio"],
                        d["individual_share"],
                        d["individual_ratio"],
                    ),
                )
        conn.commit()
    finally:
        conn.close()
    return path
