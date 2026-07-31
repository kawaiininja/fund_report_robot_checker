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

    segment = TextAuditPromptSegment(
        segment_key="role_instruction",
        dimension_code="",
        template_text="你是一名基金定期报告文字审核专家。",
        report_type="",
        enabled=True,
        version=1,
    )
    db.add(segment)
    db.flush()
    assert segment.id is not None

    config = TextAuditConfig(
        key="section_max_chars",
        value="6000",
        report_type="",
        description="单章节送审最大字符数",
        version=1,
    )
    db.add(config)
    db.flush()
    assert config.id is not None

    assert hasattr(ConfigChangeLog, "revision_before")
    assert hasattr(ConfigChangeLog, "revision_after")
