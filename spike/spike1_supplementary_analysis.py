#!/usr/bin/env python3
"""
Spike 1 补充: 文本提取 + 表格识别深度分析
用 PyMuPDF 提取全文，分析文本质量，并用 pdfplumber 对特定表格做精细提取
"""

import json
import os
import re
from pathlib import Path

import pdfplumber
import fitz

DOCS_DIR = Path("/Users/amonmiao/Documents/virtual_env/定期报告数字员工/docs/华安基金")
OUTPUT_DIR = Path("/Users/amonmiao/Documents/virtual_env/定期报告数字员工/spike")

Q1_FILE = DOCS_DIR / "040008_q1_华安策略优选混合型证券投资基金2025年第1季度报告.pdf"
ANNUAL_FILE = DOCS_DIR / "040008_annual_华安策略优选混合型证券投资基金2025年年度报告.pdf"


def extract_full_text_pymupdf(filepath, max_pages=None):
    """用 PyMuPDF 提取全文，按页保留"""
    doc = fitz.open(filepath)
    pages = []
    for i, page in enumerate(doc):
        if max_pages and i >= max_pages:
            break
        text = page.get_text()
        pages.append({
            "page_number": i + 1,
            "text": text,
            "text_length": len(text),
        })
    doc.close()
    return pages


def extract_table_with_settings(filepath, page_num, table_settings=None):
    """用 pdfplumber 提取指定页面的表格，支持自定义设置"""
    if table_settings is None:
        table_settings = {
            "vertical_strategy": "text",
            "horizontal_strategy": "text",
        }

    with pdfplumber.open(filepath) as pdf:
        page = pdf.pages[page_num - 1]
        tables = page.extract_tables(table_settings)
        return tables


def analyze_text_quality(pages):
    """分析提取文本的质量"""
    total_chars = sum(p["text_length"] for p in pages)
    total_text = "\n".join(p["text"] for p in pages)

    # 检查关键信息是否存在
    checks = {
        "基金代码": bool(re.search(r'040008', total_text)),
        "基金名称": bool(re.search(r'华安策略优选', total_text)),
        "报告期间": bool(re.search(r'2025年.*第.*季度', total_text)),
        "净值数据": bool(re.search(r'净值增长|单位净值|累计净值', total_text)),
        "份额数据": bool(re.search(r'份额|申购|赎回', total_text)),
        "资产配置": bool(re.search(r'资产组合|资产配置|股票投资', total_text)),
        "前十大持仓": bool(re.search(r'前十大|前十名|重仓股', total_text)),
        "管理人": bool(re.search(r'基金管理人', total_text)),
        "托管人": bool(re.search(r'基金托管人', total_text)),
        "基金经理": bool(re.search(r'基金经理', total_text)),
    }

    # 提取关键数值样本
    nav_patterns = re.findall(r'单位净值[：:\s]*(\d+\.\d+)', total_text)
    ratio_patterns = re.findall(r'(\d+\.\d+)%', total_text)

    return {
        "total_pages": len(pages),
        "total_chars": total_chars,
        "avg_chars_per_page": round(total_chars / len(pages)) if pages else 0,
        "key_info_presence": checks,
        "presence_rate": f"{sum(checks.values())}/{len(checks)}",
        "nav_samples": nav_patterns[:5],
        "percentage_samples": ratio_patterns[:10],
    }


def detailed_table_analysis(filepath, report_type):
    """对特定页面做精细表格提取测试"""
    results = {}

    if report_type == "q1":
        # 季报关键页面
        focus_pages = {
            2: "基本信息表",
            3: "主要财务指标/净值表现",
            4: "净值表现续",
            5: "投资组合/资产配置",
            6: "前十大重仓股",
            7: "份额变动",
        }
    elif report_type == "annual":
        focus_pages = {
            3: "基本信息",
            4: "主要财务指标",
            8: "净值表现",
            15: "资产组合",
            18: "股票投资明细",
            25: "前十大重仓股",
            35: "份额变动",
        }
    else:
        focus_pages = {}

    for page_num, desc in focus_pages.items():
        try:
            # 尝试两种策略
            strategies = {
                "default": {},
                "text_strategy": {
                    "vertical_strategy": "text",
                    "horizontal_strategy": "text",
                    "snap_tolerance": 5,
                },
                "line_strategy": {
                    "vertical_strategy": "lines",
                    "horizontal_strategy": "lines",
                    "snap_tolerance": 5,
                },
            }

            page_results = {}
            for strat_name, settings in strategies.items():
                tables = extract_table_with_settings(filepath, page_num, settings if settings else None)
                if tables:
                    # 评估最好的一张表
                    best_table = max(tables, key=lambda t: len(t) if t else 0)
                    none_count = sum(1 for row in (best_table or []) for c in (row or []) if c is None)
                    total_cells = sum(len(row) for row in (best_table or []))
                    none_ratio = none_count / total_cells if total_cells > 0 else 1

                    page_results[strat_name] = {
                        "tables_count": len(tables),
                        "best_table_rows": len(best_table) if best_table else 0,
                        "best_table_cols": max(len(row) for row in best_table) if best_table else 0,
                        "none_ratio": round(none_ratio, 3),
                        "header": best_table[0] if best_table and len(best_table) > 0 else None,
                        "sample_data": best_table[1:4] if best_table and len(best_table) > 1 else None,
                    }

            results[f"page_{page_num}_{desc}"] = page_results
        except Exception as e:
            results[f"page_{page_num}_{desc}"] = {"error": str(e)}

    return results


def run_analysis():
    print("=" * 60)
    print("Spike 1 补充: 文本提取 + 表格深度分析")
    print("=" * 60)

    # === 1. PyMuPDF 全文提取质量分析 ===
    print("\n[1] PyMuPDF 文本提取质量 (季报)")
    q1_pages = extract_full_text_pymupdf(Q1_FILE)
    q1_quality = analyze_text_quality(q1_pages)
    print(f"  总页数: {q1_quality['total_pages']}")
    print(f"  总字符: {q1_quality['total_chars']}")
    print(f"  关键信息检出: {q1_quality['presence_rate']}")
    for k, v in q1_quality['key_info_presence'].items():
        status = "✓" if v else "✗"
        print(f"    {status} {k}")

    print(f"\n  净值样本: {q1_quality['nav_samples']}")
    print(f"  百分比样本(前10): {q1_quality['percentage_samples']}")

    print("\n[1b] PyMuPDF 文本提取质量 (年报)")
    annual_pages = extract_full_text_pymupdf(ANNUAL_FILE, max_pages=20)
    annual_quality = analyze_text_quality(annual_pages)
    print(f"  前20页字符: {annual_quality['total_chars']}")
    print(f"  关键信息检出: {annual_quality['presence_rate']}")

    # === 2. 季报关键页面精细表格分析 ===
    print("\n[2] 季报关键页面表格精细提取")
    q1_table_detail = detailed_table_analysis(str(Q1_FILE), "q1")
    for page_key, strategies in q1_table_detail.items():
        if "error" in strategies:
            print(f"  {page_key}: ERROR - {strategies['error']}")
            continue
        print(f"\n  {page_key}:")
        for strat, info in strategies.items():
            print(f"    {strat}: {info.get('best_table_rows', 0)}行 x {info.get('best_table_cols', 0)}列, None率={info.get('none_ratio', 1)}")

    # === 3. 保存完整文本样本供 Spike 2 使用 ===
    print("\n[3] 保存全文文本供后续Spike使用")
    q1_full_text = "\n".join(p["text"] for p in q1_pages)

    # 保存季报全文
    with open(OUTPUT_DIR / "q1_full_text.txt", "w", encoding="utf-8") as f:
        f.write(q1_full_text)
    print(f"  季报全文已保存: {len(q1_full_text)} 字符")

    # 保存年报前20页全文
    annual_text = "\n".join(p["text"] for p in annual_pages)
    with open(OUTPUT_DIR / "annual_first20_text.txt", "w", encoding="utf-8") as f:
        f.write(annual_text)
    print(f"  年报前20页已保存: {len(annual_text)} 字符")

    # === 4. 提取特定关键表格的文本（用于LLM提取）===
    print("\n[4] 提取关键表格文本供LLM结构化提取")

    # 季报: 主要财务指标 (第3页)
    with pdfplumber.open(str(Q1_FILE)) as pdf:
        page3 = pdf.pages[2]
        page3_text = page3.extract_text() or ""
        with open(OUTPUT_DIR / "q1_page3_financial_indicators.txt", "w", encoding="utf-8") as f:
            f.write(page3_text)
        print(f"  季报第3页(主要财务指标): {len(page3_text)} 字符")

        # 季报: 前十大重仓股 (约第6页)
        page6 = pdf.pages[5]
        page6_text = page6.extract_text() or ""
        with open(OUTPUT_DIR / "q1_page6_top10_holdings.txt", "w", encoding="utf-8") as f:
            f.write(page6_text)
        print(f"  季报第6页(重仓股): {len(page6_text)} 字符")

        # 季报: 份额变动 (约第7页)
        page7 = pdf.pages[6]
        page7_text = page7.extract_text() or ""
        with open(OUTPUT_DIR / "q1_page7_share_changes.txt", "w", encoding="utf-8") as f:
            f.write(page7_text)
        print(f"  季报第7页(份额变动): {len(page7_text)} 字符")

    # 年报: 前20页中提取关键页
    with pdfplumber.open(str(ANNUAL_FILE)) as pdf:
        for pn in [4, 8, 15, 18]:
            if pn <= len(pdf.pages):
                page = pdf.pages[pn - 1]
                text = page.extract_text() or ""
                fname = f"annual_page{pn}.txt"
                with open(OUTPUT_DIR / fname, "w", encoding="utf-8") as f:
                    f.write(text)
                print(f"  年报第{pn}页: {len(text)} 字符")

    # === 5. 保存汇总分析结果 ===
    summary = {
        "q1_text_quality": q1_quality,
        "annual_text_quality": annual_quality,
        "q1_table_detail": q1_table_detail,
    }
    with open(OUTPUT_DIR / "spike1_supplementary_results.json", "w", encoding="utf-8") as f:
        json.dump(summary, f, ensure_ascii=False, indent=2, default=str)

    print("\n" + "=" * 60)
    print("Spike 1 补充结论")
    print("=" * 60)
    print(f"""
文本提取:
  - PyMuPDF 可稳定提取全文，关键信息检出率 {q1_quality['presence_rate']}
  - 文本质量足以支撑 LLM 结构化提取

表格解析:
  - pdfplumber 默认策略: 合并单元格导致大量 None，还原质量差
  - text 策略: 列对齐有改善，但仍有截断
  - line 策略: 取决于 PDF 是否有内嵌线条

推荐策略:
  1. 基础信息: PyMuPDF 全文提取 → LLM 结构化提取（无需精确表格还原）
  2. 复杂表格: pdfplumber text 策略 + LLM 辅助理解
  3. 精确数值: 规则引擎 + 位置匹配（不依赖表格还原）

关键发现:
  - 基金季报 PDF 中的"表格"实际多为文本排版，非结构化表格
  - 直接表格还原不可靠，需走"文本提取 → LLM理解"路径
  - 数值精度问题需要用规则引擎兜底
""")


if __name__ == "__main__":
    run_analysis()
