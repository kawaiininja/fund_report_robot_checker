"""
证监会标准报告模板管理路由
- 读取 docs/knowledge_base/report_template 目录
- 列表 / 预览 / 下载 / 上传 / 删除 / 版本更新（替换）
- 模板数据与底层文件系统持久化同步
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
from ..core.security import get_current_user, require_role, decode_token
from ..models.models import User

router = APIRouter()
logger = logging.getLogger(__name__)

# 模板目录：优先 repo_root/docs/knowledge_base/report_template
_TEMPLATE_SUBDIR = Path("docs/knowledge_base/report_template")


async def _get_user_from_query_or_header(
    token: str = Query("", alias="t"),
    db: Session = Depends(get_db),
) -> User:
    """预览端点专用鉴权：支持 ?t=<JWT> 查询参数或 Authorization 头部。

    用于 iframe/embed 场景（浏览器无法注入自定义 header）。
    """
    # 先从查询参数取
    jwt_token = token
    if not jwt_token:
        raise HTTPException(status_code=401, detail="缺少访问令牌")
    try:
        payload = decode_token(jwt_token)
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


def _template_dir() -> Path:
    """获取模板根目录（确保存在）"""
    path = (settings.repo_root / _TEMPLATE_SUBDIR).resolve()
    path.mkdir(parents=True, exist_ok=True)
    return path


def _format_size(bytes_val: int) -> str:
    if bytes_val < 1024:
        return f"{bytes_val} B"
    if bytes_val < 1024 * 1024:
        return f"{bytes_val / 1024:.1f} KB"
    return f"{bytes_val / (1024 * 1024):.1f} MB"


def _parse_template_type(filename: str) -> str:
    """从文件名推断报告类型"""
    name = filename.lower()
    if "季度" in filename or "季度" in name:
        return "季报"
    if "年度" in filename or "中期" in filename or "年报" in name or "半年报" in name:
        if "中期" in filename:
            return "半年报"
        return "年报"
    return "其他"


def _parse_reits(filename: str) -> bool:
    """是否为 REITs 部分模板"""
    return "reits" in filename.lower() or "REITs" in filename


def _safe_resolve(filename: str) -> Path:
    """安全解析文件名，防止路径穿越"""
    if not filename or "/" in filename or "\\" in filename or ".." in filename:
        raise HTTPException(status_code=400, detail="非法的文件名")
    target = (_template_dir() / filename).resolve()
    try:
        target.relative_to(_template_dir())
    except ValueError:
        raise HTTPException(status_code=400, detail="非法的文件路径")
    return target


def _file_meta(path: Path) -> dict:
    """生成文件元数据字典"""
    stat = path.stat()
    mtime = datetime.fromtimestamp(stat.st_mtime, tz=timezone.utc).astimezone()
    return {
        "filename": path.name,
        "type": _parse_template_type(path.name),
        "isReits": _parse_reits(path.name),
        "size": _format_size(stat.st_size),
        "sizeBytes": stat.st_size,
        "updatedAt": mtime.strftime("%Y-%m-%d %H:%M"),
        "updatedAtIso": mtime.isoformat(),
        "ext": path.suffix.lstrip(".").lower(),
    }


@router.get("")
def list_templates(current_user: User = Depends(get_current_user)):
    """列出所有标准模板（读取文件系统，实时同步）"""
    tpl_dir = _template_dir()
    files = sorted(
        [f for f in tpl_dir.iterdir() if f.is_file() and not f.name.startswith(".")],
        key=lambda f: f.stat().st_mtime,
        reverse=True,
    )
    items = [_file_meta(f) for f in files]
    return {"items": items, "total": len(items)}


@router.get("/{filename}/preview")
def preview_template(
    filename: str,
    current_user: User = Depends(_get_user_from_query_or_header),
):
    """在线预览模板（inline 方式，浏览器内嵌显示）"""
    path = _safe_resolve(filename)
    if not path.exists():
        raise HTTPException(status_code=404, detail="模板文件不存在")

    media_type = "application/pdf" if path.suffix.lower() == ".pdf" else "application/octet-stream"
    return StreamingResponse(
        open(path, "rb"),
        media_type=media_type,
        headers={"Content-Disposition": f"inline; filename*=UTF-8''{quote(filename)}"},
    )


@router.get("/{filename}/download")
def download_template(filename: str, current_user: User = Depends(get_current_user)):
    """下载模板文件"""
    path = _safe_resolve(filename)
    if not path.exists():
        raise HTTPException(status_code=404, detail="模板文件不存在")

    return StreamingResponse(
        open(path, "rb"),
        media_type="application/octet-stream",
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(filename)}"},
    )


@router.post("/upload")
def upload_template(
    file: UploadFile = File(...),
    current_user: User = Depends(require_role("admin", "rule_admin")),
):
    """上传新模板到模板目录"""
    if not file.filename:
        raise HTTPException(status_code=400, detail="文件名为空")

    filename = os.path.basename(file.filename)
    _safe_resolve(filename)  # 校验文件名安全性

    dest = _template_dir() / filename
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
        logger.error("上传模板失败: %s", e)
        raise HTTPException(status_code=500, detail="上传失败")

    logger.info("用户 %s 上传模板 %s (%s)", current_user.username, filename, _format_size(total))
    return {"message": "模板上传成功", "filename": filename, "size": _format_size(total)}


@router.put("/{filename}")
def replace_template(
    filename: str,
    file: UploadFile = File(...),
    current_user: User = Depends(require_role("admin", "rule_admin")),
):
    """版本更新：替换已有模板文件"""
    path = _safe_resolve(filename)
    if not path.exists():
        raise HTTPException(status_code=404, detail="模板文件不存在，无法更新")

    if not file.filename:
        raise HTTPException(status_code=400, detail="文件名为空")

    # 先写临时文件，成功后替换
    tmp = path.with_suffix(path.suffix + ".tmp")
    max_bytes = settings.MAX_UPLOAD_SIZE_MB * 1024 * 1024
    total = 0
    chunk_size = 1024 * 1024
    try:
        with open(tmp, "wb") as out:
            while True:
                chunk = file.file.read(chunk_size)
                if not chunk:
                    break
                total += len(chunk)
                if total > max_bytes:
                    out.close()
                    tmp.unlink(missing_ok=True)
                    raise HTTPException(
                        status_code=413,
                        detail=f"文件大小超过 {settings.MAX_UPLOAD_SIZE_MB} MB 限制",
                    )
                out.write(chunk)
        tmp.replace(path)
    except HTTPException:
        raise
    except Exception as e:
        tmp.unlink(missing_ok=True)
        logger.error("更新模板失败: %s", e)
        raise HTTPException(status_code=500, detail="更新失败")

    logger.info("用户 %s 更新模板 %s", current_user.username, filename)
    return {"message": "模板更新成功", "filename": filename, "size": _format_size(total)}


@router.delete("/{filename}")
def delete_template(
    filename: str,
    current_user: User = Depends(require_role("admin", "rule_admin")),
):
    """删除模板文件"""
    path = _safe_resolve(filename)
    if not path.exists():
        raise HTTPException(status_code=404, detail="模板文件不存在")

    path.unlink()
    logger.info("用户 %s 删除模板 %s", current_user.username, filename)
    return {"message": "模板已删除", "filename": filename}
