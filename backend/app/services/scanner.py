"""
文件夹扫描服务 — 自动发现并处理新增文档

功能：
  - 轮询扫描指定文件夹，发现符合条件的 Word/PDF 文档
  - 支持文件名规则匹配进行自动分拣归类
  - 新文件自动触发审核 pipeline
  - 防止重复处理（基于文件路径+修改时间）

使用方式：
  1. 通过 API 配置扫描目录和规则
  2. 后台定时执行扫描
  3. 或通过 watchdog 实时监听文件系统事件
"""

import os
import re
import logging
import asyncio
from datetime import datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

logger = logging.getLogger(__name__)


# ---- 文件分类规则 ----

# 基金代码_报告类型_*.docx/pdf
_FILENAME_PATTERN = re.compile(
    r"^(?P<code>\d{4,8})_(?P<rtype>annual|semi|q[1-4])_(?P<rest>.*?)\.(pdf|docx)$",
    re.IGNORECASE,
)

# 报告类型 → 期末日期映射
_REPORT_TYPE_PERIOD_END = {
    "annual": "12-31",
    "semi": "06-30",
    "q1": "03-31",
    "q2": "06-30",
    "q3": "09-30",
    "q4": "12-31",
}

# 报告类型中文映射
_REPORT_TYPE_LABELS = {
    "annual": "年报",
    "semi": "半年报",
    "q1": "一季报",
    "q2": "二季报",
    "q3": "三季报",
    "q4": "四季报",
}


class DocumentClassifier:
    """文档分类器：根据文件名/内容将文档分拣归类"""

    @staticmethod
    def classify_by_filename(filename: str) -> dict:
        """
        从文件名推断文档分类信息

        Returns:
            {
                "fund_code": str | None,
                "report_type": str | None,     # annual/semi/q1-q4
                "report_type_label": str | None, # 年报/半年报/一季报...
                "period_end": str | None,        # YYYY-MM-DD
                "year": str | None,
            }
        """
        if not filename:
            return {}

        m = _FILENAME_PATTERN.match(filename.strip())
        if not m:
            return {}

        rtype = m.group("rtype").lower()
        rest = m.group("rest")
        year_match = re.search(r"(20\d{2})", rest)
        year = year_match.group(1) if year_match else str(datetime.now().year)
        md = _REPORT_TYPE_PERIOD_END.get(rtype, "12-31")

        return {
            "fund_code": m.group("code"),
            "report_type": rtype,
            "report_type_label": _REPORT_TYPE_LABELS.get(rtype, rtype),
            "period_end": f"{year}-{md}",
            "year": year,
        }

    @staticmethod
    def classify_by_content(sections: list[dict], extracted_data: dict | None = None) -> dict:
        """
        根据文档内容进行更精确的分类（LLM Task1 结果）

        当文件名无法提供足够信息时，使用 LLM 提取的分类结果。
        """
        if extracted_data and "report_info" in extracted_data:
            ri = extracted_data["report_info"]
            return {
                "fund_name": ri.get("fund_name") or ri.get("fund_short_name"),
                "fund_type": ri.get("fund_type"),
                "report_type": ri.get("report_type"),
            }
        return {}


class FolderScanner:
    """
    文件夹扫描器

    扫描指定目录，发现新文件并触发处理流程。
    使用文件指纹（路径+修改时间+大小）防止重复处理。
    """

    def __init__(
        self,
        watch_dir: str,
        processed_dir: str | None = None,
        file_extensions: list[str] | None = None,
    ):
        """
        Args:
            watch_dir: 监控的文件夹路径
            processed_dir: 已处理文件归档目录（None 则不归档）
            file_extensions: 关注的文件扩展名，默认 [".pdf", ".docx"]
        """
        self.watch_dir = Path(watch_dir)
        self.processed_dir = Path(processed_dir) if processed_dir else None
        self.file_extensions = file_extensions or [".pdf", ".docx"]
        self._processed_files: dict[str, dict] = {}  # fingerprint → info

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

        for root, dirs, files in os.walk(self.watch_dir):
            for filename in files:
                file_path = Path(root) / filename

                # 过滤扩展名
                if file_path.suffix.lower() not in self.file_extensions:
                    continue

                # 计算文件指纹
                stat = file_path.stat()
                fingerprint = f"{file_path}:{stat.st_mtime}:{stat.st_size}"

                # 跳过已处理文件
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
                self._processed_files[fingerprint] = info
                logger.info(f"发现新文件: {filename} → {file_type}, 分类={classification}")

        return new_files

    def mark_processed(self, file_path: str, report_id: str | None = None):
        """标记文件已处理并可选归档"""
        if self.processed_dir:
            src = Path(file_path)
            if src.exists():
                dest_dir = self.processed_dir / "processed"
                dest_dir.mkdir(parents=True, exist_ok=True)
                dest = dest_dir / src.name
                # 避免目标文件已存在
                if dest.exists():
                    stem = src.stem
                    suffix = src.suffix
                    dest = dest_dir / f"{stem}_{datetime.now().strftime('%Y%m%d%H%M%S')}{suffix}"
                src.rename(dest)
                logger.info(f"已归档: {src.name} → {dest}")

        if report_id:
            # 更新指纹记录
            for fp, info in self._processed_files.items():
                if info.get("file_path") == file_path:
                    info["report_id"] = report_id
                    info["processed_at"] = datetime.now().isoformat()
                    break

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


def configure_scanner(watch_dir: str, processed_dir: str | None = None) -> FolderScanner:
    """配置并返回全局扫描器实例"""
    global _scanner
    _scanner = FolderScanner(watch_dir=watch_dir, processed_dir=processed_dir)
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
        while True:
            try:
                scanner = get_scanner()
                if scanner:
                    new_files = scanner.scan()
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


async def _process_new_files(new_files: list[dict]):
    """
    处理新发现的文件：创建报告记录 + 触发审核 pipeline

    此函数会调用 reports.py 中的 pipeline 逻辑。
    """
    from ..core.database import SessionLocal
    from ..models.models import Report, Fund, AuditSession
    from ..routers.tasks import init_task, update_task_progress, complete_task, fail_task

    for file_info in new_files:
        db = SessionLocal()
        try:
            file_path = file_info["file_path"]
            filename = file_info["filename"]
            file_type = file_info["file_type"]
            classification = file_info["classification"]

            fund_code = classification.get("fund_code")
            report_type = classification.get("report_type")
            period_end = classification.get("period_end")

            if not fund_code or not report_type or not period_end:
                logger.warning(f"文件分类信息不完整，跳过: {filename}")
                continue

            # 查找基金
            fund = db.query(Fund).filter(Fund.code == fund_code).first()
            if not fund:
                logger.warning(f"基金代码未找到: {fund_code}，跳过文件: {filename}")
                continue

            # 检查是否已有同基金同期的报告
            existing = db.query(Report).filter(
                Report.fund_id == fund.id,
                Report.report_type == report_type,
                Report.period_end == period_end,
            ).first()
            if existing:
                logger.info(f"报告已存在: fund={fund_code}, type={report_type}, period={period_end}，跳过")
                continue

            # 创建报告记录
            # 将文件复制到 UPLOAD_ROOT，统一 file_url 格式为 /uploads/xxx.docx
            import shutil
            from ..core.file_safety import UPLOAD_ROOT, ensure_upload_root
            ensure_upload_root()
            stored_name = f"{uuid4()}.{file_type}"
            dest_path = UPLOAD_ROOT / stored_name
            shutil.copy2(file_path, str(dest_path))
            stored_url = f"/uploads/{stored_name}"

            report = Report(
                fund_id=fund.id,
                report_type=report_type,
                period_end=period_end,
                version="初稿",
                file_url=stored_url,
                status="待审核",
            )
            db.add(report)
            db.commit()
            db.refresh(report)

            # 触发审核 pipeline
            task_id = str(uuid4())
            init_task(task_id)
            report.status = "审核中"
            db.commit()

            # 在后台执行审核
            from ..services.audit_pipeline import run_audit_pipeline
            session = AuditSession(report_id=report.id, operator=None)
            db.add(session)
            db.commit()
            db.refresh(session)

            asyncio.create_task(
                run_audit_pipeline(
                    task_id=task_id,
                    report_id=str(report.id),
                    session_id=str(session.id),
                )
            )

            # 标记已处理
            scanner = get_scanner()
            if scanner:
                scanner.mark_processed(file_path, str(report.id))

            logger.info(f"文件处理已触发: {filename} → report_id={report.id}")

        except Exception as e:
            logger.error(f"处理文件失败: {file_info.get('filename', '?')}: {e}", exc_info=True)
        finally:
            db.close()
