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


# ---- 模糊匹配关键词配置 ----
#
# 使用单一有序交替正则，更具体的模式排在前面，避免子串误匹配：
#   - "半年度报告/半年报" 必须排在 "年度报告/年报" 之前，否则 "半年度报告"
#     会被拆成 "年度报告" 并误识别为 annual。
# 当文件名同时命中多个关键词时，排在前面的模式优先命中，天然去重。
# 季度报告在命中后，会进一步尝试识别具体季度；无法识别时默认 q1。
FUZZY_REPORT_TYPE_RE = re.compile(
    r"半年度报告|半年报|中期报告|年度报告|年报|季度报告|季报",
    re.IGNORECASE,
)

FUZZY_REPORT_TYPE_MAP: dict[str, tuple[str, str, str | None]] = {
    "年度报告": ("annual", "年报", "12-31"),
    "年报": ("annual", "年报", "12-31"),
    "中期报告": ("semi", "半年报", "06-30"),
    "半年度报告": ("semi", "半年报", "06-30"),
    "半年报": ("semi", "半年报", "06-30"),
    "季度报告": ("quarterly", "季报", None),
    "季报": ("quarterly", "季报", None),
}

# 季度报告内部的具体季度识别规则（按优先级降序）
QUARTER_PATTERNS: list[tuple[re.Pattern, str, str]] = [
    (re.compile(r"q4|第4季度|四季度|4季度", re.IGNORECASE), "q4", "12-31"),
    (re.compile(r"q3|第3季度|三季度|3季度", re.IGNORECASE), "q3", "09-30"),
    (re.compile(r"q2|第2季度|二季度|2季度", re.IGNORECASE), "q2", "06-30"),
    (re.compile(r"q1|第1季度|一季度|1季度", re.IGNORECASE), "q1", "03-31"),
]

_FUND_CODE_RE = re.compile(r"\d{4,8}")
_YEAR_RE = re.compile(r"(20\d{2})")


def _extract_fund_code(filename: str) -> str | None:
    """从文件名任意位置提取 4-8 位数字基金代码

    启发式规则：
    1. 优先选择 6 位数字（国内基金代码常见长度）。
    2. 多个候选时优先排除 20XX 年份。
    3. 无 6 位候选时选择最长的非年份候选。
    """
    matches = _FUND_CODE_RE.findall(filename)
    if not matches:
        return None

    # 按长度分组，优先 6 位（基金代码标准长度）
    six_digit = [m for m in matches if len(m) == 6]
    if six_digit:
        # 6 位中排除明显年份（20XX）的候选
        non_year_six = [m for m in six_digit if not (len(m) == 4 and m.startswith("20"))]
        return non_year_six[0] if non_year_six else six_digit[0]

    # 无 6 位候选时，优先最长且非 20XX 的匹配
    by_length = sorted(matches, key=len, reverse=True)
    non_year = [m for m in by_length if not (len(m) == 4 and m.startswith("20"))]
    if non_year:
        return non_year[0]
    return matches[0]


def _extract_year(filename: str) -> str:
    """从文件名任意位置提取 20XX 年份，缺失则使用当前年"""
    m = _YEAR_RE.search(filename)
    return m.group(1) if m else str(datetime.now().year)


def _resolve_report_type_by_keyword(filename: str) -> tuple[str, str, str] | None:
    """
    根据关键词模糊匹配报告类型。

    返回 (report_type, label, period_end_month_day) 或 None。
    交替正则按"更具体优先"排序：半年度报告 > 年度报告 > 季度报告。
    对于季度报告，尝试进一步识别具体季度，未识别则默认 q1。
    """
    m = FUZZY_REPORT_TYPE_RE.search(filename)
    if not m:
        return None

    matched = m.group(0)
    rtype, label, md = FUZZY_REPORT_TYPE_MAP[matched]

    if rtype == "quarterly":
        for qp, qr, qmd in QUARTER_PATTERNS:
            if qp.search(filename):
                return qr, REPORT_TYPE_LABELS.get(qr, qr), qmd
        # 无法识别具体季度时默认一季度
        return "q1", REPORT_TYPE_LABELS.get("q1", "一季报"), "03-31"

    assert md is not None  # annual/semi 分支 md 必为字符串
    return rtype, label, md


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

        filename = filename.strip()

        # 1. 先尝试严格正则（向后兼容）
        m = FILENAME_PATTERN.match(filename)
        if m:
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

        # 2. 严格匹配失败，使用关键词模糊匹配
        resolved = _resolve_report_type_by_keyword(filename)
        if not resolved:
            return {}

        rtype, label, md = resolved
        fund_code = _extract_fund_code(filename)
        year = _extract_year(filename)

        return {
            "fund_code": fund_code,
            "report_type": rtype,
            "report_type_label": label,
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
