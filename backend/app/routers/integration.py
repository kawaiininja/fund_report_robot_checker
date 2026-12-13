"""精简版集成网关（Phase 1a 最小切片）。

Phase 1b 扩展 health 字段并新增其余端点；禁止再注册第二条 health。
"""

from fastapi import APIRouter, Depends

from ..core.config import settings
from ..core.security import require_scope
from ..models.models import User
from ..services.integration_http import IntegrationAPIRoute, integration_ok

router = APIRouter(prefix="/v1/integration", route_class=IntegrationAPIRoute)


@router.get("/health")
async def integration_health(
    _current_user: User = Depends(require_scope("metrics:read")),
):
    return integration_ok(
        {"llm_mode": "zero_llm" if settings.SERVER_ZERO_LLM_MODE else "standard"}
    )
