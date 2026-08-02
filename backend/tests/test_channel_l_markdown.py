"""Channel L 技能 Markdown 导入/导出 与 默认技能种子 测试

覆盖：
- round-trip：parse → export → parse 内容不变
- 校验拒绝：坏 JSON / 超长 system_prompt / 未知占位符 / 未知 frontmatter 字段 /
  未知 config 键 / 超上限 per_item_timeout_sec 与 max_tokens / mode 越界 /
  slug 非法 / discover 占位符用于 filter 技能（按 mode 白名单）
- 种子幂等：两次 seed，第二次完全 no-op（不新增版本、发布指针不变）
"""

import pytest

from app.services.channel_l_markdown import export_skill_markdown, parse_skill_markdown

SAMPLE = """---
slug: filter-non-ufa-issues
name: 非 UFA 问题复核
mode: filter
---

# 说明
desc

## System Prompt
You are a reviewer.

## User Prompt Template
Title: {{issue_title}}

## Config
```json
{"scope": {"skip_ufa": true, "max_candidates": 200}, "llm": {"temperature": 0.1, "max_tokens": 2000, "per_item_timeout_sec": 30}, "filter": {"on_confirmed_false": "skip_persist", "on_confirmed_null": "keep_unreviewed"}}
```
"""


def test_round_trip():
    p = parse_skill_markdown(SAMPLE)
    assert p.slug == "filter-non-ufa-issues"
    assert p.mode == "filter"
    assert p.config["scope"]["skip_ufa"] is True
    md = export_skill_markdown(p, version=1)
    p2 = parse_skill_markdown(md)
    assert p2.system_prompt == p.system_prompt
    assert p2.user_prompt_template == p.user_prompt_template
    assert p2.description == p.description
    assert p2.config == p.config


def test_seed_payloads_round_trip():
    """种子 payload（含 discover 模板内的 ## 小节标题）经 export/parse 必须无损。"""
    from scripts.seed_channel_l_skills import SKILL_PAYLOADS

    for p in SKILL_PAYLOADS:
        md = export_skill_markdown(p, version=1)
        p2 = parse_skill_markdown(md)
        assert p2.slug == p.slug
        assert p2.mode == p.mode
        assert p2.description == p.description
        assert p2.system_prompt == p.system_prompt
        assert p2.user_prompt_template == p.user_prompt_template
        assert p2.config == p.config


def test_discover_seed_prompt_severity_enum_matches_schema():
    """种子 discover prompt 的 severity 枚举必须落在 issue_candidate_v1 合法值
    （danger/warning/info）—— 写 error 会让 LLM 产出被运行时校验器拒项
    （生产影响：最严重的发现被静默丢弃）。"""
    from scripts.seed_channel_l_skills import DISCOVER_SYSTEM_PROMPT, SKILL_PAYLOADS

    assert '"severity": "danger/warning/info"' in DISCOVER_SYSTEM_PROMPT
    assert "error/warning/info" not in DISCOVER_SYSTEM_PROMPT
    disc = next(p for p in SKILL_PAYLOADS if p.slug == "discover-section-issues")
    assert disc.system_prompt == DISCOVER_SYSTEM_PROMPT


def test_invalid_json_rejected():
    bad = SAMPLE.replace('"skip_ufa": true', "not-json")
    with pytest.raises(ValueError, match="config"):
        parse_skill_markdown(bad)


def test_oversized_system_prompt_rejected():
    bad = SAMPLE.replace("You are a reviewer.", "x" * 10001)
    with pytest.raises(ValueError, match="system_prompt"):
        parse_skill_markdown(bad)


def test_unknown_placeholder_rejected():
    bad = SAMPLE.replace("{{issue_title}}", "{{evil}}")
    with pytest.raises(ValueError, match="evil"):
        parse_skill_markdown(bad)


def test_discover_placeholder_on_filter_skill_rejected():
    """占位符白名单按 mode 隔离：filter 技能不允许 discover 占位符。"""
    bad = SAMPLE.replace("{{issue_title}}", "{{report_meta}}")
    with pytest.raises(ValueError, match="report_meta"):
        parse_skill_markdown(bad)


def test_unknown_frontmatter_field_rejected():
    bad = SAMPLE.replace("mode: filter", "mode: filter\nowner: amon")
    with pytest.raises(ValueError, match="owner"):
        parse_skill_markdown(bad)


def test_unknown_config_key_rejected():
    bad = SAMPLE.replace('"max_candidates": 200', '"max_candidates": 200, "bogus": 1')
    with pytest.raises(ValueError, match="bogus"):
        parse_skill_markdown(bad)


def test_over_cap_per_item_timeout_rejected():
    bad = SAMPLE.replace('"per_item_timeout_sec": 30', '"per_item_timeout_sec": 9999')
    with pytest.raises(ValueError, match="per_item_timeout_sec"):
        parse_skill_markdown(bad)


def test_over_cap_max_tokens_rejected():
    bad = SAMPLE.replace('"max_tokens": 2000', '"max_tokens": 9999')
    with pytest.raises(ValueError, match="max_tokens"):
        parse_skill_markdown(bad)


def test_invalid_mode_rejected():
    bad = SAMPLE.replace("mode: filter", "mode: rewrite")
    with pytest.raises(ValueError, match="mode"):
        parse_skill_markdown(bad)


def test_invalid_slug_rejected():
    bad = SAMPLE.replace("slug: filter-non-ufa-issues", "slug: Bad_Slug!")
    with pytest.raises(ValueError, match="slug"):
        parse_skill_markdown(bad)


def test_missing_frontmatter_close_rejected():
    bad = SAMPLE.replace("mode: filter\n---\n", "mode: filter\n")
    with pytest.raises(ValueError, match="frontmatter"):
        parse_skill_markdown(bad)


def test_missing_config_section_rejected():
    bad = SAMPLE.split("## Config")[0]
    with pytest.raises(ValueError, match="config"):
        parse_skill_markdown(bad)


def test_crlf_and_bom_normalized():
    p_lf = parse_skill_markdown(SAMPLE)
    p_crlf = parse_skill_markdown("\ufeff" + SAMPLE.replace("\n", "\r\n"))
    assert p_crlf.slug == p_lf.slug
    assert p_crlf.system_prompt == p_lf.system_prompt
    assert p_crlf.user_prompt_template == p_lf.user_prompt_template
    assert p_crlf.config == p_lf.config


def test_duplicate_section_rejected():
    bad = SAMPLE.replace(
        "## User Prompt Template", "## System Prompt\nsecond\n\n## User Prompt Template"
    )
    with pytest.raises(ValueError, match="System Prompt"):
        parse_skill_markdown(bad)


def test_export_rejects_known_heading_line():
    """导出守卫：内容行与段标题冲突时拒绝导出（否则再导入会被截断）。"""
    p = parse_skill_markdown(SAMPLE)
    p.system_prompt = "line one\n## Config\nline two"
    with pytest.raises(ValueError, match="system_prompt"):
        export_skill_markdown(p, version=1)


def test_seed_default_channel_l_skills_idempotent(db):
    from app.models.models import AuditSkill, AuditSkillVersion
    from scripts.seed_channel_l_skills import seed_default_channel_l_skills

    seed_default_channel_l_skills(db)

    skills = {s.slug: s for s in db.query(AuditSkill).all()}
    assert set(skills) == {"filter-non-ufa-issues", "discover-section-issues"}
    for skill in skills.values():
        assert skill.status == "published"
        assert skill.published_version_id is not None
        pv = skill.published_version
        assert pv is not None
        assert pv.state == "published"
        assert pv.version == 1
        assert pv.published_at is not None
        # 系统操作：不归属任何用户
        assert skill.created_by is None
        assert skill.updated_by is None

    filt = skills["filter-non-ufa-issues"]
    assert filt.mode == "filter"
    # 治理锁定（Task 5）：全新库 filter v1 必须使用固定 UUID，
    # pipeline 生产契约（PIPELINE_FILTER_SKILL_VERSION_ID）按此 ID 绑定
    from scripts.seed_channel_l_skills import PIPELINE_FILTER_V1_VERSION_ID

    assert filt.published_version.id == PIPELINE_FILTER_V1_VERSION_ID
    assert filt.published_version.version == 1
    # 留空 → 运行时回退 call_llm_for_review 内置 prompt（spec §2.3 路径 2）
    assert filt.published_version.user_prompt_template == ""
    assert filt.published_version.config["llm"]["max_tokens"] == 2000
    assert filt.published_version.config["scope"]["skip_ufa"] is True

    disc = skills["discover-section-issues"]
    assert disc.mode == "discover"
    assert disc.published_version.config["discover"]["output_schema"] == "issue_candidate_v1"
    assert "{{report_meta}}" in disc.published_version.user_prompt_template
    assert "{{section_bundle}}" in disc.published_version.user_prompt_template
    assert "{{existing_issues_summary}}" in disc.published_version.user_prompt_template

    assert db.query(AuditSkillVersion).count() == 2

    # 二次执行：内容一致 → 完全 no-op（不新增版本、发布指针不变）
    pointers_before = {s.slug: s.published_version_id for s in db.query(AuditSkill).all()}
    seed_default_channel_l_skills(db)
    assert db.query(AuditSkillVersion).count() == 2
    pointers_after = {s.slug: s.published_version_id for s in db.query(AuditSkill).all()}
    assert pointers_before == pointers_after
