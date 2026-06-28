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
    rules_dir: Path,
) -> PipelineExtractionResult:
    """Extract UFA fields from a DOCX report using the full Excel-driven pipeline."""
    ExtractPipeline = get_extract_pipeline_class()
    pipeline = ExtractPipeline(rules_dir)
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
        errors.append(f"duplicate UFA values ignored: {duplicate_count}")

    return PipelineExtractionResult(
        fields=fields,
        summary=dict(result.summary),
        errors=errors,
    )


def _convert_field(field) -> ExtractedField:
    return ExtractedField(
        table_name=field.table_name,
        share=field.share,
        sub_table=field.sub_table,
        item=field.item,
        period=field.period,
        column_name=field.column_name,
        raw_value=field.raw_value,
        numeric_value=field.numeric_value,
        ufa=field.ufa,
        source_table_index=field.source_table_index,
        source_row=field.source_row,
        source_col=field.source_col,
    )
