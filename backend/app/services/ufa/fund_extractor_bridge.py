"""Bootstrap import path for the sibling fund-extractor package."""

from __future__ import annotations

import sys
from functools import lru_cache
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from fund_extractor.pipeline.orchestrator import ExtractPipeline as ExtractPipelineType


def default_fund_extractor_src() -> Path | None:
    """Resolve fund-extractor/src relative to the monorepo layout."""
    here = Path(__file__).resolve()
    monorepo_root = here.parents[5]
    candidate = monorepo_root / "数据提取" / "fund-extractor" / "src"
    if candidate.is_dir():
        return candidate
    return None


def ensure_fund_extractor_path(src: Path | None = None) -> Path:
    root = src or default_fund_extractor_src()
    if root is None or not root.is_dir():
        raise ImportError(
            "fund-extractor source not found; expected 数据提取/fund-extractor/src "
            "next to the 数字员工 project"
        )
    path_str = str(root)
    if path_str not in sys.path:
        sys.path.insert(0, path_str)
    return root


@lru_cache(maxsize=1)
def get_extract_pipeline_class() -> type[ExtractPipelineType]:
    ensure_fund_extractor_path()
    from fund_extractor.pipeline.orchestrator import ExtractPipeline

    return ExtractPipeline
