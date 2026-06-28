"""规则通道：FundDataExtractorV2。"""

from __future__ import annotations

import logging
from pathlib import Path

from .docx_reader import DocxDocumentReader
from .extractors import (
    extract_basic_info,
    extract_financial_indicators,
    extract_fund_expenses,
    extract_holder_info,
    extract_nav_performance,
    extract_portfolio,
    extract_share_changes,
)
from .meta import build_meta
from .models import DocumentExtractionResult

logger = logging.getLogger(__name__)

HUAAN_FILTER = "华安基金"


class FundDataRuleExtractor:
    def extract_file(self, file_path: str | Path) -> DocumentExtractionResult:
        path = Path(file_path)
        result = DocumentExtractionResult(file_path=str(path), source="rule")
        try:
            reader = DocxDocumentReader(path)
            reader.load()
            meta = build_meta(path, reader.paragraphs, reader.tables)
            result.basic_info = extract_basic_info(reader, meta)
            meta_dict = result.basic_info.to_dict() if result.basic_info else meta

            result.financial_indicators = extract_financial_indicators(reader, meta_dict)
            result.nav_performance = extract_nav_performance(reader, meta_dict)
            result.portfolio = extract_portfolio(reader, meta_dict)
            result.share_changes = extract_share_changes(reader, meta_dict)
            result.fund_expenses = extract_fund_expenses(reader, meta_dict)
            result.holder_info = extract_holder_info(reader, meta_dict)
        except Exception as e:
            logger.exception("规则提取失败: %s", path)
            result.errors.append(str(e))
        return result

    def extract_batch(
        self,
        input_dir: str | Path,
        *,
        fund_types: list[str] | None = None,
        limit: int | None = None,
        huaan_only: bool = True,
    ) -> list[DocumentExtractionResult]:
        root = Path(input_dir)
        if not root.exists():
            raise FileNotFoundError(f"输入目录不存在: {root}")

        files: list[Path] = []
        for docx in sorted(root.rglob("*.docx")):
            if docx.name.startswith("~$"):
                continue
            if huaan_only and HUAAN_FILTER not in str(docx):
                continue
            if fund_types:
                if not any(ft in str(docx) for ft in fund_types):
                    continue
            files.append(docx)
            if limit and len(files) >= limit:
                break

        results = []
        for fp in files:
            results.append(self.extract_file(fp))
        return results
