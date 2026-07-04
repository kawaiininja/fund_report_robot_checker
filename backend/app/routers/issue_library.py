"""
历史问题库管理路由
- 读取 docs/knowledge_base/issue_library 目录
- 列表 / 预览 / 下载 / 上传 / 删除
- 数据与底层文件系统持久化同步
"""

import logging
import os
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, UploadFile, File, Query
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session

from ..core.config import settings
from ..core.database import get_db
from ..core.security import require_role, decode_token
from ..models.models import User

router = APIRouter()
logger = logging.getLogger(__name__)

_ISSUE_SUBDIR = Path("docs/knowledge_base/issue_library")

# 允许的文件扩展名（问题库常含 Excel/Word/PDF）
_ALLOWED_EXT = {"pdf", "doc", "docx", "xlsx", "xls", "csv"}


def _issue_dir() -> Path:
    path = (settings.repo_root / _ISSUE_SUBDIR).resolve()
    path.mkdir(parents=True, exist_ok=True)
    return path


def _format_size(bytes_val: int) -> str:
    if bytes_val < 1024:
        return f"{bytes_val} B"
    if bytes_val < 1024 * 1024:
        return f"{bytes_val / 1024:.1f} KB"
    return f"{bytes_val / (1024 * 1024):.1f} MB"


def _parse_issue_type(filename: str) -> str:
    """从文件名推断问题库文档类型"""
    name = filename.lower()
    if "汇总" in filename:
        return "问题汇总"
    if "案例" in filename:
        return "案例库"
    if "模板" in filename or "template" in name:
        return "模板"
    if "清单" in filename or "list" in name:
        return "问题清单"
    return "其他"


def _safe_resolve(filename: str) -> Path:
    if not filename or "/" in filename or "\\" in filename or ".." in filename:
        raise HTTPException(status_code=400, detail="非法的文件名")
    target = (_issue_dir() / filename).resolve()
    try:
        target.relative_to(_issue_dir())
    except ValueError:
        raise HTTPException(status_code=400, detail="非法的文件路径")
    return target


def _file_meta(path: Path) -> dict:
    stat = path.stat()
    mtime = datetime.fromtimestamp(stat.st_mtime, tz=timezone.utc).astimezone()
    return {
        "filename": path.name,
        "type": _parse_issue_type(path.name),
        "size": _format_size(stat.st_size),
        "sizeBytes": stat.st_size,
        "updatedAt": mtime.strftime("%Y-%m-%d %H:%M"),
        "updatedAtIso": mtime.isoformat(),
        "ext": path.suffix.lstrip(".").lower(),
    }


async def _get_user_from_query_or_header(
    token: str = Query("", alias="t"),
    db: Session = Depends(get_db),
) -> User:
    """预览端点专用鉴权：支持 ?t=<JWT> 查询参数（用于 iframe 场景）"""
    if not token:
        raise HTTPException(status_code=401, detail="缺少访问令牌")
    try:
        payload = decode_token(token)
        user_id = payload.get("sub")
        token_type = payload.get("type")
        if user_id is None or token_type != "access":
            raise HTTPException(status_code=401, detail="无效的访问令牌")
    except Exception:
        raise HTTPException(status_code=401, detail="令牌解析失败")
    user = db.query(User).filter(User.id == user_id).first()
    if user is None or not user.is_active:
        raise HTTPException(status_code=401, detail="用户不存在或已停用")
    return user


def _validate_ext(filename: str) -> str:
    if not filename or "." not in filename:
        raise HTTPException(status_code=400, detail="文件缺少有效的扩展名")
    ext = filename.rsplit(".", 1)[-1].lower()
    if ext not in _ALLOWED_EXT:
        raise HTTPException(
            status_code=400,
            detail=f"不支持的文件类型：.{ext}（允许：{', '.join(sorted(_ALLOWED_EXT))}）",
        )
    return ext


@router.get("")
def list_issues(current_user: User = Depends(require_role("admin", "rule_admin", "auditor", "reviewer"))):
    """列出历史问题库所有文档"""
    issue_dir = _issue_dir()
    files = sorted(
        [f for f in issue_dir.iterdir() if f.is_file() and not f.name.startswith(".")],
        key=lambda f: f.stat().st_mtime,
        reverse=True,
    )
    items = [_file_meta(f) for f in files]
    return {"items": items, "total": len(items)}


@router.get("/{filename}/preview")
def preview_issue(
    filename: str,
    current_user: User = Depends(_get_user_from_query_or_header),
):
    """在线预览问题库文档（inline 方式）"""
    path = _safe_resolve(filename)
    if not path.exists():
        raise HTTPException(status_code=404, detail="文件不存在")

    ext = path.suffix.lower()
    media_map = {
        ".pdf": "application/pdf",
        ".doc": "application/msword",
        ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        ".xls": "application/vnd.ms-excel",
        ".csv": "text/csv",
    }
    media_type = media_map.get(ext, "application/octet-stream")
    return StreamingResponse(
        open(path, "rb"),
        media_type=media_type,
        headers={"Content-Disposition": f"inline; filename*=UTF-8''{quote(filename)}"},
    )


@router.get("/{filename}/download")
def download_issue(
    filename: str,
    current_user: User = Depends(require_role("admin", "rule_admin", "auditor", "reviewer")),
):
    """下载问题库文档"""
    path = _safe_resolve(filename)
    if not path.exists():
        raise HTTPException(status_code=404, detail="文件不存在")

    return StreamingResponse(
        open(path, "rb"),
        media_type="application/octet-stream",
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(filename)}"},
    )


@router.post("/upload")
def upload_issue(
    file: UploadFile = File(...),
    current_user: User = Depends(require_role("admin", "rule_admin", "auditor", "reviewer")),
):
    """上传问题库文档"""
    if not file.filename:
        raise HTTPException(status_code=400, detail="文件名为空")

    filename = os.path.basename(file.filename)
    _validate_ext(filename)
    _safe_resolve(filename)  # 安全校验

    dest = _issue_dir() / filename
    max_bytes = settings.MAX_UPLOAD_SIZE_MB * 1024 * 1024
    total = 0
    chunk_size = 1024 * 1024
    try:
        with open(dest, "wb") as out:
            while True:
                chunk = file.file.read(chunk_size)
                if not chunk:
                    break
                total += len(chunk)
                if total > max_bytes:
                    out.close()
                    dest.unlink(missing_ok=True)
                    raise HTTPException(
                        status_code=413,
                        detail=f"文件大小超过 {settings.MAX_UPLOAD_SIZE_MB} MB 限制",
                    )
                out.write(chunk)
    except HTTPException:
        raise
    except Exception as e:
        dest.unlink(missing_ok=True)
        logger.error("上传问题库文档失败: %s", e)
        raise HTTPException(status_code=500, detail="上传失败")

    logger.info("用户 %s 上传问题库文档 %s (%s)", current_user.username, filename, _format_size(total))
    return {"message": "文档上传成功", "filename": filename, "size": _format_size(total)}


@router.delete("/{filename}")
def delete_issue(
    filename: str,
    current_user: User = Depends(require_role("admin", "rule_admin")),
):
    """删除问题库文档"""
    path = _safe_resolve(filename)
    if not path.exists():
        raise HTTPException(status_code=404, detail="文件不存在")

    path.unlink()
    logger.info("用户 %s 删除问题库文档 %s", current_user.username, filename)
    return {"message": "文档已删除", "filename": filename}
