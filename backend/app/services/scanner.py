"""
文件夹扫描服务 — 自动发现并处理新增文档

流程：
  1. 启动后按间隔轮询监控目录
  2. 发现新文件 → 搬运至目标目录（成功后监控目录中的源文件被删除）
  3. 从目标目录读取并入库 → 异步触发审核 pipeline
"""

import os
import logging
import asyncio
import hashlib
from datetime import datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

from ..utils.filename_parser import (
    DocumentClassifier,
    fund_type_to_folder,
)

logger = logging.getLogger(__name__)

def _resolve_target_dir(watch_dir: Path, target_dir: str | None) -> Path | None:
    """解析目标目录；与监控目录相同时使用 watch_dir/target 子目录。"""
    if not target_dir or not str(target_dir).strip():
        return None
    watch = watch_dir.resolve()
    target = Path(target_dir).resolve()
    if target == watch:
        return watch / "target"
    return target


def _count_supported_files(root: Path, *, exclude_subtree: Path | None = None) -> int:
    if not root.exists():
        return 0
    total = 0
    exclude = exclude_subtree.resolve() if exclude_subtree else None
    for dirpath, dirnames, filenames in os.walk(root):
        current = Path(dirpath).resolve()
        if exclude:
            try:
                if current == exclude or current.is_relative_to(exclude):
                    dirnames[:] = []
                    continue
            except ValueError:
                pass
        for filename in filenames:
            if Path(filename).suffix.lower() in (".pdf", ".docx", ".doc"):
                total += 1
    return total


class FolderScanner:
    """
    文件夹扫描器

    扫描指定目录，发现新文件并触发处理流程。
    使用文件指纹（路径+修改时间+大小）防止重复处理。
    """

    def __init__(
        self,
        watch_dir: str,
        target_dir: str | None = None,
        processed_dir: str | None = None,
        file_extensions: list[str] | None = None,
    ):
        """
        Args:
            watch_dir: 监控的文件夹路径
            target_dir: 扫描命中文件的目标目录（搬运成功后删除源文件）
            processed_dir: 已废弃，等同 target_dir
            file_extensions: 关注的文件扩展名，默认 [".pdf", ".docx"]
        """
        self.watch_dir = Path(watch_dir).resolve()
        self.target_dir = _resolve_target_dir(self.watch_dir, target_dir or processed_dir)
        self.file_extensions = file_extensions or [".pdf", ".docx"]
        self._processed_files: dict[str, dict] = {}  # fingerprint → info

    @property
    def processed_dir(self) -> Path | None:
        """兼容旧字段名"""
        return self.target_dir

    def _should_skip_walk_dir(self, parent: Path, dirname: str) -> bool:
        if not self.target_dir:
            return False
        child = (parent / dirname).resolve()
        try:
            return child == self.target_dir.resolve() or child.is_relative_to(self.target_dir.resolve())
        except ValueError:
            return False

    def scan(self) -> list[dict]:
        """
        执行一次扫描，返回新发现的文件列表

        Returns:
            [
                {
                    "file_path": str,
                    "filename": str,
                    "file_type": str,      # "pdf" | "docx"
                    "file_size": int,
                    "modified_at": float,
                    "classification": dict, # DocumentClassifier 分类结果
                },
                ...
            ]
        """
        if not self.watch_dir.exists():
            logger.warning(f"扫描目录不存在: {self.watch_dir}")
            return []

        new_files = []
        target_root = self.target_dir.resolve() if self.target_dir else None

        for root, dirs, files in os.walk(self.watch_dir):
            root_path = Path(root).resolve()
            # 不进入目标目录（当目标目录位于监控目录树下时）
            dirs[:] = [d for d in dirs if not self._should_skip_walk_dir(root_path, d)]

            for filename in files:
                file_path = (Path(root) / filename).resolve()

                if target_root:
                    try:
                        if file_path.is_relative_to(target_root):
                            continue
                    except ValueError:
                        pass

                # 过滤扩展名
                if file_path.suffix.lower() not in self.file_extensions:
                    continue

                # 计算文件指纹（使用哈希避免路径过长导致 scan_log.file_hash 越界）
                stat = file_path.stat()
                fingerprint_raw = f"{file_path}:{stat.st_mtime}:{stat.st_size}"
                fingerprint = hashlib.md5(fingerprint_raw.encode("utf-8")).hexdigest()

                # 跳过本轮/历史已处理（搬运并处理完成后才写入）
                if fingerprint in self._processed_files:
                    continue

                # 检测文件类型
                file_type = self._detect_type(file_path)
                if file_type == "unknown":
                    continue

                # 分类
                classification = DocumentClassifier.classify_by_filename(filename)

                info = {
                    "file_path": str(file_path),
                    "filename": filename,
                    "file_type": file_type,
                    "file_size": stat.st_size,
                    "modified_at": stat.st_mtime,
                    "classification": classification,
                    "fingerprint": fingerprint,
                    "discovered_at": datetime.now().isoformat(),
                }

                new_files.append(info)
                logger.info(f"发现新文件: {filename} → {file_type}, 分类={classification}")

        return new_files

    def count_watch_files(self) -> int:
        """监控目录中待搬运文件数（不含目标目录子树）。"""
        return _count_supported_files(self.watch_dir, exclude_subtree=self.target_dir)

    def count_target_files(self) -> int:
        """目标目录及子目录中的文件总数。"""
        if not self.target_dir:
            return 0
        return _count_supported_files(self.target_dir)

    def count_sorted_files(self) -> int:
        """已分拣到基金类型子文件夹的文件数（目标目录一级子目录内）。"""
        if not self.target_dir or not self.target_dir.exists():
            return 0
        total = 0
        for child in self.target_dir.iterdir():
            if child.is_dir():
                total += _count_supported_files(child)
        return total

    def transfer_progress(self) -> dict:
        watch_count = self.count_watch_files()
        target_count = self.count_target_files()
        total = watch_count + target_count
        pct = round(target_count / total * 100) if total else 0
        return {
            "watch_count": watch_count,
            "target_count": target_count,
            "sorted_count": self.count_sorted_files(),
            "total": total,
            "progress_pct": pct,
        }

    def move_to_target(self, file_path: str, fund_type_folder: str | None = None) -> str:
        """
        将监控目录中的文件搬运到目标目录；成功后源文件不再存在。
        若提供 fund_type_folder，则放入目标目录下对应基金类型子文件夹。

        Returns:
            目标目录中的新路径

        Raises:
            ValueError: 未配置目标目录
            FileNotFoundError: 源文件不存在
            OSError: 搬运失败
        """
        import shutil

        if not self.target_dir:
            raise ValueError("未配置目标目录，无法搬运文件")

        src = Path(file_path).resolve()
        if not src.exists():
            raise FileNotFoundError(f"源文件不存在: {file_path}")

        dest_dir = self.target_dir
        if fund_type_folder:
            dest_dir = self.target_dir / fund_type_folder
        dest_dir.mkdir(parents=True, exist_ok=True)
        dest = dest_dir / src.name
        if dest.exists():
            dest = dest_dir / f"{src.stem}_{datetime.now().strftime('%Y%m%d%H%M%S')}{src.suffix}"

        shutil.move(str(src), str(dest))

        if src.exists():
            src.unlink()
            logger.warning(f"搬运后源文件仍存在，已强制删除: {src}")

        logger.info(f"已搬运至目标目录: {src.name} → {dest}")
        return str(dest.resolve())

    def mark_processed(self, file_path: str, report_id: str | None = None):
        """兼容旧调用（现由 move_to_target 完成物理搬运）"""
        pass

    def remember_processed(self, file_info: dict, report_id: str | None = None):
        """处理完成后记录指纹，防止重复扫描"""
        fp = file_info.get("fingerprint")
        if not fp:
            return
        entry = dict(file_info)
        if report_id:
            entry["report_id"] = report_id
            entry["processed_at"] = datetime.now().isoformat()
        self._processed_files[fp] = entry

    def _detect_type(self, file_path: Path) -> str:
        """检测文件类型"""
        ext = file_path.suffix.lower()
        if ext == ".pdf":
            return "pdf"
        if ext in (".docx", ".doc"):
            return "docx"
        return "unknown"

    @property
    def stats(self) -> dict:
        """扫描统计信息"""
        return {
            "watch_dir": str(self.watch_dir),
            "processed_count": len(self._processed_files),
        }


# ---- 扫描任务调度 ----

_scan_task: asyncio.Task | None = None
_scanner: FolderScanner | None = None
_STARTUP_DELAY_SECONDS = 15  # 启动后延迟首次扫描，保证 API（登录等）先可用


def _hydrate_processed_from_db(scanner: FolderScanner) -> int:
    """从 scan_log 恢复已处理文件指纹，避免重启后重复触发大量审核任务"""
    from ..core.database import SessionLocal
    from ..models.models import ScanLog

    db = SessionLocal()
    try:
        rows = (
            db.query(ScanLog)
            .filter(ScanLog.file_hash != "")
            .order_by(ScanLog.created_at.desc())
            .limit(5000)
            .all()
        )
        restored = 0
        seen: set[str] = set()
        for row in rows:
            fp = row.file_hash
            if not fp or fp in seen:
                continue
            seen.add(fp)
            scanner._processed_files[fp] = {
                "file_path": row.file_path,
                "filename": row.file_name,
                "file_size": row.file_size,
                "fingerprint": fp,
                "restored_from": "scan_log",
            }
            restored += 1
        if restored:
            logger.info(f"已从 scan_log 恢复 {restored} 条已处理文件指纹")
        return restored
    finally:
        db.close()


def configure_scanner(
    watch_dir: str,
    target_dir: str | None = None,
    processed_dir: str | None = None,
) -> FolderScanner:
    """配置并返回全局扫描器实例"""
    global _scanner
    _scanner = FolderScanner(
        watch_dir=watch_dir,
        target_dir=target_dir,
        processed_dir=processed_dir,
    )
    _hydrate_processed_from_db(_scanner)
    return _scanner


def get_scanner() -> FolderScanner | None:
    """获取全局扫描器实例"""
    return _scanner


async def start_scan_loop(interval_seconds: int = 60):
    """
    启动后台扫描循环

    Args:
        interval_seconds: 扫描间隔（秒）
    """
    global _scan_task

    if _scan_task and not _scan_task.done():
        logger.warning("扫描循环已在运行")
        return

    async def _loop():
        await asyncio.sleep(_STARTUP_DELAY_SECONDS)
        while True:
            try:
                scanner = get_scanner()
                if scanner:
                    new_files = await asyncio.to_thread(scanner.scan)
                    if new_files:
                        await _process_new_files(new_files)
            except Exception as e:
                logger.error(f"扫描循环异常: {e}", exc_info=True)

            await asyncio.sleep(interval_seconds)

    _scan_task = asyncio.create_task(_loop())
    logger.info(f"文件扫描循环已启动，间隔={interval_seconds}s")


async def stop_scan_loop():
    """停止后台扫描循环"""
    global _scan_task
    if _scan_task and not _scan_task.done():
        _scan_task.cancel()
        try:
            await _scan_task
        except asyncio.CancelledError:
            pass
        _scan_task = None
        logger.info("文件扫描循环已停止")


def _ingest_file(file_path: str, file_type: str) -> tuple[str, str]:
    """读取源文件到上传目录（复制完成即视为读取完成）。"""
    import shutil
    from ..core.file_safety import UPLOAD_ROOT, ensure_upload_root

    ensure_upload_root()
    stored_name = f"{uuid4()}.{file_type}"
    dest_path = UPLOAD_ROOT / stored_name
    shutil.copy2(file_path, str(dest_path))
    return str(dest_path), f"/uploads/{stored_name}"


def _write_scan_log(
    db,
    file_info: dict,
    status: str,
    doc_type: str = "",
    error_message: str | None = None,
    task_id: str | None = None,
    sub_stage: str | None = None,
):
    """将扫描结果写入 scan_log 表，确保跳过的文件也有持久化记录
    
    Args:
        sub_stage: Pipeline 细粒度阶段名 (doc_parse/preprocess/llm_extraction/...)
    """
    from ..models.models import ScanLog

    # 如果 session 处于异常状态，先 rollback 以开启新事务
    if not db.is_active:
        db.rollback()

    log = ScanLog(
        file_path=file_info.get("file_path", ""),
        file_name=file_info.get("filename", ""),
        file_size=file_info.get("file_size", 0),
        file_hash=file_info.get("fingerprint", ""),
        status=status,
        sub_stage=sub_stage,
        doc_type=doc_type,
        error_message=error_message,
        task_id=task_id,
        file_info_json=file_info,
    )
    try:
        db.add(log)
        db.commit()
    except Exception:
        db.rollback()
        logger.warning(f"写入 scan_log 失败: {file_info.get('filename', '?')}")


def update_scan_log_stage(task_id: str, status: str | None = None, sub_stage: str | None = None):
    """更新与 task_id 关联的 ScanLog 的状态和子阶段

    供 Pipeline 各阶段回调，实现 ScanLog 状态实时更新。
    失败不阻塞主流程。
    """
    from ..core.database import SessionLocal
    from ..models.models import ScanLog

    db = SessionLocal()
    try:
        log = db.query(ScanLog).filter(ScanLog.task_id == task_id).first()
        if not log:
            return
        if status:
            log.status = status
        if sub_stage:
            log.sub_stage = sub_stage
        db.commit()
    except Exception:
        db.rollback()
        logger.debug(f"更新 ScanLog 阶段失败: task_id={task_id}")
    finally:
        db.close()


def _resolve_fund(db, classification: dict, filename: str):
    """按基金代码 -> 基金名称 -> 未知基金 的优先级解析基金。

    扫描程序不再因为文件名中缺少基金代码而拒绝文件；只要报告类型/期末日期
    可被识别，就会尝试继续处理。

    名称匹配使用最长匹配优先策略：当多个基金名称是文件名的子串时，
    选择名称最长的基金，避免"联接基金"文件匹配到主基金（子串关系）。
    """
    from ..models.models import Fund

    fund_code = classification.get("fund_code")
    if fund_code:
        fund = db.query(Fund).filter(Fund.code == fund_code).first()
        if fund:
            return fund

    # 基金代码缺失或无效时，尝试用基金名称做子串匹配
    # 最长匹配优先：避免"华安易富黄金...联接基金"匹配到"华安易富黄金..."（主基金）
    funds = db.query(Fund).all()
    best_match = None
    best_match_len = 0
    for f in funds:
        if f.name and f.name in filename:
            if len(f.name) > best_match_len:
                best_match = f
                best_match_len = len(f.name)
    if best_match:
        return best_match

    # 兜底：使用未知基金占位，确保 Report 仍能创建
    unknown = db.query(Fund).filter(Fund.code == "UNKNOWN").first()
    if unknown:
        return unknown

    unknown = Fund(
        code="UNKNOWN",
        name="未识别基金",
        type="未分类",
    )
    db.add(unknown)
    db.commit()
    db.refresh(unknown)
    return unknown


def _process_one_file_sync(file_info: dict) -> dict | None:
    """
    同步处理单个扫描文件（在线程池中执行，避免阻塞事件循环）。

    顺序：搬运至目标目录（删除源文件）→ 校验 → 读取到上传区 → 入库 → 触发 pipeline

    Returns:
        触发 pipeline 所需参数，或 None（跳过/失败已写 scan_log）
    """
    from ..core.database import SessionLocal
    from ..models.models import Report, Fund
    from ..routers.tasks import init_task

    scanner = get_scanner()
    db = SessionLocal()
    source_path = file_info["file_path"]
    filename = file_info["filename"]
    file_type = file_info["file_type"]
    classification = file_info["classification"]

    try:
        if not scanner or not scanner.target_dir:
            raise ValueError("未配置目标目录")

        report_type = classification.get("report_type")
        period_end = classification.get("period_end")

        # 仅校验报告类型和期末日期；不再强制要求文件名中包含基金代码
        if not report_type or not period_end:
            reason = f"分类信息不完整: report_type={report_type}, period_end={period_end}"
            logger.warning(f"文件{reason}，跳过: {filename}")
            _write_scan_log(db, file_info, status="skipped", doc_type=file_type, error_message=reason)
            # 不缓存指纹：允许后续扫描重试（分类信息可能因代码更新而改善）
            return None

        fund = _resolve_fund(db, classification, filename)

        # #1 文件读取：监控目录 → 目标目录
        dest_path = scanner.move_to_target(source_path, fund_type_to_folder(fund.type))
        file_info["source_path"] = source_path
        file_info["file_path"] = dest_path
        file_info["fund_type_folder"] = fund_type_to_folder(fund.type)
        file_path = dest_path

        existing = db.query(Report).filter(
            Report.fund_id == fund.id,
            Report.report_type == report_type,
            Report.period_end == period_end,
        ).first()

        version = "初稿"
        parent_version_id = None
        if existing:
            if existing.status in ("审核中", "待审核", "待提取"):
                reason = (
                    f"报告审核中/待审核: fund={fund.name}({fund.code}), type={report_type}, "
                    f"period={period_end}, status={existing.status}"
                )
                logger.info(f"{reason}，跳过文件: {filename}")
                _write_scan_log(db, file_info, status="skipped", doc_type=file_type, error_message=reason)
                # 不缓存指纹：允许后续扫描重试（报告状态可能变化或基金匹配可能修正）
                return None
            version = "修订稿"
            parent_version_id = existing.id
            logger.info(
                f"报告已存在: fund={fund.name}({fund.code}), type={report_type}, period={period_end}, "
                f"自动创建修订稿（父版本={existing.id}）"
            )

        # 从目标目录读取文件（复制到上传区供审核 pipeline 使用）
        _, stored_url = _ingest_file(file_path, file_type)

        report = Report(
            fund_id=fund.id,
            report_type=report_type,
            period_end=period_end,
            version=version,
            parent_version_id=parent_version_id,
            file_url=stored_url,
            status="待提取",
        )
        db.add(report)
        db.commit()
        db.refresh(report)

        task_id = str(uuid4())
        try:
            init_task(task_id, report_id=str(report.id))
        except Exception:  # noqa: BLE001 — Redis 故障不得阻塞扫描入库
            logger.warning(
                "[Scanner] Redis init_task 写入失败（已忽略，继续扫描入库）task_id=%s",
                task_id, exc_info=True,
            )

        _write_scan_log(
            db,
            file_info,
            status="sorted",
            doc_type=fund.type or file_type,
            error_message=f"version={version}, report_id={report.id}, folder={file_info.get('fund_type_folder')}",
            task_id=task_id,
        )

        if scanner:
            scanner.remember_processed(file_info, report_id=str(report.id))

        logger.info(
            f"文件已读取并分拣: {filename} → {file_info.get('fund_type_folder')} "
            f"report_id={report.id} (version={version})"
        )
        return {
            "task_id": task_id,
            "report_id": str(report.id),
        }

    except Exception as e:
        logger.error(f"处理文件失败: {file_info.get('filename', '?')}: {e}", exc_info=True)
        _write_scan_log(
            db,
            file_info,
            status="error",
            doc_type=file_info.get("file_type", ""),
            error_message=str(e),
        )
        if scanner:
            scanner.remember_processed(file_info)
        return None
    finally:
        db.close()


def spawn_scanned_pipeline(*, task_id: str, report_id: str) -> asyncio.Task:
    from ..core.database import engine
    from ..services.extraction_pipeline import run_extraction_pipeline
    from .integration_idempotency import spawn_report_pipeline

    return spawn_report_pipeline(
        report_id,
        run_extraction_pipeline,
        bind=engine,
        kwargs={"task_id": task_id, "report_id": report_id},
        task_id=task_id,
    )


async def _process_new_files(new_files: list[dict]):
    """
    处理新发现的文件：#1 读取搬运 → #2 分拣入库 → 触发 #3 信息提取 pipeline

    同步步骤在线程池中执行；提取/审核 pipeline 受全局并发信号量限制。
    """
    for file_info in new_files:
        params = await asyncio.to_thread(_process_one_file_sync, file_info)
        if params:
            spawn_scanned_pipeline(
                task_id=params["task_id"],
                report_id=params["report_id"],
            )
