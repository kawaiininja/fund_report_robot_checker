"""集成工作台 URL 构造（HuaAnWork 深链）。"""

from urllib.parse import quote, urlparse

from ..core.config import settings


def build_workbench_url(report_id, issue_id=None):
    configured = settings.INTEGRATION_WEB_BASE_URL.strip().rstrip("/")
    if configured:
        parsed = urlparse(configured)
        if (
            parsed.scheme not in ("http", "https")
            or not parsed.netloc
            or parsed.username is not None
            or parsed.password is not None
            or parsed.query
            or parsed.fragment
        ):
            return None
    base = configured or ("http://localhost:5173" if settings.APP_DEBUG else None)
    if base is None:
        return None
    path = f"{base}/audit/{quote(str(report_id), safe='')}"
    return f"{path}?issueId={quote(str(issue_id), safe='')}" if issue_id is not None else path
