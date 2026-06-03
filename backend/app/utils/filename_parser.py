"""文件名解析与文档分类工具

从基金报告文件名中提取结构化信息（基金代码、报告类型、期末日期等），
并提供基金类型到目录名的映射。

文件名约定：{基金代码}_{报告类型}_{其余信息}.pdf/.docx
示例：040008_annual_2025.pdf → fund_code=040008, report_type=annual, year=2025
"""

import re
from datetime import datetime


# ---- 文件名正则 ----

FILENAME_PATTERN = re.compile(
    r"^(?P<code>\d{4,8})_(?P<rtype>annual|semi|q[1-4])_(?P<rest>.*?)\.(pdf|docx)$",
    re.IGNORECASE,
)


# ---- 报告类型映射 ----

# 报告类型 → 期末日期（月-日）
REPORT_TYPE_PERIOD_END: dict[str, str] = {
    "annual": "12-31",
    "semi": "06-30",
    "q1": "03-31",
    "q2": "06-30",
    "q3": "09-30",
    "q4": "12-31",
}

# 报告类型 → 中文标签
REPORT_TYPE_LABELS: dict[str, str] = {
    "annual": "年报",
    "semi": "半年报",
    "q1": "一季报",
    "q2": "二季报",
    "q3": "三季报",
    "q4": "四季报",
}


# ---- 基金类型 → 目录名映射 ----

FUND_TYPE_FOLDER_MAP: dict[str, str] = {
    "混合型": "混合型",
    "债券型": "债券型",
    "货币型": "货币型",
    "ETF指数型": "指数型",
    "指数型": "指数型",
    "主动权益": "主动权益",
    "被动指数": "被动指数",
    "QDII": "QDII",
    "FOF": "FOF",
}


def fund_type_to_folder(fund_type: str | None) -> str:
    """将基金类型映射为目标目录子文件夹名"""
    if not fund_type or not str(fund_type).strip():
        return "未分类"
    return FUND_TYPE_FOLDER_MAP.get(fund_type.strip(), fund_type.strip())


class DocumentClassifier:
    """文档分类器：根据文件名/内容将文档分拣归类"""

    @staticmethod
    def classify_by_filename(filename: str) -> dict:
        """
        从文件名推断文档分类信息

        Args:
            filename: 文件名，如 "040008_annual_2025.pdf"

        Returns:
            分类信息字典，解析失败返回空字典:
            {
                "fund_code": str | None,       # 基金代码，如 "040008"
                "report_type": str | None,     # annual/semi/q1-q4
                "report_type_label": str | None, # 年报/半年报/一季报...
                "period_end": str | None,      # YYYY-MM-DD
                "year": str | None,            # YYYY
            }
        """
        if not filename:
            return {}

        m = FILENAME_PATTERN.match(filename.strip())
        if not m:
            return {}

        rtype = m.group("rtype").lower()
        rest = m.group("rest")
        year_match = re.search(r"(20\d{2})", rest)
        year = year_match.group(1) if year_match else str(datetime.now().year)
        md = REPORT_TYPE_PERIOD_END.get(rtype, "12-31")

        return {
            "fund_code": m.group("code"),
            "report_type": rtype,
            "report_type_label": REPORT_TYPE_LABELS.get(rtype, rtype),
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


def extract_html_section(content_html: str, section_id: str) -> str:
    """从完整的 content_html 中精准截取指定 section_id 的 <div> 标签包裹的内容"""
    if not content_html or not section_id:
        return content_html

    start_idx = content_html.find(f'data-node-id="{section_id}"')
    if start_idx == -1:
        start_idx = content_html.find(f"data-node-id='{section_id}'")
        
    if start_idx != -1:
        div_start = content_html.rfind('<div', 0, start_idx)
        if div_start != -1:
            idx = div_start + 4
            open_divs = 1
            while open_divs > 0:
                next_open = content_html.find('<div', idx)
                next_close = content_html.find('</div>', idx)
                
                if next_close == -1:
                    idx = len(content_html)
                    break
                    
                if next_open != -1 and next_open < next_close:
                    open_divs += 1
                    idx = next_open + 4
                else:
                    open_divs -= 1
                    idx = next_close + 6
            
            return content_html[div_start:idx]
    
    return ""
