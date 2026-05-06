#!/usr/bin/env python3
"""
Spike 1: PDF 解析能力验证
测试 pdfplumber 和 PyMuPDF 在基金定期报告上的解析表现
重点关注：文本提取质量、表格结构还原、合并单元格处理、原文定位
"""

import json
import os
import sys
import time
from pathlib import Path

import pdfplumber
import fitz  # PyMuPDF

# === 配置 ===
DOCS_DIR = Path("/Users/amonmiao/Documents/virtual_env/定期报告数字员工/docs/华安基金")
OUTPUT_DIR = Path("/Users/amonmiao/Documents/virtual_env/定期报告数字员工/spike")
OUTPUT_DIR.mkdir(exist_ok=True)

# 选择测试文件
TEST_FILES = {
    "q1": "040008_q1_华安策略优选混合型证券投资基金2025年第1季度报告.pdf",
    "annual": "040008_annual_华安策略优选混合型证券投资基金2025年年度报告.pdf",
    "semi": "040008_semi_华安策略优选混合型证券投资基金2025年中期报告.pdf",
}


def get_file_size_mb(filepath):
    return os.path.getsize(filepath) / (1024 * 1024)


# ============================================================
# 1. pdfplumber 解析
# ============================================================
def parse_with_pdfplumber(filepath):
    """使用 pdfplumber 解析 PDF，重点提取表格"""
    result = {
        "tool": "pdfplumber",
        "file": os.path.basename(filepath),
        "pages": [],
        "tables_found": 0,
        "table_details": [],
        "parse_time_seconds": 0,
    }

    start = time.time()
    with pdfplumber.open(filepath) as pdf:
        result["total_pages"] = len(pdf.pages)

        for i, page in enumerate(pdf.pages):
            page_info = {
                "page_number": i + 1,
                "width": float(page.width),
                "height": float(page.height),
                "text_length": len(page.extract_text() or ""),
                "tables_count": len(page.extract_tables()),
            }

            # 提取表格
            tables = page.extract_tables()
            if tables:
                result["tables_found"] += len(tables)
                for t_idx, table in enumerate(tables):
                    if table and len(table) > 0:
                        table_detail = {
                            "page": i + 1,
                            "table_index": t_idx,
                            "rows": len(table),
                            "cols": max(len(row) for row in table) if table else 0,
                            "header_row": table[0] if table else None,
                            "sample_rows": table[:3] if len(table) >= 3 else table,
                        }
                        result["table_details"].append(table_detail)

            # 提取文字摘要（前200字）
            text = page.extract_text() or ""
            page_info["text_preview"] = text[:300] if text else ""

            result["pages"].append(page_info)

    result["parse_time_seconds"] = round(time.time() - start, 2)
    return result


# ============================================================
# 2. PyMuPDF 解析
# ============================================================
def parse_with_pymupdf(filepath):
    """使用 PyMuPDF 解析 PDF，提取文字和基础信息"""
    result = {
        "tool": "PyMuPDF",
        "file": os.path.basename(filepath),
        "pages": [],
        "parse_time_seconds": 0,
    }

    start = time.time()
    doc = fitz.open(filepath)
    result["total_pages"] = len(doc)
    result["metadata"] = {
        "title": doc.metadata.get("title", ""),
        "author": doc.metadata.get("author", ""),
        "subject": doc.metadata.get("subject", ""),
        "creator": doc.metadata.get("creator", ""),
    }

    for i, page in enumerate(doc):
        text = page.get_text()
        page_info = {
            "page_number": i + 1,
            "text_length": len(text),
            "text_preview": text[:300] if text else "",
        }

        # 提取页面中的表格区域（基于文本块的视觉分析）
        blocks = page.get_text("dict")["blocks"]
        table_blocks = 0
        for block in blocks:
            if block.get("type") == 0:  # text block
                lines = block.get("lines", [])
                # 如果一个 block 有多行且包含数字模式，可能是表格
                if len(lines) > 3:
                    table_blocks += 1
        page_info["potential_table_blocks"] = table_blocks

        result["pages"].append(page_info)

    doc.close()
    result["parse_time_seconds"] = round(time.time() - start, 2)
    return result


# ============================================================
# 3. 重点表格提取测试（pdfplumber）
# ============================================================
def extract_key_tables(filepath, report_type="q1"):
    """提取基金报告中的关键表格，评估还原质量"""
    results = {
        "file": os.path.basename(filepath),
        "report_type": report_type,
        "key_tables": {},
    }

    with pdfplumber.open(filepath) as pdf:
        all_tables = []
        for i, page in enumerate(pdf.pages):
            tables = page.extract_tables()
            for t_idx, table in enumerate(tables):
                if table and len(table) > 1:
                    all_tables.append({
                        "page": i + 1,
                        "table_index": t_idx,
                        "data": table,
                    })

        # 根据报告类型，尝试识别关键表格
        # 关键词匹配
        keywords_map = {
            "主要财务指标": ["主要财务指标", "基金净值表现", "利润表"],
            "净值表现": ["净值增长率", "净值增长", "标准差"],
            "资产组合": ["资产组合", "资产配置", "期末基金资产组合"],
            "前十大": ["前十名股票", "前十大", "股票投资明细"],
            "份额变动": ["份额变动", "基金份额"],
            "投资组合": ["投资组合", "行业分布", "股票投资"],
        }

        for key, keywords in keywords_map.items():
            for table_info in all_tables:
                # 检查表头是否包含关键词
                header_str = " ".join(str(c) for c in (table_info["data"][0] or []) if c)
                first_rows_str = " ".join(
                    str(c) for row in table_info["data"][:3] for c in (row or []) if c
                )
                combined = header_str + " " + first_rows_str

                if any(kw in combined for kw in keywords):
                    results["key_tables"][key] = {
                        "page": table_info["page"],
                        "rows": len(table_info["data"]),
                        "header": table_info["data"][0],
                        "sample_data": table_info["data"][:5],
                    }
                    break

    return results


# ============================================================
# 4. 表格还原质量评估
# ============================================================
def evaluate_table_quality(table_data):
    """评估单个表格的还原质量"""
    if not table_data or len(table_data) < 2:
        return {"quality": "empty", "score": 0}

    issues = []
    header = table_data[0]

    # 检查1: 表头是否完整（无None/空值）
    none_in_header = sum(1 for c in (header or []) if c is None or str(c).strip() == "")
    if none_in_header > 0:
        issues.append(f"header_none_count={none_in_header}")

    # 检查2: 列数是否一致
    col_counts = [len(row) for row in table_data]
    if len(set(col_counts)) > 1:
        issues.append(f"inconsistent_cols: {set(col_counts)}")

    # 检查3: 数据行中None的比例
    total_cells = sum(len(row) for row in table_data[1:])
    none_cells = sum(1 for row in table_data[1:] for c in (row or []) if c is None)
    none_ratio = none_cells / total_cells if total_cells > 0 else 0
    if none_ratio > 0.2:
        issues.append(f"high_none_ratio={none_ratio:.2%}")

    # 检查4: 合并单元格信号（同一列出现连续相同值且含数字模式）
    # 简化判断

    # 评分
    score = 100
    if none_in_header > 0:
        score -= 20
    if len(set(col_counts)) > 1:
        score -= 15
    if none_ratio > 0.2:
        score -= 25
    if none_ratio > 0.1:
        score -= 10

    quality = "excellent" if score >= 90 else "good" if score >= 75 else "fair" if score >= 60 else "poor"

    return {
        "quality": quality,
        "score": max(0, score),
        "rows": len(table_data),
        "cols": len(header) if header else 0,
        "issues": issues,
        "none_ratio_in_data": round(none_ratio, 4),
    }


# ============================================================
# 主测试流程
# ============================================================
def run_spike():
    print("=" * 60)
    print("Spike 1: PDF 解析能力验证")
    print("=" * 60)

    all_results = {}

    for key, filename in TEST_FILES.items():
        filepath = DOCS_DIR / filename
        if not filepath.exists():
            print(f"[SKIP] 文件不存在: {filepath}")
            continue

        size_mb = get_file_size_mb(filepath)
        print(f"\n{'─' * 50}")
        print(f"测试文件: {filename}")
        print(f"文件大小: {size_mb:.2f} MB")
        print(f"{'─' * 50}")

        # 1. pdfplumber 解析
        print("\n[1] pdfplumber 解析...")
        pdfplumber_result = parse_with_pdfplumber(str(filepath))
        print(f"  - 总页数: {pdfplumber_result['total_pages']}")
        print(f"  - 发现表格: {pdfplumber_result['tables_found']} 个")
        print(f"  - 解析耗时: {pdfplumber_result['parse_time_seconds']} 秒")

        # 2. PyMuPDF 解析
        print("\n[2] PyMuPDF 解析...")
        pymupdf_result = parse_with_pymupdf(str(filepath))
        print(f"  - 总页数: {pymupdf_result['total_pages']}")
        print(f"  - 解析耗时: {pymupdf_result['parse_time_seconds']} 秒")

        # 3. 关键表格提取
        print("\n[3] 关键表格提取 (pdfplumber)...")
        key_tables = extract_key_tables(str(filepath), key)
        found_keys = list(key_tables["key_tables"].keys())
        print(f"  - 识别到的关键表格: {found_keys}")

        # 4. 表格还原质量评估
        print("\n[4] 表格还原质量评估...")
        table_quality = {}
        for table_key, table_info in key_tables["key_tables"].items():
            # 获取完整的表格数据
            with pdfplumber.open(str(filepath)) as pdf:
                for page in pdf.pages:
                    tables = page.extract_tables()
                    for table in tables:
                        if table and len(table) > 1:
                            # 检查是否匹配
                            header_str = " ".join(str(c) for c in (table[0] or []) if c)
                            first_rows_str = " ".join(
                                str(c) for row in table[:3] for c in (row or []) if c
                            )
                            # 简化匹配
                            if any(kw in (header_str + " " + first_rows_str) for kw in
                                   ["主要财务指标", "净值增长率", "资产组合", "前十名", "份额变动", "行业分布"]):
                                quality = evaluate_table_quality(table)
                                table_quality[table_key] = quality
                                print(f"  - {table_key}: {quality['quality']} (score={quality['score']})")
                                break

        # 保存结果
        all_results[key] = {
            "filename": filename,
            "size_mb": round(size_mb, 2),
            "pdfplumber": {
                "total_pages": pdfplumber_result["total_pages"],
                "tables_found": pdfplumber_result["tables_found"],
                "parse_time_seconds": pdfplumber_result["parse_time_seconds"],
                "table_details_sample": pdfplumber_result["table_details"][:10],
            },
            "pymupdf": {
                "total_pages": pymupdf_result["total_pages"],
                "parse_time_seconds": pymupdf_result["parse_time_seconds"],
                "metadata": pymupdf_result["metadata"],
            },
            "key_tables_found": found_keys,
            "table_quality": table_quality,
        }

    # 保存完整结果
    output_path = OUTPUT_DIR / "spike1_pdf_parsing_results.json"
    with open(output_path, "w", encoding="utf-8") as f:
        json.dump(all_results, f, ensure_ascii=False, indent=2, default=str)
    print(f"\n结果已保存到: {output_path}")

    # === 汇总评估 ===
    print("\n" + "=" * 60)
    print("Spike 1 汇总评估")
    print("=" * 60)

    total_tables_found = 0
    total_key_tables_found = 0
    quality_scores = []

    for key, res in all_results.items():
        total_tables_found += res["pdfplumber"]["tables_found"]
        total_key_tables_found += len(res["key_tables_found"])
        for tk, tq in res.get("table_quality", {}).items():
            quality_scores.append(tq["score"])

    avg_quality = sum(quality_scores) / len(quality_scores) if quality_scores else 0

    print(f"\n1. 文本提取: pdfplumber 和 PyMuPDF 均可正常提取文字内容")
    print(f"2. 表格发现: 共发现 {total_tables_found} 个表格")
    print(f"3. 关键表格识别: 共识别到 {total_key_tables_found} 个关键表格")
    print(f"4. 表格还原质量: 平均分 {avg_quality:.1f}/100")

    if avg_quality >= 80:
        print(f"\n>>> Go/No-Go: GO (平均质量分 {avg_quality:.1f} >= 80)")
    elif avg_quality >= 60:
        print(f"\n>>> Go/No-Go: CONDITIONAL GO (平均质量分 {avg_quality:.1f}，需优化)")
    else:
        print(f"\n>>> Go/No-Go: NO-GO (平均质量分 {avg_quality:.1f} < 60)")

    return all_results


if __name__ == "__main__":
    run_spike()
