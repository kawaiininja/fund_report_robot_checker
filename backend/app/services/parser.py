"""
PDF 解析封装 — Stage 0
支持 pdfplumber（本地）和 Azure Document Intelligence（云服务）
"""

import os
from pathlib import Path


def parse_pdf(file_path: str) -> dict:
    """
    解析 PDF 文件，返回原始文本 + 页码映射

    Returns:
        {
            "raw_text": str,          # 全文文本（按行分割）
            "total_pages": int,
            "page_map": dict,         # {行号: 页码}
            "tables": list[dict],     # 提取的表格
        }
    """
    if not os.path.exists(file_path):
        raise FileNotFoundError(f"PDF 文件不存在: {file_path}")

    try:
        import pdfplumber
    except ImportError:
        raise ImportError("请安装 pdfplumber: pip install pdfplumber")

    raw_lines = []
    page_map = {}
    tables = []
    line_idx = 0

    with pdfplumber.open(file_path) as pdf:
        for page_num, page in enumerate(pdf.pages, start=1):
            # 提取文本
            text = page.extract_text() or ""
            for line in text.split("\n"):
                raw_lines.append(line)
                page_map[line_idx] = page_num
                line_idx += 1

            # 提取表格
            page_tables = page.extract_tables()
            for table in page_tables:
                if table:
                    tables.append({
                        "page": page_num,
                        "headers": table[0] if table else [],
                        "rows": table[1:] if len(table) > 1 else [],
                    })

    return {
        "raw_text": "\n".join(raw_lines),
        "total_pages": len(pdf.pages),
        "page_map": page_map,
        "tables": tables,
    }


def parse_pdf_bytes(pdf_bytes: bytes, filename: str = "upload.pdf") -> dict:
    """从字节流解析 PDF"""
    import tempfile

    with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as tmp:
        tmp.write(pdf_bytes)
        tmp_path = tmp.name

    try:
        return parse_pdf(tmp_path)
    finally:
        os.unlink(tmp_path)
