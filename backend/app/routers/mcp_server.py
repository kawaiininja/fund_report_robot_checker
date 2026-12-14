"""无状态 Streamable HTTP MCP 端点（根路径 `POST /mcp`，Phase 1b Task 6）。

仅支持 JSON-RPC 2.0 子集：`initialize`（`2024-11-05`）、
`notifications/initialized`（HTTP 202 空体）、`ping`、`tools/list`、
`tools/call`；不支持服务端 SSE、`Mcp-Session-Id` 会话状态、`resources/*`
与 `prompts/*`。

不声明 Pydantic/dict 请求体参数：`raw = await request.body()` + `json.loads(raw)`
解析，畸形 JSON 返回 HTTP 200 JSON-RPC `-32700`，绝不被 FastAPI 校验拦成
HTTP 422。路由挂 `IntegrationAPIRoute` 并依赖 `get_integration_user`，认证/
限流错误（401/403/429）统一走集成包络，不返回 HTML 或默认 `detail` 结构。
"""

import json

from fastapi import APIRouter, Depends, Request, Response
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from ..core.database import get_db
from ..core.security import get_integration_user
from ..models.models import User
from ..services.integration_http import IntegrationAPIRoute
from ..services.mcp_tools import RPC_PARSE_ERROR, handle_jsonrpc, rpc_error

router = APIRouter(route_class=IntegrationAPIRoute)


@router.post("/mcp")
async def mcp_endpoint(
    request: Request,
    current_user: User = Depends(get_integration_user),
    db: Session = Depends(get_db),
):
    """根路径 `POST /mcp`：无状态 JSON-RPC 2.0 子集（无 `/api` 前缀）。"""
    raw = await request.body()
    try:
        message = json.loads(raw)
    except ValueError:
        # UnicodeDecodeError / JSONDecodeError 均为 ValueError 子类：
        # HTTP 200 + JSON-RPC Parse error（不是 IntegrationAPIRoute 的 HTTP 422）。
        return JSONResponse(rpc_error(None, RPC_PARSE_ERROR, "Parse error"))

    response = await handle_jsonrpc(
        message,
        db=db,
        user=current_user,
        api_key=getattr(request.state, "api_key", None),
        ip_address=request.client.host if request.client else None,
        user_agent=request.headers.get("user-agent"),
    )
    if response is None:
        return Response(status_code=202)
    return JSONResponse(response)
