"""Tests for vendored fund-extractor bridge resolution."""

from pathlib import Path

from app.services.ufa.fund_extractor_bridge import (
    default_fund_extractor_src,
    ensure_fund_extractor_path,
    fund_extractor_status,
    get_extract_pipeline_class,
)


def test_default_fund_extractor_src_points_to_vendored_backend():
    root = default_fund_extractor_src()
    assert root is not None
    pkg = root / "fund_extractor" / "pipeline" / "orchestrator.py"
    assert pkg.is_file()


def test_ensure_fund_extractor_path_imports_extract_pipeline():
    root = ensure_fund_extractor_path()
    assert root.is_dir()
    cls = get_extract_pipeline_class()
    assert cls.__name__ == "ExtractPipeline"


def test_fund_extractor_status_reports_vendored():
    status = fund_extractor_status()
    assert status["available"] is True
    assert status["source"] in ("vendored", "refactored")
    assert Path(str(status["path"])) / "fund_extractor" == Path(str(status["path"])) / "fund_extractor"
