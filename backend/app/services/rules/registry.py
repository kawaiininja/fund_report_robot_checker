from typing import Callable, Dict, List, Optional, Set

from app.services.rule_models import IssueCandidate, RuleContext

RuleFunction = Callable[[RuleContext], List[IssueCandidate]]


class RuleRegistry:
    def __init__(self):
        self.rules: Dict[str, RuleFunction] = {}
        self.categories: Dict[str, List[RuleFunction]] = {
            "basic": [],
            "disclosure": [],
            "financial_statement": [],
            "extracted_data": [],
            "fund_type": [],
            "general": [],
            "equity": [],
            "bond": [],
            "index": [],
            "money_market": [],
            "qdii": [],
            "quarterly": [],
            "annual": [],
            "holder": [],
            "cross_period": [],
        }
        self.rule_codes: Dict[str, Set[str]] = {}  # func_name -> codes
        self.rule_categories: Dict[str, str] = {}  # func_name -> category

    def register(self, category: str, codes: Optional[List[str]] = None, priority: str = ""):
        def decorator(func: RuleFunction):
            rule_name = func.__name__
            if rule_name in self.rules:
                return func
            self.rules[rule_name] = func
            self.rule_categories[rule_name] = category
            if codes:
                self.rule_codes[rule_name] = set(codes)
            if category in self.categories:
                self.categories[category].append(func)
            else:
                self.categories[category] = [func]
            return func

        return decorator

    def get_all_rules(self) -> List[RuleFunction]:
        return list(self.rules.values())

    def get_rules_by_category(self, category: str) -> List[RuleFunction]:
        return self.categories.get(category, [])

    def filter_rules(
        self,
        *,
        categories: Optional[List[str]] = None,
        disabled_codes: Optional[Set[str]] = None,
    ) -> List[RuleFunction]:
        disabled = disabled_codes or set()
        out: List[RuleFunction] = []
        for name, fn in self.rules.items():
            cat = self.rule_categories.get(name, "")
            if categories and cat not in categories:
                continue
            codes = self.rule_codes.get(name, set())
            if codes and codes.intersection(disabled):
                continue
            out.append(fn)
        return out


registry = RuleRegistry()
register_rule = registry.register
