"""关键词 AND 匹配引擎

使用 ConfigLoader 提供的倒排索引快速筛选候选规则，
然后精确验证关键词全部命中。
"""

from .table_namer import NamedTable
from ..config.naming_rules import NamingRules
from ..config.models import NamingRule


class KeywordMatcher:
    """关键词全包含（AND）匹配器"""

    def __init__(self, naming_rules: NamingRules):
        self.rules = naming_rules

    def match(self, report_type: str, text_blob: str) -> list[tuple[NamingRule, float]]:
        """返回全部关键词命中的规则列表，按得分降序"""
        candidates = self.rules.get_candidates(report_type, text_blob)
        return [(rule, score) for rule, score in candidates if score >= 1.0]

    def match_best(self, report_type: str, text_blob: str) -> NamingRule | None:
        """返回得分最高（第一个 100% 命中）的规则"""
        hits = self.match(report_type, text_blob)
        return hits[0][0] if hits else None
