"""统一配置入口 — ConfigLoader

启动时一次性加载规则表，构建倒排索引、归一化映射、规则去重。
"""

from pathlib import Path
from typing import Optional

from .models import ReportType
from .fund_registry import FundRegistry
from .naming_rules import NamingRules
from .extraction_rules import ExtractionRules
from .reconciliation_rules import ReconciliationRules


class ConfigLoader:
    def __init__(self, config_dir: Path):
        self.config_dir = Path(config_dir)
        self._fund_registry: Optional[FundRegistry] = None
        self._naming_rules: Optional[NamingRules] = None
        self._extraction_rules: Optional[ExtractionRules] = None
        self._reconciliation_rules: Optional[ReconciliationRules] = None
        self._loaded = False

    # ---- 加载 ----

    def load_all(self) -> None:
        """启动时一次性加载全部规则"""
        self._fund_registry = FundRegistry(self.config_dir)
        self._fund_registry.load()

        self._naming_rules = NamingRules(self.config_dir)
        self._naming_rules.load()

        self._extraction_rules = ExtractionRules(self.config_dir)
        self._extraction_rules.load()

        self._reconciliation_rules = ReconciliationRules(self.config_dir)
        self._reconciliation_rules.load()

        self._loaded = True

    def reload(self) -> None:
        """规则热加载（不重启进程）"""
        self._loaded = False
        self.load_all()

    # ---- MVP 接口 ----

    def get_fund_registry(self) -> FundRegistry:
        self._ensure_loaded()
        return self._fund_registry  # type: ignore[return-value]

    def get_naming_rules(self, report_type: str | ReportType) -> NamingRules:
        self._ensure_loaded()
        return self._naming_rules  # type: ignore[return-value]

    def get_extraction_rules(self) -> ExtractionRules:
        self._ensure_loaded()
        return self._extraction_rules  # type: ignore[return-value]

    def get_reconciliation_rules(self) -> ReconciliationRules:
        self._ensure_loaded()
        return self._reconciliation_rules  # type: ignore[return-value]

    def _ensure_loaded(self) -> None:
        if not self._loaded:
            raise RuntimeError("ConfigLoader not loaded — call load_all() first")
