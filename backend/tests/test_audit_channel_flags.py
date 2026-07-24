"""审核通道开关读取测试：_read_channel_flags"""

import pytest

from app.models.models import SystemConfig
from app.services.audit_pipeline import _read_channel_flags


class TestReadChannelFlags:
    """值约定：只有明确为 "false" 才关闭；缺失/其他值/读取异常一律开启。"""

    def test_default_all_enabled(self, db):
        flags = _read_channel_flags(db)
        assert flags == {"u": True, "b": True, "c": True, "l": True}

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

    def test_non_false_values_stay_enabled(self, db):
        db.add(SystemConfig(key="audit_channel_b_enabled", value="true"))
        db.add(SystemConfig(key="audit_channel_c_enabled", value="0"))
        db.commit()
        flags = _read_channel_flags(db)
        assert flags["b"] is True
        assert flags["c"] is True

    def test_read_error_fails_open(self, db, monkeypatch):
        def _boom(*args, **kwargs):
            raise RuntimeError("db down")

        monkeypatch.setattr(db, "query", _boom)
        flags = _read_channel_flags(db)
        assert flags == {"u": True, "b": True, "c": True, "l": True}
