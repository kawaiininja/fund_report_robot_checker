"""审核通道开关读取测试：_read_channel_flags"""

import pytest

from app.models.models import SystemConfig
from app.services.audit_pipeline import _read_channel_flags


class TestReadChannelFlags:
    """U/B/C fail-open；L fail-closed（只有明确为 "true" 才开启）。"""

    def test_default_l_disabled_others_enabled(self, db):
        flags = _read_channel_flags(db)
        assert flags == {"u": True, "b": True, "c": True, "l": False}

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

    def test_read_error_l_fail_closed(self, db, monkeypatch):
        def _boom(*args, **kwargs):
            raise RuntimeError("db down")

        monkeypatch.setattr(db, "query", _boom)
        flags = _read_channel_flags(db)
        assert flags == {"u": True, "b": True, "c": True, "l": False}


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
