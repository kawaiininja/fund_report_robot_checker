"""审核通道开关读取测试：_read_channel_flags"""

import pytest

from app.models.models import SystemConfig
from app.services.audit_pipeline import _read_channel_flags


class TestReadChannelFlags:
    """U/B/C fail-open；L fail-closed（只有明确为 "true" 才开启）。"""

    def test_default_l_disabled_others_enabled(self, db):
        flags = _read_channel_flags(db)
        assert flags == {"u": True, "b": True, "c": True, "l": False, "banned_words": True}

    def test_l_explicit_true_enables(self, db):
        db.add(SystemConfig(key="audit_channel_l_enabled", value="true"))
        db.commit()
        assert _read_channel_flags(db)["l"] is True

    def test_l_garbage_stays_disabled(self, db):
        db.add(SystemConfig(key="audit_channel_l_enabled", value="1"))
        db.commit()
        assert _read_channel_flags(db)["l"] is False

    def test_explicit_false_disables(self, db):
        db.add(SystemConfig(key="audit_channel_u_enabled", value="false"))
        db.add(SystemConfig(key="audit_channel_l_enabled", value="false"))
        db.commit()
        flags = _read_channel_flags(db)
        assert flags["u"] is False
        assert flags["l"] is False
        assert flags["b"] is True
        assert flags["c"] is True

    def test_false_case_insensitive_and_trimmed(self, db):
        db.add(SystemConfig(key="audit_channel_b_enabled", value="  False  "))
        db.commit()
        flags = _read_channel_flags(db)
        assert flags["b"] is False

    def test_l_true_case_insensitive_and_trimmed(self, db):
        db.add(SystemConfig(key="audit_channel_l_enabled", value="  True  "))
        db.commit()
        flags = _read_channel_flags(db)
        assert flags["l"] is True

    def test_non_false_values_stay_enabled(self, db):
        db.add(SystemConfig(key="audit_channel_b_enabled", value="true"))
        db.add(SystemConfig(key="audit_channel_c_enabled", value="0"))
        db.commit()
        flags = _read_channel_flags(db)
        assert flags["b"] is True
        assert flags["c"] is True

    def test_banned_words_explicit_false_disables(self, db):
        db.add(SystemConfig(key="audit_channel_banned_words_enabled", value="false"))
        db.commit()
        flags = _read_channel_flags(db)
        assert flags["banned_words"] is False
        assert flags["u"] is True
        assert flags["b"] is True
        assert flags["c"] is True

    def test_read_error_l_fail_closed(self, db, monkeypatch):
        def _boom(*args, **kwargs):
            raise RuntimeError("db down")

        monkeypatch.setattr(db, "query", _boom)
        flags = _read_channel_flags(db)
        assert flags == {"u": True, "b": True, "c": True, "l": False, "banned_words": True}


import inspect

from app.services.audit_pipeline import run_audit_pipeline


class TestChannelFlagWiring:
    """源码级回归：pipeline 必须读取 flags 并在四个通道处设卡。"""

    def test_flags_read_at_pipeline_start(self):
        source = inspect.getsource(run_audit_pipeline)
        assert "_read_channel_flags(db)" in source

    def test_channel_u_gated(self):
        source = inspect.getsource(run_audit_pipeline)
        assert 'channel_flags["u"]' in source

    def test_channel_b_gated(self):
        source = inspect.getsource(run_audit_pipeline)
        assert 'channel_flags["b"]' in source

    def test_channel_c_gated(self):
        source = inspect.getsource(run_audit_pipeline)
        assert 'channel_flags["c"]' in source

    def test_channel_l_master_switch(self):
        source = inspect.getsource(run_audit_pipeline)
        assert 'effective_llm_review = channel_flags["l"] and llm_review' in source
        # Stage 4 仅在 effective_llm_review 为真时进入共享运行时复核（Task 5 起
        # 唯一复核循环在 channel_l_runtime；非 effective 走内联全保留 skip 路径）
        assert "if effective_llm_review:" in source
        assert "run_filter_for_pipeline(" in source
        # 生产契约：必须经固定版本 ID 解析器取技能版本（不随 published 指针浮动）
        assert "_resolve_pipeline_filter_version(db)" in source

    def test_pipeline_filter_skill_version_constant(self):
        """治理锁定：固定版本 ID 常量与种子脚本的 v1 UUID 一致。"""
        import uuid

        from app.services.audit_pipeline import PIPELINE_FILTER_SKILL_VERSION_ID
        from scripts.seed_channel_l_skills import PIPELINE_FILTER_V1_VERSION_ID

        assert uuid.UUID(PIPELINE_FILTER_SKILL_VERSION_ID) == PIPELINE_FILTER_V1_VERSION_ID


class TestPipelineFilterVersionResolution:
    """_resolve_pipeline_filter_version：degrade-safe + 模板守卫 + None 权威。"""

    @staticmethod
    def _make_published_skill(db, template):
        import uuid as uuid_mod

        from app.models.models import AuditSkill, AuditSkillVersion

        skill = AuditSkill(
            id=uuid_mod.uuid4(),
            slug="filter-non-ufa-issues",
            name="非 UFA 问题复核",
            description="test",
            mode="filter",
            status="published",
        )
        db.add(skill)
        db.flush()
        ver = AuditSkillVersion(
            id=uuid_mod.uuid4(),
            skill_id=skill.id,
            version=1,
            state="published",
            title="v1",
            system_prompt="sys",
            user_prompt_template=template,
            config={},
        )
        db.add(ver)
        db.flush()
        skill.published_version_id = ver.id
        db.commit()
        return ver

    def test_fixed_id_preferred(self, db):
        """固定 ID 落库时优先返回，不读 published 指针。"""
        from app.services.audit_pipeline import (
            PIPELINE_FILTER_SKILL_VERSION_ID,
            _resolve_pipeline_filter_version,
        )
        from scripts.seed_channel_l_skills import seed_default_channel_l_skills

        seed_default_channel_l_skills(db)
        version = _resolve_pipeline_filter_version(db)
        assert version is not None
        assert str(version.id) == PIPELINE_FILTER_SKILL_VERSION_ID

    def test_fallback_accepts_builtin_prompt_default(self, db):
        """存量库：固定 ID 缺失时回退 published 指针（空模板 = 内置 prompt 默认技能）。"""
        from app.services.audit_pipeline import _resolve_pipeline_filter_version

        ver = self._make_published_skill(db, template="")
        assert _resolve_pipeline_filter_version(db) is not None
        resolved = _resolve_pipeline_filter_version(db)
        assert resolved.id == ver.id

    def test_fallback_rejects_custom_template(self, db):
        """published 版本带自定义模板 → 拒绝隐式引入生产 prompt，返回 None。"""
        from app.services.audit_pipeline import _resolve_pipeline_filter_version

        self._make_published_skill(db, template="标题: {{issue_title}}")
        assert _resolve_pipeline_filter_version(db) is None

    def test_db_error_degrades_to_none(self):
        """DB 异常（如 code-before-migration、表缺失）→ None，绝不抛出。"""
        from unittest.mock import MagicMock

        from app.services.audit_pipeline import _resolve_pipeline_filter_version

        broken = MagicMock()
        broken.get.side_effect = RuntimeError("no such table: audit_skill_version")
        broken.query.side_effect = RuntimeError("db down")
        assert _resolve_pipeline_filter_version(broken) is None

    async def test_pipeline_path_survives_resolution_failure(self):
        """resolver None → pipeline 以 db=None 调运行时（None 权威）：

        不触 DB、不发生 runtime 二次解析，过滤降级为全保留，pipeline 存活。
        """
        from types import SimpleNamespace
        from unittest.mock import AsyncMock

        from app.services import channel_l_runtime as rt

        candidate = SimpleNamespace(
            rule_code="R1", severity="warning", section_id="sec1",
            title="t", description="d", created_at=None,
        )
        structured = SimpleNamespace(
            sections=[SimpleNamespace(id="sec1", full_text="章节内容")]
        )
        results = await rt.run_filter_for_pipeline(
            db=None,  # pipeline 在 resolver 返回 None 时的传法
            report_id=None,
            candidates=[candidate],
            structured=structured,
            rule_map={},
            skill_version=None,
            call_llm_for_review=AsyncMock(),
        )
        assert results == [{"ai_suggestion": None, "skip": False}]
