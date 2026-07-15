"""正文数值提取器

从 Word 文档段落文本中提取所有可清洗为 Decimal 的数值，
并为每个数值生成一条 ExtractedField，项目名使用段落上下文前缀。
"""

import re

from ..cleaning.cleaner import DataCleaner
from ..ufa.address import ExtractedField
from ..ufa.mapper import build_ufa_key


# 匹配“有意义”的数值：百分比、千分位、小数、带单位、括号负数
# 避免把日期里的孤立年份/月份数字单独拆出来
_UNIT_SUFFIX = r"(?:[元份万千亿%％])"
_NUMERIC_PATTERN = re.compile(
    r"(?:\()?\d{1,3}(?:,\d{3})+(?:\.\d+)?(?:\s*" + _UNIT_SUFFIX + r")?(?:\))?"  # 千分位
    r"|(?:\()?\d+\.\d+(?:\s*" + _UNIT_SUFFIX + r")?(?:\))?"                      # 小数
    r"|(?:\()?\d+(?:\s*[％%])(?:\))?"                                             # 整数百分比
    r"|(?:\()?\d+(?:\s*[元份万千亿])(?:\))?"                                      # 整数带单位
    r"|(?:\()\d+(?:\.\d+)?(?:\))"                                                 # 括号负数（无单位）
)

# 从数值文本左侧提取一小段上下文作为项目名前缀
_PREVIEW_LEN = 30


class ParagraphNumericExtractor:
    """扫描文档段落，提取数值并构建 UFA 字段。"""

    def __init__(self, cleaner: DataCleaner | None = None):
        self.cleaner = cleaner or DataCleaner()

    def extract(
        self,
        paragraphs: list[str],
        table_index: int = -1,
    ) -> list[ExtractedField]:
        """从段落列表中提取数值字段。

        Args:
            paragraphs: 段落纯文本列表。
            table_index: 用于标记来源的虚拟表索引，正文使用 -1。

        Returns:
            ExtractedField 列表。
        """
        fields: list[ExtractedField] = []
        for para_idx, text in enumerate(paragraphs):
            text = text.strip()
            if not text:
                continue

            for num_idx, match in enumerate(_NUMERIC_PATTERN.finditer(text)):
                raw = match.group(0)
                numeric = self.cleaner.clean(raw)
                if numeric is None:
                    continue

                # 项目名：段落序号 + 上下文前缀
                start = max(0, match.start() - _PREVIEW_LEN)
                prefix = text[start:match.start()].strip()
                prefix = re.sub(r"\s+", " ", prefix)
                if len(prefix) > _PREVIEW_LEN:
                    prefix = "…" + prefix[-_PREVIEW_LEN:]
                item = f"段落{para_idx + 1}_{prefix}" if prefix else f"段落{para_idx + 1}"
                period = f"数值{num_idx + 1}"
                ufa = build_ufa_key("正文", item, period)

                fields.append(ExtractedField(
                    table_name="正文",
                    item=item,
                    period=period,
                    raw_value=raw,
                    numeric_value=numeric,
                    ufa=ufa,
                    source_table_index=table_index,
                    source_row=para_idx,
                    source_col=num_idx,
                ))

        return fields
