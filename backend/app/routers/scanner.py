"""扫描任务路由 — 文件夹扫描配置与控制"""

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from ..core.security import require_role
from ..models.models import User

router = APIRouter()


class ScannerConfigIn(BaseModel):
    watch_dir: str
    processed_dir: str | None = None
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
        processed_dir=body.processed_dir,
    )
    return {
        "watch_dir": str(scanner.watch_dir),
        "processed_dir": str(scanner.processed_dir) if scanner.processed_dir else None,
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
    """手动触发一次扫描"""
    from ..services.scanner import get_scanner

    scanner = get_scanner()
    if not scanner:
        raise HTTPException(status_code=400, detail={"code": "NOT_CONFIGURED", "message": "请先配置扫描目录"})

    new_files = scanner.scan()
    return {
        "discovered_files": len(new_files),
        "files": [
            {
                "filename": f["filename"],
                "file_type": f["file_type"],
                "classification": f["classification"],
            }
            for f in new_files
        ],
    }
