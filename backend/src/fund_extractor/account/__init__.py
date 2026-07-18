"""账务数据提取 — 移植自源项目 app_web_v4.py 的 extract_account_data 体系。"""

from .rules import AccountRule  # noqa: F401
from .extractor import AccountExtractionResult, extract_account_data  # noqa: F401
