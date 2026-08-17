"""file_safety.py 安全路径解析测试"""

import tempfile
from pathlib import Path

import pytest
from fastapi import HTTPException

from app.core.file_safety import (
    safe_resolve_upload_path,
    UPLOAD_ROOT,
    _is_under_allowed_dir,
)


class TestSafeResolveUploadPath:
    """safe_resolve_upload_path 路径穿越防护与子目录支持"""

    def test_simple_filename(self):
        """简单文件名 → 拼接到 UPLOAD_ROOT"""
        result = safe_resolve_upload_path("abc.pdf")
        assert result == UPLOAD_ROOT / "abc.pdf"

    def test_uploads_prefix(self):
        """/uploads/ 前缀 → 去掉前缀后拼接到 UPLOAD_ROOT"""
        result = safe_resolve_upload_path("/uploads/abc.pdf")
        assert result == UPLOAD_ROOT / "abc.pdf"

    def test_subdir_path(self):
        """子目录路径 → 正确保留子目录"""
        result = safe_resolve_upload_path("/uploads/docs/abc.pdf")
        assert result == UPLOAD_ROOT / "docs" / "abc.pdf"

    def test_subdir_without_prefix(self):
        """无前缀的子目录路径 → 正确解析"""
        result = safe_resolve_upload_path("docs/abc.pdf")
        assert result == UPLOAD_ROOT / "docs" / "abc.pdf"

    def test_path_traversal_blocked(self):
        """路径穿越（..）→ 拒绝"""
        with pytest.raises(HTTPException) as exc_info:
            safe_resolve_upload_path("/uploads/../../../etc/passwd")
        assert exc_info.value.status_code == 400

    def test_empty_path_rejected(self):
        """空路径 → 拒绝"""
        with pytest.raises(HTTPException) as exc_info:
            safe_resolve_upload_path("")
        assert exc_info.value.status_code == 400

    def test_absolute_path_outside_whitelist_rejected(self):
        """白名单外的绝对路径 → 拒绝"""
        with pytest.raises(HTTPException) as exc_info:
            safe_resolve_upload_path("/etc/passwd")
        assert exc_info.value.status_code == 400

    def test_absolute_path_in_whitelist_allowed(self, tmp_path):
        """白名单内的绝对路径且文件存在 → 允许"""
        from app.core.file_safety import register_allowed_dir

        register_allowed_dir(tmp_path)
        test_file = tmp_path / "test.txt"
        test_file.write_text("hello")

        result = safe_resolve_upload_path(str(test_file))
        assert result == test_file.resolve()

    def test_absolute_path_nonexistent_rejected(self, tmp_path):
        """白名单内的绝对路径但文件不存在 → 拒绝（不存在的文件不应返回）"""
        from app.core.file_safety import register_allowed_dir

        register_allowed_dir(tmp_path)
        nonexistent = tmp_path / "nonexistent.txt"
        with pytest.raises(HTTPException) as exc_info:
            safe_resolve_upload_path(str(nonexistent))
        # 文件不存在，绝对路径分支要求文件存在，所以应该被拒绝
        assert exc_info.value.status_code == 400


class TestIsUnderAllowedDir:
    """_is_under_allowed_dir 白名单校验"""

    def test_path_under_upload_root(self):
        """UPLOAD_ROOT 下的路径 → True"""
        assert _is_under_allowed_dir(UPLOAD_ROOT / "docs" / "test.pdf") is True

    def test_path_outside_upload_root(self):
        """UPLOAD_ROOT 外的路径 → False"""
        assert _is_under_allowed_dir(Path("/etc/passwd")) is False

    def test_path_traversal(self):
        """穿越到 UPLOAD_ROOT 外 → False"""
        # /tmp/audit-uploads/../../../etc → /etc
        escaped = (UPLOAD_ROOT / ".." / ".." / "etc").resolve()
        assert _is_under_allowed_dir(escaped) is False


class TestUploadDirPersistence:
    """UPLOAD_DIR 不得指向系统临时目录。

    背景：UPLOAD_DIR 曾默认为 /tmp/audit-uploads，macOS 定期清理 /tmp 导致
    64/74 个报告的源文件丢失、重跑审核时 content_html 被静默覆盖为空。
    根治方案把默认值改为用户主目录下的持久路径，此测试防止默认值回退。
    """

    def test_default_upload_dir_not_in_tmp(self):
        """Settings 的 UPLOAD_DIR 默认值不得位于 /tmp 等系统临时路径"""
        from app.core.config import Settings

        default = Settings.model_fields["UPLOAD_DIR"].default
        assert default is not None
        resolved = str(Path(default).expanduser())
        for tmp_prefix in ("/tmp", "/private/tmp", "/var/folders"):
            assert not resolved.startswith(tmp_prefix), (
                f"UPLOAD_DIR 默认值 {resolved} 位于系统临时目录，"
                "上传文件会被操作系统清理"
            )

    def test_default_upload_dir_under_home(self):
        """默认值应在用户主目录下（跨重启持久）"""
        from app.core.config import Settings

        default = Path(Settings.model_fields["UPLOAD_DIR"].default).expanduser()
        assert str(default).startswith(str(Path.home()))
