"""
/uploads/* 路径的鉴权 ASGI 中间件
策略：
- Authorization: Bearer <JWT> 头部，或
- ?token=<JWT> 查询参数（用于无法注入 header 的场景）
仅做签名/过期校验，不再访问数据库（避免每次文件请求触发 DB 查询）。
"""

from urllib.parse import parse_qs

import jwt
from jwt import PyJWTError
from starlette.types import ASGIApp, Receive, Scope, Send

from .config import settings


_PROTECTED_PREFIX = "/uploads/"


class AuthorizedUploadsMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        path = scope.get("path", "")
        if not path.startswith(_PROTECTED_PREFIX):
            await self.app(scope, receive, send)
            return

        token = self._extract_token(scope)
        if not token or not self._is_valid(token):
            await self._reject(send)
            return

        await self.app(scope, receive, send)

    @staticmethod
    def _extract_token(scope: Scope) -> str | None:
        for name, value in scope.get("headers", []):
            if name == b"authorization":
                v = value.decode("latin-1", errors="ignore")
                if v.startswith("Bearer "):
                    return v[7:].strip()

        qs = scope.get("query_string", b"").decode("latin-1", errors="ignore")
        if qs:
            parsed = parse_qs(qs)
            token_list = parsed.get("token") or parsed.get("access_token")
            if token_list:
                return token_list[0]

        return None

    def _is_valid(self, token: str) -> bool:
        try:
            payload = jwt.decode(token, settings.JWT_SECRET, algorithms=[settings.JWT_ALGORITHM])
            user_id = payload.get("sub")
            token_type = payload.get("type")
            return user_id is not None and token_type == "access"
        except PyJWTError:
            return False

    @staticmethod
    async def _reject(send: Send) -> None:
        await send({
            "type": "http.response.start",
            "status": 401,
            "headers": [
                (b"content-type", b"application/json; charset=utf-8"),
                (b"www-authenticate", b'Bearer realm="uploads"'),
            ],
        })
        await send({
            "type": "http.response.body",
            "body": b'{"detail":"Unauthorized"}',
        })
