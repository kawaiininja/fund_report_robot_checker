"""X-Request-ID middleware — propagate trace id via contextvar and response header."""

import uuid

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request

from .metrics import inc
from .request_context import get_request_id, request_id_var


class RequestIdMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        request_id = request.headers.get("X-Request-ID") or uuid.uuid4().hex
        token = request_id_var.set(request_id)
        try:
            response = await call_next(request)
            response.headers["X-Request-ID"] = request_id
            inc(
                "http_requests_total",
                {"method": request.method, "status": str(response.status_code)},
            )
            return response
        finally:
            request_id_var.reset(token)


__all__ = ["RequestIdMiddleware", "get_request_id"]
