"""集成网关统一响应包络与 APIRoute。

所有 `/api/v1/integration/*`（Phase 1b 起另有 `POST /mcp`）必须挂
`IntegrationAPIRoute`：认证 / Scope / 限流 / 校验异常在依赖与端点函数中抛出，
只有包装在路由层才能保证不泄露 FastAPI 默认 `{"detail": ...}` 结构。
"""

import logging
from typing import Any

from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from starlette.exceptions import HTTPException as StarletteHTTPException


logger = logging.getLogger(__name__)


def integration_ok(result: Any) -> dict[str, Any]:
    return {"ok": True, "result": result}


def integration_error(status_code: int, code: str, message: str) -> JSONResponse:
    return JSONResponse(
        status_code=status_code,
        content={"ok": False, "code": code, "error": message},
    )


def integration_http_error(exc: StarletteHTTPException) -> JSONResponse:
    detail = exc.detail
    if isinstance(detail, dict):
        code = str(detail.get("code", "INTEGRATION_ERROR"))
        message = str(detail.get("message", detail.get("error", "集成请求失败")))
    else:
        default_codes = {
            401: "NOT_AUTHENTICATED",
            403: "FORBIDDEN",
            404: "NOT_FOUND",
            413: "FILE_TOO_LARGE",
            429: "RATE_LIMITED",
        }
        code = default_codes.get(exc.status_code, "INTEGRATION_ERROR")
        message = "缺少或无效的认证凭据" if exc.status_code == 401 else str(detail)
    response = integration_error(exc.status_code, code, message)
    for key, value in (exc.headers or {}).items():
        response.headers[key] = value
    return response


class IntegrationAPIRoute(APIRoute):
    def get_route_handler(self):
        original = super().get_route_handler()

        async def handle(request):
            from ..core.llm_client import ZeroLlmModeEnabled

            try:
                return await original(request)
            except ZeroLlmModeEnabled as exc:
                return integration_error(503, "ZERO_LLM_MODE_ENABLED", str(exc))
            except StarletteHTTPException as exc:
                return integration_http_error(exc)
            except RequestValidationError:
                return integration_error(422, "INVALID_REQUEST", "请求字段或格式不正确")
            except Exception:
                logger.exception("集成请求出现未处理异常")
                return integration_error(500, "INTERNAL_ERROR", "集成服务内部错误")

        return handle
