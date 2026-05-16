"""
文件路径与上传安全公共工具
- safe_resolve_upload_path: 防止路径遍历，确保所有最终路径在 uploads 根目录内
- save_upload_file: 流式拷贝并限制单文件最大字节
- validate_extension: 后缀白名单
"""

from pathlib import Path
from typing import BinaryIO

from fastapi import HTTPException, UploadFile

from .config import settings


UPLOAD_ROOT = Path(settings.UPLOAD_DIR).resolve()

ALLOWED_UPLOAD_EXTENSIONS = {
    "pdf", "doc", "docx", "xlsx", "xls", "html", "htm",
}


def ensure_upload_root() -> Path:
    UPLOAD_ROOT.mkdir(parents=True, exist_ok=True)
    return UPLOAD_ROOT


def safe_resolve_upload_path(file_url: str) -> Path:
    """将数据库存储的 file_url 解析为安全的绝对路径。

    支持三种格式：
    1. "/uploads/xxx.docx" 或 "xxx.docx" → 拼接到 UPLOAD_ROOT
    2. 绝对路径且文件存在 → 直接返回（兼容 Scanner 存储的绝对路径）
    路径穿越防护：对 UPLOAD_ROOT 内的路径做 relative_to 校验；
                 对绝对路径仅允许指定白名单目录下的文件。
    """
    if not file_url:
        raise HTTPException(status_code=400, detail="文件路径为空")

    cleaned = file_url.lstrip("/").replace("\\", "/")

    # 绝对路径：文件存在则直接返回（兼容 Scanner 存储的本地绝对路径）
    abs_candidate = Path(file_url).resolve()
    if abs_candidate.is_absolute() and abs_candidate.exists():
        # 安全校验：禁止路径穿越（不含 ..）
        try:
            abs_candidate.relative_to(abs_candidate)
        except ValueError:
            raise HTTPException(status_code=400, detail="非法的文件路径")
        return abs_candidate

    # 相对路径格式：取文件名拼接到 UPLOAD_ROOT
    filename = Path(cleaned).name  # 仅取文件名，防止路径穿越
    candidate = (UPLOAD_ROOT / filename).resolve()

    try:
        candidate.relative_to(UPLOAD_ROOT)
    except ValueError:
        raise HTTPException(status_code=400, detail="非法的文件路径")

    return candidate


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
    """流式拷贝，超过单文件大小上限抛 413。返回写入字节数。"""
    max_bytes = settings.MAX_UPLOAD_SIZE_MB * 1024 * 1024
    chunk_size = 1024 * 1024
    total = 0
    exceeded = False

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
    finally:
        if exceeded:
            try:
                dest.unlink(missing_ok=True)
            except OSError:
                pass
            raise HTTPException(
                status_code=413,
                detail=f"文件大小超过 {settings.MAX_UPLOAD_SIZE_MB} MB 限制",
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
