from __future__ import annotations

from ..meta import build_meta
from ..models import BasicInfo


def extract_basic_info(reader, meta: dict | None = None) -> BasicInfo:
    m = meta or build_meta(reader.file_path, reader.paragraphs, reader.tables)
    return BasicInfo(
        file_path=m.get("file_path", ""),
        file_name=m.get("file_name", ""),
        fund_code=m.get("fund_code", ""),
        fund_name=m.get("fund_name", ""),
        report_date=m.get("report_date", ""),
        fund_type=m.get("fund_type", ""),
        share_class=m.get("share_class", ""),
        report_type=m.get("report_type", ""),
    )
