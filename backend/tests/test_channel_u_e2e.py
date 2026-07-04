"""Channel U E2E tests using real DOCX samples from 报告中心."""

from __future__ import annotations

import pytest

from app.models.models import UFAExtractionRun, UFAFieldValue, UFAReconciliationRun
from app.services.channel_u_service import run_channel_u
from tests.ufa_e2e_helpers import (
    discover_sample_report,
    load_ufa_rules_for_e2e,
    report_center_available,
    rules_dir_available,
    seed_report_for_sample,
)

pytestmark = pytest.mark.skipif(
    not report_center_available() or not rules_dir_available(),
    reason="报告中心或 UFA 规则目录不可用",
)


@pytest.fixture(autouse=True)
def _load_rules():
    load_ufa_rules_for_e2e()


@pytest.mark.parametrize(
    ("report_type", "period"),
    [
        ("年报", "2025"),
        ("中报", "2025"),
        ("季报", "2025Q2"),
    ],
)
def test_channel_u_e2e_real_report(db, report_type: str, period: str):
    sample = discover_sample_report(report_type=report_type, period=period)
    assert sample is not None, f"未找到 {report_type}/{period} 样例报告"

    _, report = seed_report_for_sample(db, sample)
    result = run_channel_u(db=db, report=report, file_path=sample["path"])
    db.commit()

    assert result is not None
    assert db.query(UFAExtractionRun).count() == 1
    assert db.query(UFAReconciliationRun).count() >= 1

    field_count = db.query(UFAFieldValue).count()
    min_fields = {"年报": 100, "中报": 80, "季报": 50}.get(report_type, 50)
    assert field_count >= min_fields, f"字段数过少: {field_count} < {min_fields} ({report_type})"

    extract_run = db.query(UFAExtractionRun).one()
    assert extract_run.summary.get("engine") == "extract_pipeline"
    assert extract_run.summary.get("fields_extracted", field_count) >= min_fields

    assert result.summary["fields_persisted"] == field_count
    assert result.summary["status"] in {"success", "partial", "failed"}
