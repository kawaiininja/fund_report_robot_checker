"""
文件路径与上传安全公共工具
- safe_resolve_upload_path: 防止路径遍历，确保所有最终路径在 uploads 根目录内
- save_upload_file: 流式拷贝并限制单文件最大字节
- validate_extension: 后缀白名单
"""

import logging
from pathlib import Path
from typing import BinaryIO

from fastapi import HTTPException, UploadFile

from .config import settings

logger = logging.getLogger(__name__)

UPLOAD_ROOT = Path(settings.UPLOAD_DIR).resolve()

# 允许绝对路径访问的白名单目录（兼容 Scanner 存储的本地绝对路径）
_ABSOLUTE_PATH_ALLOWLIST: list[Path] = [
    UPLOAD_ROOT,
]

ALLOWED_UPLOAD_EXTENSIONS = {
    "pdf", "doc", "docx", "xlsx", "xls", "html", "htm",
}


def register_allowed_dir(dir_path: Path) -> None:
    """注册允许绝对路径访问的目录（供 Scanner 等模块调用）"""
    resolved = dir_path.resolve()
    if resolved not in _ABSOLUTE_PATH_ALLOWLIST:
        _ABSOLUTE_PATH_ALLOWLIST.append(resolved)


def max_upload_bytes() -> int:
    """单文件上传字节上限（单一配置源 settings.MAX_UPLOAD_SIZE_MB）。"""
    return int(settings.MAX_UPLOAD_SIZE_MB) * 1024 * 1024


def ensure_upload_root() -> Path:
    UPLOAD_ROOT.mkdir(parents=True, exist_ok=True)
    return UPLOAD_ROOT


def safe_resolve_upload_path(file_url: str) -> Path:
    """将数据库存储的 file_url 解析为安全的绝对路径。

    支持格式：
    1. "/uploads/xxx.docx" 或 "uploads/xxx.docx" → 基于 UPLOAD_ROOT 解析
    2. "/uploads/docs/xxx.docx" 或 "uploads/docs/xxx.docx" → 支持子目录
    3. 绝对路径且在白名单目录内 → 直接返回（兼容 Scanner）

    路径穿越防护：所有路径必须通过 relative_to 校验，确保不会逃逸出 UPLOAD_ROOT
    或白名单目录。
    """
    if not file_url:
        raise HTTPException(status_code=400, detail="文件路径为空")

    # 判断 file_url 是否为 DB 中存储的 "逻辑路径"（如 /uploads/xxx 或 uploads/docs/xxx）
    # 还是真正的本地绝对路径（如 /tmp/audit-uploads/xxx 或 Scanner 存储的绝对路径）
    cleaned = file_url.lstrip("/").replace("\\", "/")

    # /uploads/ 前缀或纯文件名/子目录 → 走 UPLOAD_ROOT 相对路径分支
    if (
        cleaned.startswith("uploads/")
        or not Path(file_url).is_absolute()  # 如 "abc.pdf" 或 "docs/abc.pdf"
        or (Path(file_url).is_absolute() and cleaned.startswith("uploads/"))  # 如 "/uploads/abc.pdf"
    ):
        # 去掉 "uploads/" 前缀（如果有）
        if cleaned.startswith("uploads/"):
            cleaned = cleaned[len("uploads/"):]
        candidate = (UPLOAD_ROOT / cleaned).resolve()

        # 安全校验：最终路径必须在 UPLOAD_ROOT 内
        try:
            candidate.relative_to(UPLOAD_ROOT)
        except ValueError:
            raise HTTPException(status_code=400, detail="非法的文件路径")

        return candidate

    # 真正的本地绝对路径：校验是否在白名单目录内
    abs_candidate = Path(file_url).resolve()
    if _is_under_allowed_dir(abs_candidate) and abs_candidate.exists():
        return abs_candidate

    # 绝对路径不在白名单内 → 拒绝
    logger.warning("拒绝访问白名单外的绝对路径: %s", file_url)
    raise HTTPException(status_code=400, detail="非法的文件路径")


def _is_under_allowed_dir(path: Path) -> bool:
    """检查路径是否在白名单目录下（防止路径穿越）"""
    for allowed in _ABSOLUTE_PATH_ALLOWLIST:
        try:
            path.relative_to(allowed)
            return True
        except ValueError:
            continue
    return False


def validate_extension(filename: str) -> str:
    if not filename or "." not in filename:
        raise HTTPException(status_code=400, detail="文件缺少有效的扩展名")

    ext = filename.rsplit(".", 1)[-1].lower()
    if ext not in ALLOWED_UPLOAD_EXTENSIONS:
        raise HTTPException(
            status_code=400,
            detail=f"不支持的文件类型：.{ext}（允许：{', '.join(sorted(ALLOWED_UPLOAD_EXTENSIONS))})",
        )
    return ext


def save_upload_file(upload: UploadFile, dest: Path) -> int:
    """流式拷贝，超过单文件大小上限抛 413。写盘中途异常清理半截残文件。"""
    max_bytes = max_upload_bytes()
    chunk_size = 1024 * 1024
    total = 0
    exceeded = False
    succeeded = False

    dest.parent.mkdir(parents=True, exist_ok=True)
    try:
        with open(dest, "wb") as out:
            while True:
                chunk = upload.file.read(chunk_size)
                if not chunk:
                    break
                total += len(chunk)
                if total > max_bytes:
                    exceeded = True
                    break
                out.write(chunk)
        if not exceeded:
            succeeded = True
    finally:
        if not succeeded:
            try:
                dest.unlink(missing_ok=True)
            except OSError:
                pass
        if exceeded:
            raise HTTPException(
                status_code=413,
                detail={"code": "FILE_TOO_LARGE", "message": "文件大小超过上传限制"},
            )

    return total


def assert_files_count(files: list[UploadFile], max_count: int = 20) -> None:
    if len(files) > max_count:
        raise HTTPException(
            status_code=400,
            detail=f"单次上传文件数超过限制 {max_count}",
        )
    if not files:
        raise HTTPException(status_code=400, detail="未提供文件")
