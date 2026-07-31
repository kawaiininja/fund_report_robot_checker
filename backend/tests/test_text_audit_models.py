from app.models.models import TextAuditRule, TextAuditPromptSegment, TextAuditConfig, ConfigChangeLog

def test_text_audit_tables_exist(db):
    row = TextAuditRule(
        rule_type="dimension",
        code="disclosure_completeness",
        name="法定披露完整性",
        content="检查是否遗漏法律法规要求的必须披露事项",
        default_severity="danger",
        report_type="",
        enabled=True,
        sort_order=1,
        version=1,
    )
    db.add(row)
    db.flush()
    assert row.id is not None
    assert hasattr(ConfigChangeLog, "revision_before")
    assert hasattr(ConfigChangeLog, "revision_after")
