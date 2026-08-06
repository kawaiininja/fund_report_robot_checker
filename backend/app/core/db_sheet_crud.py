"""DB-backed sheet CRUD utility — shared by fund_info / extraction_rules / reconciliation_rules_excel routers.

Replaces the Excel-based excel_crud.py for runtime CRUD operations.
Import/export still uses openpyxl for parsing/generating xlsx files,
but all data flows through DB tables.
"""

from __future__ import annotations

import io
import logging
from dataclasses import dataclass, field
from typing import Any

import openpyxl
from sqlalchemy import or_
from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)


@dataclass
class SheetConfig:
    """Configuration for a single sheet/table mapping."""
    model: type
    # DB column name → display header (Chinese)
    column_map: dict[str, str]
    # JSONB fields to expand: {db_field: header_prefix}
    # e.g. {"column_names": "列名"} → expands to 列名1, 列名2, ...
    expand_fields: dict[str, str] = field(default_factory=dict)
    expand_max: int = 0
    # JSONB array fields to join with separator: {db_field: header}
    # e.g. {"applicable_fund_types": "适用基金类型"} → joins ["股票型","债券型"] → "股票型, 债券型"
    join_fields: dict[str, str] = field(default_factory=dict)
    join_separator: str = ", "
    # Columns to search in (DB column names)
    search_columns: list[str] = field(default_factory=list)
    # Column name for report_type filtering (if applicable)
    report_type_column: str | None = None


def _row_to_dict(record, config: SheetConfig) -> dict[str, str]:
    """Convert an ORM record to a display-header-keyed dict (matching Excel format)."""
    row_data: dict[str, str] = {"id": str(record.id)}

    for db_col, header in config.column_map.items():
        val = getattr(record, db_col, None)
        if val is None:
            row_data[header] = ""
        elif isinstance(val, bool):
            row_data[header] = "是" if val else "否"
        elif isinstance(val, (list, dict)):
            # JSONB field — skip if handled by expand/join
            if db_col in config.expand_fields or db_col in config.join_fields:
                continue
            import json
            row_data[header] = json.dumps(val, ensure_ascii=False) if val else ""
        else:
            row_data[header] = str(val)

    # Expand JSONB arrays to 列名1, 列名2, ...
    for db_field, prefix in config.expand_fields.items():
        val = getattr(record, db_field, None)
        items = val if isinstance(val, list) else []
        for i in range(config.expand_max):
            col_name = f"{prefix}{i + 1}"
            row_data[col_name] = str(items[i]) if i < len(items) else ""

    # Join JSONB arrays with separator
    for db_field, header in config.join_fields.items():
        val = getattr(record, db_field, None)
        items = val if isinstance(val, list) else []
        row_data[header] = config.join_separator.join(items) if items else ""

    return row_data


def _dict_to_model_data(data: dict[str, str], config: SheetConfig) -> dict[str, Any]:
    """Convert a display-header-keyed dict to DB column name → value mapping."""
    # Build reverse map: header → db column
    header_to_col = {v: k for k, v in config.column_map.items()}

    model_data: dict[str, Any] = {}

    for db_col, header in config.column_map.items():
        if header in data:
            raw = data[header]
            # Handle JSONB fields that are NOT expanded or joined
            if db_col not in config.expand_fields and db_col not in config.join_fields:
                model_data[db_col] = _parse_value(raw, db_col, config)

    # Fold expanded columns back into JSONB arrays
    for db_field, prefix in config.expand_fields.items():
        items = []
        for i in range(config.expand_max):
            col_name = f"{prefix}{i + 1}"
            val = data.get(col_name, "")
            if val and val.strip():
                items.append(val.strip())
        model_data[db_field] = items if items else None

    # Split joined fields back into JSONB arrays.
    # 主分隔符取自 SheetConfig.join_separator（正向 join 时使用的同一分隔符），
    # 保证双向对称：例如 ext_naming_rule 的 keywords 用 "&" 连接，反向也按 "&" 拆分。
    # 同时兼容中文标点（，、；）与英文逗号，统一归一到英文逗号后 split。
    for db_field, header in config.join_fields.items():
        raw = data.get(header, "")
        if raw and raw.strip():
            sep = config.join_separator
            normalized = raw.replace("，", ",").replace("、", ",").replace(";", ",").replace("；", ",")
            if sep != ",":
                normalized = normalized.replace(sep, ",")
            items = [part.strip() for part in normalized.split(",") if part.strip()]
            model_data[db_field] = items if items else None
        else:
            model_data[db_field] = None

    return model_data


def _parse_value(raw: str, db_col: str, config: SheetConfig) -> Any:
    """Parse a string value into the appropriate Python type for the DB column."""
    if not raw or not raw.strip():
        return None

    # Check if the model column is an integer type
    model = config.model
    col = getattr(model, db_col, None)
    if col is not None:
        col_type = col.property.columns[0].type
        type_name = type(col_type).__name__
        if "Integer" in type_name:
            try:
                return int(raw.strip())
            except ValueError:
                return None
        if "Boolean" in type_name:
            return raw.strip() in ("是", "true", "True", "1", "yes")

    return raw.strip()


def get_headers(config: SheetConfig) -> list[str]:
    """Return display headers in DB column order, including expanded and joined columns.

    遍历 column_map 生成列头；对 expand_fields/join_fields 中未在 column_map 声明的
    JSONB 数组字段，补充生成对应列头，确保与 _row_to_dict 输出的 key 完全对齐。
    """
    headers: list[str] = []
    seen: set[str] = set()
    for db_col, header in config.column_map.items():
        seen.add(db_col)
        if db_col in config.expand_fields:
            prefix = config.expand_fields[db_col]
            for i in range(config.expand_max):
                headers.append(f"{prefix}{i + 1}")
        elif db_col in config.join_fields:
            headers.append(config.join_fields[db_col])
        else:
            headers.append(header)
    # 补充：未在 column_map 中声明的 expand_fields（如 table_names / column_names）
    for db_field, prefix in config.expand_fields.items():
        if db_field not in seen:
            for i in range(config.expand_max):
                headers.append(f"{prefix}{i + 1}")
            seen.add(db_field)
    # 补充：未在 column_map 中声明的 join_fields（如 keywords / 适用基金类型）
    for db_field, header in config.join_fields.items():
        if db_field not in seen:
            headers.append(header)
            seen.add(db_field)
    return headers


def list_sheet_data(
    db: Session,
    config: SheetConfig,
    page: int = 1,
    page_size: int = 20,
    search: str = "",
    report_type: str = "",
) -> dict[str, Any]:
    """Query DB table with pagination, search, and optional report_type filter."""
    query = db.query(config.model)

    # Report type filter
    if report_type.strip() and config.report_type_column:
        query = query.filter(getattr(config.model, config.report_type_column) == report_type.strip())

    # Search
    if search.strip() and config.search_columns:
        kw = search.strip().lower()
        conditions = []
        for col in config.search_columns:
            conditions.append(getattr(config.model, col).ilike(f"%{kw}%"))
        query = query.filter(or_(*conditions))

    total = query.count()
    start = (page - 1) * page_size
    records = query.offset(start).limit(page_size).all()

    headers = get_headers(config)
    rows = [_row_to_dict(r, config) for r in records]

    return {
        "headers": headers,
        "items": rows,
        "total": total,
        "page": page,
        "page_size": page_size,
        "total_pages": (total + page_size - 1) // page_size if total > 0 else 0,
    }


def add_row(
    db: Session,
    config: SheetConfig,
    data: dict[str, str],
    *,
    commit: bool = True,
) -> dict[str, Any]:
    """Insert a new row into the DB table. commit=False 时只 flush，事务由调用方控制。"""
    model_data = _dict_to_model_data(data, config)
    record = config.model(**model_data)
    db.add(record)
    if commit:
        db.commit()
    else:
        db.flush()
    db.refresh(record)
    return {"success": True, "id": str(record.id)}


def update_row(
    db: Session,
    config: SheetConfig,
    record_id: str,
    data: dict[str, str],
    *,
    commit: bool = True,
) -> dict[str, Any]:
    """Update a row in the DB table by UUID. commit=False 时只 flush，事务由调用方控制。"""
    import uuid

    try:
        uid = uuid.UUID(record_id)
    except (ValueError, AttributeError):
        return {"success": False, "error": f"Invalid record_id: {record_id}"}

    record = db.query(config.model).filter(config.model.id == uid).first()
    if record is None:
        return {"success": False, "error": f"Record not found: {record_id}"}

    model_data = _dict_to_model_data(data, config)
    for key, val in model_data.items():
        setattr(record, key, val)

    if commit:
        db.commit()
    else:
        db.flush()
    return {"success": True, "id": str(record.id)}


def delete_row(
    db: Session,
    config: SheetConfig,
    record_id: str,
    *,
    commit: bool = True,
) -> dict[str, Any]:
    """Delete a row from the DB table by UUID. commit=False 时只 flush，事务由调用方控制。"""
    import uuid

    try:
        uid = uuid.UUID(record_id)
    except (ValueError, AttributeError):
        return {"success": False, "error": f"Invalid record_id: {record_id}"}

    record = db.query(config.model).filter(config.model.id == uid).first()
    if record is None:
        return {"success": False, "error": f"Record not found: {record_id}"}

    db.delete(record)
    if commit:
        db.commit()
    else:
        db.flush()
    return {"success": True, "id": str(record.id)}


def export_sheet_to_bytes(db: Session, config: SheetConfig) -> bytes:
    """Export all rows from DB table to an Excel file (xlsx bytes)."""
    records = db.query(config.model).all()
    headers = get_headers(config)

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Sheet1"

    # Write headers
    for col_idx, header in enumerate(headers, 1):
        ws.cell(row=1, column=col_idx, value=header)

    # Write data rows
    for row_idx, record in enumerate(records, 2):
        row_data = _row_to_dict(record, config)
        for col_idx, header in enumerate(headers, 1):
            ws.cell(row=row_idx, column=col_idx, value=row_data.get(header, ""))

    buf = io.BytesIO()
    wb.save(buf)
    wb.close()
    return buf.getvalue()


def import_rows_from_upload(
    db: Session,
    config: SheetConfig,
    file_content: bytes,
    filename: str = "",
    *,
    commit: bool = True,
) -> dict[str, Any]:
    """Parse uploaded Excel file and insert rows into DB table (append mode).

    commit=False 时只 flush，事务由调用方控制。返回 record_ids 供双写镜像使用。
    """
    wb = openpyxl.load_workbook(io.BytesIO(file_content), data_only=True)
    ws = wb.active
    wb.close()

    # Read headers from row 1
    header_row = [str(cell.value or "").strip() for cell in ws[1]]
    headers = get_headers(config)

    # Map Excel column positions to our expected headers
    col_map = {}
    for idx, excel_header in enumerate(header_row):
        if excel_header in headers:
            col_map[idx] = excel_header

    imported = 0
    skipped = 0
    created: list[Any] = []

    for row in ws.iter_rows(min_row=2, values_only=True):
        row_data = {}
        has_data = False
        for idx, val in enumerate(row):
            if idx in col_map:
                header = col_map[idx]
                row_data[header] = str(val).strip() if val is not None else ""
                if row_data[header]:
                    has_data = True

        if not has_data:
            skipped += 1
            continue

        # Check for duplicate (simple: skip if all required fields are empty)
        model_data = _dict_to_model_data(row_data, config)
        if not any(v for v in model_data.values()):
            skipped += 1
            continue

        record = config.model(**model_data)
        db.add(record)
        created.append(record)
        imported += 1

    if commit:
        db.commit()
    else:
        db.flush()
    # Column default=uuid.uuid4 是 flush 时 CallableColumnDefault；须在 commit/flush 后取 id
    return {
        "imported": imported,
        "skipped": skipped,
        "record_ids": [str(r.id) for r in created],
        "message": f"导入 {imported} 条" + (f"，跳过 {skipped} 条" if skipped else ""),
    }


def list_sheet_names(db: Session, configs: dict[str, SheetConfig]) -> list[dict]:
    """Return sheet names with row counts for the /sheets endpoint."""
    sheets = []
    for name, config in configs.items():
        count = db.query(config.model).count()
        sheets.append({"name": name, "rows": count})
    return sheets
