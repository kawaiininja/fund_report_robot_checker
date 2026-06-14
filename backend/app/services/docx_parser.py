"""
Word 文档（.docx）解析封装 — 替代 PDF 解析

Word 文档结构化程度高，段落/表格可直接提取，
无需 PDF 的跨行合并/去噪声等预处理步骤。

解析策略：
  - 段落：按样式（Heading1/2/3）识别章节层级
  - 表格：提取为结构化行列表
  - 输出格式与 parser.py 对齐，可无缝接入下游 pipeline
"""

import os
import logging
from typing import Any
from pathlib import Path

from .docx_numbering import load_style_numbering, compute_display_number

logger = logging.getLogger(__name__)


def parse_docx(file_path: str) -> dict:
    """
    解析 Word 文档，返回结构化内容

    Returns:
        {
            "raw_text": str,          # 全文纯文本
            "total_pages": int,       # 估算页数
            "page_map": dict,         # {行号: 1}（Word无页码概念，统一为1）
            "tables": list[dict],     # 提取的表格
            "paragraphs": list[dict], # 段落列表（含样式信息）
            "sections": list[dict],   # 识别的章节
        }
    """
    if not os.path.exists(file_path):
        raise FileNotFoundError(f"Word 文件不存在: {file_path}")

    try:
        from docx import Document
    except ImportError:
        raise ImportError("请安装 python-docx: pip install python-docx")

    doc = Document(file_path)

    # 加载样式级列表编号定义，用于还原 Word 实际渲染的标题编号
    style_numbering = load_style_numbering(file_path)

    raw_lines = []
    page_map = {}
    tables = []
    paragraphs = []
    body_order = []  # 记录 body 元素顺序：[("para", idx), ("table", idx), ...]
    line_idx = 0
    table_idx = 0
    numbering_counters: dict[str, list[int]] = {}

    # ---- 按 body 元素顺序遍历（段落与表格交替出现） ----
    from docx.oxml.ns import qn
    for child in doc.element.body:
        tag = child.tag.split("}")[-1] if "}" in child.tag else child.tag
        if tag == "p":
            # 从 w:r/w:t 元素提取文本（避免 bookmark/smartTag 等嵌套元素重复）
            # 按文档顺序遍历，确保 w:tab/w:br 出现在正确的位置。
            full_text_parts = []
            for run in child.findall(".//" + qn("w:r")):
                for elem in run:
                    tag = elem.tag.split("}")[-1] if "}" in elem.tag else elem.tag
                    if tag == "t" and elem.text:
                        full_text_parts.append(elem.text)
                    elif tag == "tab":
                        full_text_parts.append("\t")
                    elif tag == "br":
                        full_text_parts.append("\n")
            # 保留行内制表符，仅去除首尾空白；若结果只含空白则视为空行。
            full_text = "".join(full_text_parts).strip(" \n\r")
            if full_text and full_text.replace("\t", "").replace("\n", "").replace(" ", "") == "":
                full_text = ""

            if not full_text:
                continue

            # 获取段落样式
            style_name = ""
            pPr = child.find(qn("w:pPr"))
            if pPr is not None:
                pStyle = pPr.find(qn("w:pStyle"))
                if pStyle is not None:
                    style_name = pStyle.get(qn("w:val"), "")

            level = _heading_level(style_name)
            display_number = compute_display_number(
                child, style_name, style_numbering, numbering_counters, qn
            )
            raw_lines.append(full_text)
            page_map[line_idx] = 1

            paragraphs.append({
                "text": full_text,
                "display_number": display_number,
                "style": style_name,
                "level": level,
                "line_index": line_idx,
            })
            body_order.append(("para", line_idx))
            line_idx += 1

        elif tag == "tbl":
            # 通过 python-docx Table 对象解析表格
            from docx.table import Table as DocxTable
            tbl_obj = DocxTable(child, doc)
            headers = []
            rows = []
            for row_i, row in enumerate(tbl_obj.rows):
                cells = [cell.text.strip() for cell in row.cells]
                if row_i == 0:
                    headers = cells
                else:
                    rows.append(cells)

            tables.append({
                "index": table_idx,
                "headers": headers,
                "rows": rows,
            })
            body_order.append(("table", table_idx))
            table_idx += 1

    # ---- 识别章节 ----
    sections = _identify_sections(paragraphs)

    # 估算页数（约 2000 字/页）
    raw_text = "\n".join(raw_lines)
    total_pages = max(1, len(raw_text) // 2000)

    return {
        "raw_text": raw_text,
        "total_pages": total_pages,
        "page_map": page_map,
        "tables": tables,
        "paragraphs": paragraphs,
        "sections": sections,
        "body_order": body_order,
    }


def parse_docx_bytes(docx_bytes: bytes, filename: str = "upload.docx") -> dict:
    """从字节流解析 Word 文档"""
    import tempfile

    with tempfile.NamedTemporaryFile(suffix=".docx", delete=False) as tmp:
        tmp.write(docx_bytes)
        tmp_path = tmp.name

    try:
        return parse_docx(tmp_path)
    finally:
        os.unlink(tmp_path)


def _heading_level(style_name: str) -> int:
    """从段落样式名推断标题层级，0 表示正文"""
    if not style_name:
        return 0

    # 标准样式: Heading 1, Heading 2, Heading2, ...
    if style_name.startswith("Heading"):
        try:
            suffix = style_name[len("Heading"):].strip()
            level = int(suffix)
            return min(level, 5)
        except (ValueError, IndexError):
            pass

    # 中文样式名: 标题 1, 标题 2, 标题2, ...
    if "标题" in style_name:
        try:
            suffix = style_name.split("标题")[-1].strip()
            level = int(suffix)
            return min(level, 5)
        except (ValueError, IndexError):
            pass

    # XBRL 基金报告样式: XBRLTitle1, XBRLTitle2, ...
    if "XBRLTitle" in style_name:
        try:
            level = int(style_name.replace("XBRLTitle", ""))
            return min(level, 5)
        except (ValueError, IndexError):
            pass

    # 常见自定义样式
    heading_keywords = ["标题", "Heading", "heading", "Title", "title"]
    if any(kw in style_name for kw in heading_keywords):
        return 1

    return 0


def _identify_sections(paragraphs: list[dict]) -> list[dict]:
    """从段落列表中识别章节结构"""
    sections = []
    for para in paragraphs:
        level = para.get("level", 0)
        if level > 0:
            title = para["text"]
            display_number = para.get("display_number", "")
            if display_number:
                title = f"{display_number} {title}".strip()
            sections.append({
                "id": f"sec{len(sections) + 1}",
                "title": title,
                "level": level,
                "line_index": para["line_index"],
            })

    # 如果没有识别到标题，将全文视为单章节
    if not sections and paragraphs:
        sections.append({
            "id": "sec1",
            "title": "全文",
            "level": 1,
            "line_index": 0,
        })

    # 建立父子关系
    parent_stack = []
    for sec in sections:
        while parent_stack and parent_stack[-1]["level"] >= sec["level"]:
            parent_stack.pop()
        if parent_stack:
            sec["parent_id"] = parent_stack[-1]["id"]
        else:
            sec["parent_id"] = None
        parent_stack.append(sec)

    return sections


def detect_file_type(file_path: str) -> str:
    """
    检测文件类型

    Returns:
        "pdf" | "docx" | "unknown"
    """
    ext = Path(file_path).suffix.lower()
    if ext == ".pdf":
        return "pdf"
    if ext in (".docx", ".doc"):
        return "docx"
    return "unknown"


def detect_file_type_from_bytes(content: bytes, filename: str = "") -> str:
    """
    从字节流和文件名检测文件类型

    魔术字节:
      - PDF: %PDF-
      - DOCX (ZIP): PK (0x504B)
    """
    if filename:
        ext = Path(filename).suffix.lower()
        if ext == ".pdf":
            return "pdf"
        if ext in (".docx", ".doc"):
            return "docx"

    # 魔术字节检测
    if content[:5] == b"%PDF-":
        return "pdf"
    if content[:2] == b"PK":
        # ZIP 格式，可能是 docx
        return "docx"

    return "unknown"
