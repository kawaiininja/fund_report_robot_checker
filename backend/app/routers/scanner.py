"""扫描任务路由 — 文件夹扫描配置与控制"""

import asyncio
import logging

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from ..core.security import require_role
from ..models.models import User

logger = logging.getLogger(__name__)

router = APIRouter()


class ScannerConfigIn(BaseModel):
    watch_dir: str
    target_dir: str | None = None
    processed_dir: str | None = None  # 已废弃，等同 target_dir
    interval_seconds: int = 60


class ScannerStatusOut(BaseModel):
    running: bool
    watch_dir: str | None = None
    processed_count: int = 0


@router.post("/scanner/configure")
async def configure_scanner_endpoint(
    body: ScannerConfigIn,
    current_user: User = Depends(require_role("admin")),
):
    """配置扫描器（仅管理员）"""
    from ..services.scanner import configure_scanner, get_scanner

    scanner = configure_scanner(
        watch_dir=body.watch_dir,
        target_dir=body.target_dir,
        processed_dir=body.processed_dir,
    )
    return {
        "watch_dir": str(scanner.watch_dir),
        "target_dir": str(scanner.target_dir) if scanner.target_dir else None,
        "processed_dir": str(scanner.target_dir) if scanner.target_dir else None,
        "status": "configured",
    }


@router.post("/scanner/start")
async def start_scanner(
    current_user: User = Depends(require_role("admin")),
):
    """启动扫描循环（仅管理员）"""
    from ..services.scanner import get_scanner, start_scan_loop

    scanner = get_scanner()
    if not scanner:
        raise HTTPException(status_code=400, detail={"code": "NOT_CONFIGURED", "message": "请先配置扫描目录"})

    await start_scan_loop(interval_seconds=60)
    return {"status": "started"}


@router.post("/scanner/stop")
async def stop_scanner(
    current_user: User = Depends(require_role("admin")),
):
    """停止扫描循环（仅管理员）"""
    from ..services.scanner import stop_scan_loop

    await stop_scan_loop()
    return {"status": "stopped"}


@router.get("/scanner/status", response_model=ScannerStatusOut)
async def scanner_status(
    current_user: User = Depends(require_role("admin")),
):
    """获取扫描器状态"""
    from ..services.scanner import get_scanner, _scan_task

    scanner = get_scanner()
    return ScannerStatusOut(
        running=_scan_task is not None and not _scan_task.done(),
        watch_dir=str(scanner.watch_dir) if scanner else None,
        processed_count=scanner.stats["processed_count"] if scanner else 0,
    )


@router.post("/scanner/scan-now")
async def scan_now(
    current_user: User = Depends(require_role("admin")),
):
    """手动触发一次扫描并异步处理新文件"""
    from ..services.scanner import get_scanner, _process_new_files

    scanner = get_scanner()
    if not scanner:
        raise HTTPException(status_code=400, detail={"code": "NOT_CONFIGURED", "message": "请先配置扫描目录"})

    new_files = await asyncio.to_thread(scanner.scan)
    if new_files:
        asyncio.create_task(_process_new_files(new_files))

    return {
        "discovered_files": len(new_files),
        "processing": len(new_files) > 0,
        "files": [
            {
                "filename": f["filename"],
                "file_type": f["file_type"],
                "classification": f["classification"],
            }
            for f in new_files
        ],
    }


@router.post("/scanner/reset")
async def reset_scanner(
    current_user: User = Depends(require_role("admin")),
):
    """重置扫描器已处理文件列表，允许重新扫描所有文件"""
    from ..services.scanner import get_scanner

    scanner = get_scanner()
    if not scanner:
        raise HTTPException(status_code=400, detail={"code": "NOT_CONFIGURED", "message": "请先配置扫描目录"})

    previous_count = len(scanner._processed_files)
    scanner._processed_files.clear()

    # 同步清除 scan_log 中的指纹，防止重启后 _hydrate_processed_from_db 恢复
    from ..core.database import SessionLocal
    from ..models.models import ScanLog

    db = SessionLocal()
    try:
        cleared = db.query(ScanLog).filter(ScanLog.file_hash != "").update({"file_hash": ""})
        db.commit()
        if cleared:
            logger.info(f"已清除 scan_log 中 {cleared} 条指纹记录")
    except Exception:
        db.rollback()
        logger.warning("清除 scan_log 指纹失败，仅内存重置生效")
    finally:
        db.close()

    logger.info(f"扫描器指纹已重置，清除 {previous_count} 条记录")

    return {
        "status": "reset",
        "previous_processed_count": previous_count,
        "message": f"已清除 {previous_count} 条已处理记录，下次扫描将重新发现所有文件",
    }
