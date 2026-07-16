"""Run fund-extractor ExtractPipeline inside Channel U."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path

from app.services.ufa.address import ExtractedField
from app.services.ufa.fund_extractor_bridge import get_extract_pipeline_class

logger = logging.getLogger(__name__)


@dataclass
class PipelineExtractionResult:
    fields: list[ExtractedField]
    summary: dict
    errors: list[str]


def run_extract_pipeline(
    *,
    file_path: Path,
    fund_code: str,
    report_type: str,
    period: str,
    config_loader,
) -> PipelineExtractionResult:
    """Extract UFA fields from a DOCX report using a DB-backed config loader."""
    ExtractPipeline = get_extract_pipeline_class()
    pipeline = ExtractPipeline(config_loader=config_loader)
    pipeline.initialize()

    try:
        result = pipeline.extract_only(
            report_path=file_path,
            fund_code=fund_code,
            report_type=report_type,
            period=period,
            db_path=None,
        )
    except ValueError as exc:
        logger.warning("[Channel U] ExtractPipeline rejected report: %s", exc)
        return PipelineExtractionResult(fields=[], summary={}, errors=[str(exc)])

    fields = [_convert_field(field) for field in result.store.fields]
    errors: list[str] = []
    duplicate_count = int(result.summary.get("duplicate_ufa_count") or 0)
    if duplicate_count:
        details = result.summary.get("duplicate_ufa_keys") or []
        if not details and hasattr(result.store, "duplicate_details"):
            details = result.store.duplicate_details(limit=20)
        key_bits = [
            f"{d.get('ufa')} ({d.get('kept')}≠{d.get('ignored')})"
            for d in details
            if isinstance(d, dict) and d.get('ufa')
        ]
        suffix = ""
        if key_bits:
            shown = ", ".join(key_bits[:10])
            more = duplicate_count - min(len(key_bits), 10)
            suffix = f"；keys: {shown}"
            if more > 0:
                suffix += f" (+{more} more)"
        errors.append(f"duplicate UFA values ignored: {duplicate_count}{suffix}")

    return PipelineExtractionResult(
        fields=fields,
        summary=dict(result.summary),
        errors=errors,
    )


def _convert_field(field) -> ExtractedField:
    # ExtractedField is now unified (app re-exports from fund_extractor),
    # so field is already the correct type — return directly.
    return field
