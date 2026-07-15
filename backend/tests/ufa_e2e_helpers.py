"""Shared helpers for Channel U E2E tests against 报告中心 samples."""

from __future__ import annotations

import re
from datetime import date
from pathlib import Path

from app.services.ufa.fund_extractor_bridge import ensure_fund_extractor_path
from app.services.ufa.rules_manager import get_ufa_rules_manager
from tests.conftest import seed_fund, seed_report

REPORT_CENTER_ENV = "UFA_REPORT_CENTER"
RULES_DIR_ENV = "UFA_RULES_DIR"


def workspace_data_root() -> Path:
    # backend/tests -> 数字员工 -> docs (UFA Excel 规则)
    repo_docs = Path(__file__).resolve().parents[2].parent / "docs"
    if (repo_docs / "基金信息表.xlsx").exists():
        return repo_docs
    return Path(__file__).resolve().parents[2].parent.parent / "数据提取"


def _env_path(name: str) -> Path | None:
    raw = __import__("os").environ.get(name, "").strip()
    if not raw:
        return None
    path = Path(raw).expanduser()
    return path if path.exists() else None


def report_center_dir() -> Path:
    override = _env_path(REPORT_CENTER_ENV)
    if override is not None:
        return override
    # 本地开发：Desktop/报告中心/target 或 repo 同级 数据提取/报告中心
    desktop_target = Path.home() / "Desktop" / "报告中心" / "target"
    if desktop_target.is_dir() and any(desktop_target.rglob("*.docx")):
        return desktop_target
    legacy = workspace_data_root() / "报告中心"
    if legacy.is_dir() and any(legacy.rglob("*.docx")):
        return legacy
    return desktop_target if desktop_target.is_dir() else legacy


def rules_dir() -> Path:
    override = _env_path(RULES_DIR_ENV)
    if override is not None:
        return override
    from app.core.config import settings

    resolved = settings.resolved_ufa_rules_dir()
    if resolved is not None:
        return resolved
    return workspace_data_root()


def report_center_available() -> bool:
    center = report_center_dir()
    return center.is_dir() and any(center.rglob("*.docx"))


def rules_dir_available() -> bool:
    root = rules_dir()
    return (root / "基金信息表.xlsx").exists() and (root / "表格提取规则表.xlsx").exists()


def load_ufa_rules_for_e2e() -> None:
    get_ufa_rules_manager().load_at_startup(rules_dir())


def discover_sample_report(*, report_type: str, period: str | None = None) -> dict | None:
    ensure_fund_extractor_path()
    from fund_extractor.config.loader import ConfigLoader
    from fund_extractor.utils.report_discovery import discover_reports

    center = report_center_dir()
    loader = ConfigLoader(rules_dir())
    loader.load_all()
    registry = loader.get_fund_registry()
    matches = [
        item
        for item in discover_reports(center, registry).reports
        if item["report_type"] == report_type
        and (period is None or item["period"] == period)
        and registry.has_fund(item["fund_code"])
    ]
    if not matches:
        return None
    matches.sort(key=lambda item: ("《" in item["path"].name, item["fund_code"]), reverse=True)
    return matches[0]


def seed_report_for_sample(db, sample: dict):
    fund = seed_fund(db, code=sample["fund_code"], name=f"基金_{sample['fund_code']}")
    report = seed_report(db, fund=fund, report_type=sample["report_type"])
    report.period_end = _period_end(sample["period"], sample["report_type"])
    db.commit()
    db.refresh(report)
    return fund, report


def _period_end(period: str, report_type: str) -> date:
    if re.fullmatch(r"\d{4}Q[1-4]", period or ""):
        year = int(period[:4])
        quarter = int(period[-1])
        month = quarter * 3
        day = 30 if month in {6, 9} else 31
        return date(year, month, day)
    year = int((period or "2025")[:4])
    if report_type == "中报":
        return date(year, 6, 30)
    return date(year, 12, 31)
