"""审计报告数据服务：规则加载、上传文件存储、提取结果持久化（replace 语义）与三阶段编排。"""

from __future__ import annotations

import logging
import uuid
from pathlib import Path
from typing import Any

from sqlalchemy.orm import Session

from app.core.file_safety import ensure_upload_root
from app.models.models import (
    ExtElementRule, ExtNamingRule, Report, UFAExtractionRun, UFAFieldValue,
)
from app.services.ufa.fund_extractor_bridge import ensure_fund_extractor_path

ensure_fund_extractor_path()

from fund_extractor.audit import compress_audit_one, extract_audit_one, selective_audit_one  # noqa: E402

logger = logging.getLogger(__name__)

AUDIT_CATEGORY = "审计报告"


def load_audit_naming_rules_from_db(db: Session) -> list[dict]:
    rows = (
        db.query(ExtNamingRule)
        .filter(ExtNamingRule.report_type == AUDIT_CATEGORY)
        .all()
    )
    return [
        {
            "keyword": "&".join(row.keywords or []),
            "names": list(row.table_names or []),
        }
        for row in rows
    ]


def load_audit_element_rules_from_db(db: Session) -> list[dict]:
    rows = (
        db.query(ExtElementRule)
        .filter(ExtElementRule.report_type == AUDIT_CATEGORY)
        .all()
    )
    rules = []
    for row in rows:
        ds_idx = ord((row.data_start_col or "B").strip().upper()) - ord("A") + 1
        total_cols_raw = (row.total_cols or "").strip()
        col_count = int(total_cols_raw) if total_cols_raw.isdigit() else "X"
        col_name_map = {
            ds_idx + i: str(name).strip()
            for i, name in enumerate(row.column_names or [])
        }
        rules.append({
            "keyword": row.table_name or "",
            "col_count": col_count,
            "project_col": (row.item_col or "A").strip().upper(),
            "data_start_col_idx": ds_idx,
            "data_start_row": row.item_start_row or 1,
            "col_name_map": col_name_map,
            "split_col": row.split_col,
            "split_keyword": row.split_keyword,
        })
    return rules


def store_audit_upload(filename: str, content: bytes) -> str:
    """存到 uploads/audit/{uuid}_{原名}，返回路径。"""
    audit_dir = ensure_upload_root() / "audit"
    audit_dir.mkdir(parents=True, exist_ok=True)
    dest = audit_dir / f"{uuid.uuid4()}_{Path(filename).name}"
    dest.write_bytes(content)
    return str(dest)


def latest_extract_run(db: Session, report_id) -> UFAExtractionRun | None:
    return (
        db.query(UFAExtractionRun)
        .filter(UFAExtractionRun.report_id == report_id)
        .order_by(UFAExtractionRun.created_at.desc())
        .first()
    )


def persist_audit_fields(
    db: Session,
    report: Report,
    extract_run: UFAExtractionRun,
    fund_data: dict[str, Any],
) -> int:
    """把单基金的审计 key→value 持久化为 UFAFieldValue（replace 语义）。

    先删除该 report 所有 run 下的旧审计字段，再插入新值到指定 run。
    """
    run_ids = [
        r.id for r in db.query(UFAExtractionRun.id).filter(
            UFAExtractionRun.report_id == report.id
        ).all()
    ]
    if run_ids:
        db.query(UFAFieldValue).filter(
            UFAFieldValue.run_id.in_(run_ids),
            UFAFieldValue.category == AUDIT_CATEGORY,
        ).delete(synchronize_session=False)
        db.flush()

    count = 0
    for key, value in fund_data.items():
        numeric = value if isinstance(value, (int, float)) and not isinstance(value, bool) else None
        db.add(UFAFieldValue(
            run_id=extract_run.id,
            report_id=report.id,
            category=AUDIT_CATEGORY,
            ufa_address=key,
            label=key,
            raw_value=str(value),
            numeric_value=numeric,
        ))
        count += 1
    db.commit()
    return count


def clear_audit_fields(db: Session, report: Report) -> int:
    run_ids = [
        r.id for r in db.query(UFAExtractionRun.id).filter(
            UFAExtractionRun.report_id == report.id
        ).all()
    ]
    if not run_ids:
        return 0
    deleted = db.query(UFAFieldValue).filter(
        UFAFieldValue.run_id.in_(run_ids),
        UFAFieldValue.category == AUDIT_CATEGORY,
    ).delete(synchronize_session=False)
    db.commit()
    return deleted


def stage_workbook_path(report_id, stage: str) -> Path:
    return ensure_upload_root() / "audit" / "workbooks" / str(report_id) / f"{stage}.xlsx"


def _save_stage_workbooks(report_id, per_file: list[dict]) -> None:
    """把三阶段工作簿各合并为一个 xlsx 落盘，供导出端点直接读取。"""
    from openpyxl import Workbook

    stage_dir = ensure_upload_root() / "audit" / "workbooks" / str(report_id)
    stage_dir.mkdir(parents=True, exist_ok=True)
    multi = len(per_file) > 1
    for stage in ("raw", "selective", "compress"):
        out = Workbook()
        out.remove(out.active)
        for i, item in enumerate(per_file, 1):
            wb = item.get(stage)
            if wb is None:
                continue
            for sn in wb.sheetnames:
                title = f"{i}_{sn}" if multi else sn
                new_sheet = out.create_sheet(title=title[:31])
                for row in wb[sn].iter_rows(values_only=True):
                    new_sheet.append(list(row))
        if out.sheetnames:
            out.save(stage_dir / f"{stage}.xlsx")


def extract_and_persist(
    db: Session,
    report: Report,
    stored_paths: list[str],
) -> dict:
    """三阶段提取 → 合并 data → 持久化 → 审计勾稽。返回上传响应 dict。"""
    from app.services.ufa.audit_recon import run_audit_reconciliation

    naming_rules = load_audit_naming_rules_from_db(db)
    element_rules = load_audit_element_rules_from_db(db)
    if not naming_rules or not element_rules:
        return {"success": False, "message": "未配置审计报告提取规则", "errors": ["未配置审计报告提取规则"]}

    extract_run = latest_extract_run(db, report.id)
    if extract_run is None:
        return {"success": False, "message": "该报告尚未完成年报提取，请先执行提取", "errors": ["no_extract_run"]}

    report_year = str(report.period_end.year) if report.period_end else ""
    fund_code_expected = (report.fund.code if report.fund else "") or ""

    files_out = []
    per_file_wbs = []
    merged_data: dict = {}
    for path in stored_paths:
        raw_wb, fund_full_name = extract_audit_one(path)
        if raw_wb is None:
            files_out.append({
                "filename": Path(path).name, "fund_full_name": "", "fund_code": "",
                "fund_matched": None, "cells": 0,
                "ambiguous_alerts": [], "unmatched_sheets": ["未能从文件中提取到表格"],
            })
            continue
        selective_wb, alerts = selective_audit_one(raw_wb, naming_rules)
        compressed = compress_audit_one(selective_wb, element_rules, report_year=report_year)
        merged_data.update(compressed["data"])
        per_file_wbs.append({"raw": raw_wb, "selective": selective_wb, "compress": compressed["wb"]})
        fund_code = compressed["fund_code"]
        files_out.append({
            "filename": Path(path).name,
            "fund_full_name": fund_full_name,
            "fund_code": fund_code,
            "fund_matched": (fund_code == fund_code_expected) if fund_code else None,
            "cells": len(compressed["data"]),
            "ambiguous_alerts": alerts,
            "unmatched_sheets": compressed["unmatched"],
        })

    if not merged_data:
        return {"success": False, "message": "未能从审计报告中提取到表格", "errors": ["no_tables"], "files": files_out}

    persisted = persist_audit_fields(db, report, extract_run, merged_data)
    _save_stage_workbooks(report.id, per_file_wbs)

    try:
        recon = run_audit_reconciliation(db, report, extract_run)
        recon_error = None
    except Exception as exc:
        logger.exception("审计勾稽执行失败: report_id=%s", report.id)
        recon = None
        recon_error = str(exc)

    return {
        "success": True,
        "files": files_out,
        "fields_persisted": persisted,
        "audit_recon": recon,
        "audit_recon_error": recon_error,
    }
