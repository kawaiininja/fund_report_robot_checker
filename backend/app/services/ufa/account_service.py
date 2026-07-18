"""账务数据服务：规则加载、上传文件存储、提取结果持久化（replace 语义）。"""

from __future__ import annotations

import logging
import uuid
from pathlib import Path
from typing import Any

from sqlalchemy.orm import Session

from app.core.file_safety import ensure_upload_root
from app.models.models import (
    ExtAccountRule, Report, UFAExtractionRun, UFAFieldValue,
)
from app.services.ufa.fund_extractor_bridge import ensure_fund_extractor_path

ensure_fund_extractor_path()

from fund_extractor.account import AccountRule, extract_account_data  # noqa: E402

logger = logging.getLogger(__name__)

ACCOUNT_CATEGORY = "账务数据"


def load_account_rules_from_db(db: Session) -> list[AccountRule]:
    rows = db.query(ExtAccountRule).all()
    return [
        AccountRule(
            file_keyword=r.file_keyword,
            sheet_keyword=r.sheet_keyword or "",
            table_name=r.table_name or "",
            header_rows=r.header_rows or 1,
            project_col=(r.project_col or "A").upper(),
            data_start_col=(r.data_start_col or "B").upper(),
            col_count=r.col_count or "X",
            col_names=list(r.col_names or []),
            share_handling=r.share_handling or "无",
            fund_code_source=r.fund_code_source or "文件名",
            fund_code_regex=r.fund_code_regex or r"(\d{6})",
            annual_table=r.annual_table or "",
            mid_table=r.mid_table or "",
            quarter_table=r.quarter_table or "",
            extract_mode=r.extract_mode or "逐行",
        )
        for r in rows
    ]


def store_account_upload(filename: str, content: bytes) -> str:
    """存到 uploads/account/{uuid}_{原名}，返回路径。uuid 带连字符以配合 strip_uuid_prefix。"""
    account_dir = ensure_upload_root() / "account"
    account_dir.mkdir(parents=True, exist_ok=True)
    dest = account_dir / f"{uuid.uuid4()}_{Path(filename).name}"
    dest.write_bytes(content)
    return str(dest)


def latest_extract_run(db: Session, report_id) -> UFAExtractionRun | None:
    return (
        db.query(UFAExtractionRun)
        .filter(UFAExtractionRun.report_id == report_id)
        .order_by(UFAExtractionRun.created_at.desc())
        .first()
    )


def persist_account_fields(
    db: Session,
    report: Report,
    extract_run: UFAExtractionRun,
    fund_data: dict[str, Any],
) -> int:
    """把单基金的账务 key→value 持久化为 UFAFieldValue（replace 语义）。

    先删除该 report 所有 run 下的旧账务字段，再插入新值到指定 run。
    """
    run_ids = [
        r.id for r in db.query(UFAExtractionRun.id).filter(
            UFAExtractionRun.report_id == report.id
        ).all()
    ]
    if run_ids:
        db.query(UFAFieldValue).filter(
            UFAFieldValue.run_id.in_(run_ids),
            UFAFieldValue.category == ACCOUNT_CATEGORY,
        ).delete(synchronize_session=False)
        db.flush()

    count = 0
    for key, value in fund_data.items():
        numeric = value if isinstance(value, (int, float)) and not isinstance(value, bool) else None
        db.add(UFAFieldValue(
            run_id=extract_run.id,
            report_id=report.id,
            category=ACCOUNT_CATEGORY,
            ufa_address=key,
            label=key,
            raw_value=str(value),
            numeric_value=numeric,
        ))
        count += 1
    db.commit()
    return count


def clear_account_fields(db: Session, report: Report) -> int:
    run_ids = [
        r.id for r in db.query(UFAExtractionRun.id).filter(
            UFAExtractionRun.report_id == report.id
        ).all()
    ]
    if not run_ids:
        return 0
    deleted = db.query(UFAFieldValue).filter(
        UFAFieldValue.run_id.in_(run_ids),
        UFAFieldValue.category == ACCOUNT_CATEGORY,
    ).delete(synchronize_session=False)
    db.commit()
    return deleted


def extract_and_persist(
    db: Session,
    report: Report,
    stored_paths: list[str],
) -> dict:
    """提取 → 过滤本基金 → 持久化 → 触发账务勾稽。返回上传响应 dict。"""
    from app.services.ufa.accounting_recon import run_accounting_reconciliation

    rules = load_account_rules_from_db(db)
    if not rules:
        return {"success": False, "message": "未配置账务数据提取规则", "errors": ["未配置账务数据提取规则"]}

    extract_run = latest_extract_run(db, report.id)
    if extract_run is None:
        return {"success": False, "message": "该报告尚未完成年报提取，请先执行提取", "errors": ["no_extract_run"]}

    result = extract_account_data(stored_paths, rules)

    fund_code = (report.fund.code if report.fund else "") or extract_run.fund_code or ""
    fund_data = result.data.get(fund_code, {})
    skipped = sorted(fc for fc in result.data if fc != fund_code)

    persisted = persist_account_fields(db, report, extract_run, fund_data)

    try:
        recon = run_accounting_reconciliation(db, report, extract_run)
        recon_error = None
    except Exception as exc:
        logger.exception("账务勾稽执行失败: report_id=%s", report.id)
        recon = None
        recon_error = str(exc)

    return {
        "success": True,
        "funds_matched": [fund_code] if fund_data else [],
        "fields_persisted": persisted,
        "imported_tables": sorted(result.imported_tables),
        "skipped_fund_codes": skipped,
        "errors": result.errors,
        "accounting_recon": recon,
        "accounting_recon_error": recon_error,
    }
