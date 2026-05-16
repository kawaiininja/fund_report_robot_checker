from typing import Callable, Dict, List, Any
from app.services.rule_models import RuleContext, IssueCandidate

RuleFunction = Callable[[RuleContext], List[IssueCandidate]]

class RuleRegistry:
    def __init__(self):
        self.rules: Dict[str, RuleFunction] = {}
        self.categories: Dict[str, List[RuleFunction]] = {
            "basic": [],
            "disclosure": [],
            "financial_statement": [],
            "extracted_data": [],
            "fund_type": []
        }

    def register(self, category: str):
        def decorator(func: RuleFunction):
            rule_name = func.__name__
            self.rules[rule_name] = func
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

registry = RuleRegistry()
register_rule = registry.register
