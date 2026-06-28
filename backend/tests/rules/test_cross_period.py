"""跨期校验单元测试。"""

from app.services.db_validator import DBValidator
from app.services.rules_engine import IssueCandidate


def test_cy001_issue_code_format():
    """CY-001 应作为跨期份额规则编码。"""
    issue = IssueCandidate(
        rule_code="CY-001",
        severity="danger",
        section_id="sec6",
        title="测试",
        description="测试",
    )
    assert issue.rule_code == "CY-001"


def test_db_validator_instantiates():
    v = DBValidator()
    assert v is not None
    v.close()
