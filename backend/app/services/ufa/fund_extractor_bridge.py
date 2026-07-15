"""Bootstrap import path for the fund-extractor ExtractPipeline package."""

from __future__ import annotations

import sys
from functools import lru_cache
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from fund_extractor.pipeline.orchestrator import ExtractPipeline as ExtractPipelineType


def _backend_root() -> Path:
    # backend/app/services/ufa/fund_extractor_bridge.py -> backend/
    return Path(__file__).resolve().parents[3]


def _repo_root() -> Path:
    return _backend_root().parent


def default_fund_extractor_src() -> Path | None:
    """Resolve fund_extractor import root (directory containing the package).

    Priority:
    1. Vendored copy: ``backend/fund_extractor`` (sys.path entry = ``backend/``)
    2. Refactored copy: ``backend/src/fund_extractor`` (sys.path entry = ``backend/src``)
    3. Legacy sibling: ``<repo-parent>/数据提取/fund-extractor/src``
    """
    backend = _backend_root()
    vendored_pkg = backend / "fund_extractor" / "pipeline" / "orchestrator.py"
    if vendored_pkg.is_file():
        return backend

    src_pkg = backend / "src" / "fund_extractor" / "pipeline" / "orchestrator.py"
    if src_pkg.is_file():
        return backend / "src"

    legacy = _repo_root().parent / "数据提取" / "fund-extractor" / "src"
    if legacy.is_dir():
        return legacy

    return None


def ensure_fund_extractor_path(src: Path | None = None) -> Path:
    root = Path(src) if src is not None else default_fund_extractor_src()
    if root is None or not root.is_dir():
        raise ImportError(
            "fund-extractor package not found; expected backend/fund_extractor "
            "or sibling 数据提取/fund-extractor/src"
        )
    path_str = str(root.resolve())
    if path_str not in sys.path:
        sys.path.insert(0, path_str)
    return root


@lru_cache(maxsize=1)
def get_extract_pipeline_class() -> type[ExtractPipelineType]:
    ensure_fund_extractor_path()
    from fund_extractor.pipeline.orchestrator import ExtractPipeline

    return ExtractPipeline


def fund_extractor_status() -> dict[str, str | bool]:
    """Expose which ExtractPipeline source is active (for startup/health checks)."""
    root = default_fund_extractor_src()
    if root is None:
        return {"available": False, "source": "none", "path": ""}
    backend = _backend_root()
    if root.resolve() == backend.resolve():
        source = "vendored"
    elif root.resolve() == (backend / "src").resolve():
        source = "refactored"
    else:
        source = "legacy"
    return {"available": True, "source": source, "path": str(root.resolve())}
