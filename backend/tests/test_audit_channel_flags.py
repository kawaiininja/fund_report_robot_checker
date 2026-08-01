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
        # _batch_llm_review 必须收到 effective_llm_review 而不是原始 llm_review
        assert "call_llm_for_review, effective_llm_review," in source
