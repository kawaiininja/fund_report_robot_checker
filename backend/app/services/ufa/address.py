"""UFA 四段式地址模型 — re-export from fund_extractor (single source of truth).

AGENTS.md §四: [报告前缀:] <表名> [_份额] _ <项目> _ <期间>
"""

# Re-export from fund_extractor to eliminate duplicate type definitions.
# All consumers of `from app.services.ufa.address import ExtractedField`
# now get the same class object as fund_extractor.ufa.address.ExtractedField.
from fund_extractor.ufa.address import ExtractedField, UFA  # noqa: F401
