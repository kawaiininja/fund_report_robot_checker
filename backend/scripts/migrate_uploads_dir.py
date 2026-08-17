"""一次性迁移：上传目录从 /tmp 搬到持久目录，并对账恢复已丢失文件。

背景：UPLOAD_DIR 曾指向 /tmp/audit-uploads，macOS 定期清理导致
64/74 个报告的源 DOCX 丢失、73 个图片引用中 63 个失效。
本脚本：
  1. 把旧目录全部文件拷贝到新目录（默认 settings.UPLOAD_DIR）
  2. 对仍缺失的 report.file_url，按 scan_log 中 report_id → 目标目录
     原件路径的映射，从 SCAN_TARGET_DIR 恢复
  3. 对源文件已恢复但 content_html 中图片引用失效的报告，用与
     audit_pipeline Stage 2.5 相同的调用整体重建 raw_text /
     content_html / document_tree（章节锚点同源生成，保持一致）

用法（必须从 backend/ 目录运行）：
    PYTHONPATH=src python3 -m scripts.migrate_uploads_dir [--dry-run]
"""

import argparse
import re
import shutil
import sys
from pathlib import Path

from app.core.config import settings
from app.core.database import SessionLocal
from app.models.models import Report, ScanLog
from app.services.audit_pipeline import _build_document_tree
from app.services.docx_html_converter import convert_docx_to_html
from app.services.docx_preprocessor import preprocess_docx

OLD_DIR_DEFAULT = Path("/tmp/audit-uploads")
IMG_REF_RE = re.compile(r'/uploads/([a-f0-9-]+\.[a-z]+)')


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--from-dir", default=str(OLD_DIR_DEFAULT))
    ap.add_argument("--to-dir", default=settings.UPLOAD_DIR)
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    old_dir = Path(args.from_dir)
    new_dir = Path(args.to_dir).expanduser()
    print(f"old={old_dir} new={new_dir} dry_run={args.dry_run}")

    if not args.dry_run:
        new_dir.mkdir(parents=True, exist_ok=True)

    # ---- 1. 存量拷贝 ----
    copied = 0
    if old_dir.exists():
        for f in old_dir.iterdir():
            if not f.is_file():
                continue
            dest = new_dir / f.name
            if dest.exists() and dest.stat().st_size == f.stat().st_size:
                continue
            if not args.dry_run:
                shutil.copy2(f, dest)
            copied += 1
    print(f"[1] 存量拷贝: {copied} 个文件")

    db = SessionLocal()
    try:
        reports = db.query(Report).all()

        # dry-run 下各步不落盘，用 available 集合串联各步的“届时文件是否存在”
        available = {f.name for f in new_dir.iterdir() if f.is_file()} if new_dir.exists() else set()
        if old_dir.exists():
            available |= {f.name for f in old_dir.iterdir() if f.is_file()}

        # ---- 2. 按 scan_log 映射恢复缺失源文件 ----
        restored, still_missing = 0, []
        for r in reports:
            if not r.file_url or not r.file_url.startswith("/uploads/"):
                continue
            name = r.file_url[len("/uploads/"):]
            if name in available:
                continue
            # scan_log.error_message 形如 "version=修订稿, report_id=<uuid>, folder=..."
            log_rows = (
                db.query(ScanLog)
                .filter(ScanLog.error_message.like(f"%{r.id}%"))
                .order_by(ScanLog.created_at.desc())
                .all()
            )
            src = None
            for log in log_rows:
                # file_path 可能带时间戳后缀（去重改名），同目录下去后缀的原件也在
                candidates = [Path(log.file_path)]
                p = Path(log.file_path)
                # 去掉 _YYYYMMDDHHMMSS 后缀得到规范名
                stem = re.sub(r"_\d{14}$", "", p.stem)
                candidates.append(p.parent / f"{stem}{p.suffix}")
                for c in candidates:
                    if c.exists():
                        src = c
                        break
                if src:
                    break
            if src:
                if not args.dry_run:
                    shutil.copy2(src, new_dir / name)
                available.add(name)
                restored += 1
            else:
                still_missing.append((str(r.id), name))
        print(f"[2] 源文件恢复: {restored} 个；仍缺失 {len(still_missing)} 个（需人工重新上传）")
        for rid, name in still_missing:
            print(f"    MISSING report_id={rid} file={name}")

        # ---- 3. 图片引用失效的报告整体重建 ----
        rebuilt, rebuild_failed = 0, []
        for r in reports:
            if not r.content_html:
                continue
            refs = set(IMG_REF_RE.findall(r.content_html))
            broken = [n for n in refs if n not in available]
            if not broken:
                continue
            if not r.file_url or not r.file_url.startswith("/uploads/"):
                continue
            docx_name = r.file_url[len("/uploads/"):]
            docx_path = new_dir / docx_name
            if docx_name not in available or docx_path.suffix.lower() != ".docx":
                rebuild_failed.append((str(r.id), f"{len(broken)} 张图片缺失且源 docx 不可用"))
                continue
            if args.dry_run:
                rebuilt += 1
                continue
            structured = preprocess_docx(str(docx_path), str(r.id))
            raw_text = "".join((sec.full_text or "") + "\n" for sec in structured.sections)
            document_tree = _build_document_tree(structured.sections)
            content_html = convert_docx_to_html(str(docx_path), structured.sections)
            if not content_html.strip():
                rebuild_failed.append((str(r.id), "转换结果为空，跳过"))
                continue
            r.raw_text = raw_text
            r.content_html = content_html
            parsed = dict(r.parsed_structure or {})
            parsed["document_tree"] = list(document_tree)
            parsed["total_chars"] = structured.metadata.get("total_chars", 0)
            parsed["total_sections"] = len(structured.sections)
            r.parsed_structure = parsed
            rebuilt += 1
            print(f"    重建: report_id={r.id} ({len(broken)} 张图片恢复)")
        if not args.dry_run:
            db.commit()
        print(f"[3] 图片重建: {rebuilt} 个报告；失败 {len(rebuild_failed)} 个")
        for rid, why in rebuild_failed:
            print(f"    FAILED report_id={rid}: {why}")

        print("DONE" + (" (dry-run，未写入)" if args.dry_run else ""))
        return 0
    finally:
        db.close()


if __name__ == "__main__":
    sys.exit(main())
