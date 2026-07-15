"""UFAStore — re-export from fund_extractor (single source of truth).

The app-side copy was outdated (missing PREFIX_MAP, _norm, enhanced formula_alias).
All consumers now get the same UFAStore class as fund_extractor.ufa.store.UFAStore.
"""

from fund_extractor.ufa.store import UFAStore  # noqa: F401
