"""
通用 LLM 客户端 — 封装 OpenAI 兼容 API 调用
支持：重试、JSON 输出解析、token 估算、流式响应
"""

import json
import logging
import re
import asyncio
from typing import Any, AsyncIterator

import httpx

from .circuit_breaker import CircuitBreaker, get_audit_breaker, get_chat_breaker, reset_llm_breaker
from .config import settings
from .metrics import inc

logger = logging.getLogger(__name__)


class LLMClientError(Exception):
    """LLM 调用异常"""
    def __init__(self, message: str, status_code: int | None = None, retry_after: float | None = None):
        super().__init__(message)
        self.status_code = status_code
        self.retry_after = retry_after


class ZeroLlmModeEnabled(RuntimeError):
    """零 LLM 模式硬熔断异常。

    明确不继承 LLMClientError：chat_json() 只捕获 LLMClientError 并在
    非 503 时自动重试，若继承会被吞掉/重试；RuntimeError 保证一路穿透到
    全局异常处理器统一返回 503 ZERO_LLM_MODE_ENABLED。
    """


_ZERO_LLM_MODE_MESSAGE = (
    "服务端已切换为纯规则模式，文字与智能对话审核请通过 HuaAnWork 平台执行"
)


def assert_llm_mode_allowed() -> None:
    """零 LLM 模式总闸：任何 LLM 入口（工厂 / 方法 / 端点）先过此守卫。"""
    if settings.SERVER_ZERO_LLM_MODE:
        raise ZeroLlmModeEnabled(_ZERO_LLM_MODE_MESSAGE)


class LLMClient:
    """
    通用 LLM 客户端，封装 OpenAI 兼容 API 调用

    特性：
    - 自动重试（指数退避）
    - JSON 输出提取与修复
    - Token 用量统计
    - 流式响应支持
    """

    def __init__(
        self,
        api_key: str | None = None,
        api_base: str | None = None,
        model: str | None = None,
        max_retries: int = 3,
        default_timeout: float = 60.0,
        breaker: CircuitBreaker | None = None,
    ):
        self.api_key = api_key or settings.LLM_API_KEY
        self.api_base = (api_base or settings.LLM_API_BASE).rstrip("/")
        self.model = model or settings.LLM_MODEL
        self.max_retries = max_retries
        self.default_timeout = default_timeout
        self._breaker = breaker or get_audit_breaker()
        self._http: httpx.AsyncClient | None = None

    def _get_http(self) -> httpx.AsyncClient:
        if self._http is None or self._http.is_closed:
            self._http = httpx.AsyncClient(
                base_url=self.api_base,
                timeout=self.default_timeout,
                headers={"Authorization": f"Bearer {self.api_key}"},
            )
        return self._http

    def _reset_http(self) -> None:
        """关闭并丢弃当前 HTTP 客户端，下次调用时自动重建连接池。

        适用于熔断器重置后或连接池老化时刷新底层连接。
        """
        old = self._http
        self._http = None
        if old is not None and not old.is_closed:
            try:
                # 同步上下文里无法 await aclose()，best-effort 关闭
                old.sync_client.close()
            except Exception:
                pass

    async def aclose(self) -> None:
        if self._http is not None and not self._http.is_closed:
            await self._http.aclose()
        self._http = None

    async def chat(
        self,
        messages: list[dict],
        *,
        model: str | None = None,
        temperature: float = 0.1,
        max_tokens: int = 4096,
        response_format: dict | None = None,
        timeout: float | None = None,
        record_breaker: bool = True,
    ) -> dict:
        """
        非流式聊天接口

        Returns:
            {
                "content": str,           # 原始回复文本
                "model": str,             # 实际使用的模型
                "usage": {                # Token 用量
                    "prompt_tokens": int,
                    "completion_tokens": int,
                    "total_tokens": int,
                },
                "finish_reason": str,     # 停止原因
            }
        """
        assert_llm_mode_allowed()
        use_model = model or self.model
        body: dict[str, Any] = {
            "model": use_model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
        }
        if response_format:
            body["response_format"] = response_format

        if not self._breaker.allow():
            inc("llm_calls_total", {"result": "circuit_open"})
            raise LLMClientError("circuit_open", status_code=503)

        last_error = None
        try:
            for attempt in range(self.max_retries):
                try:
                    result = await self._request("/chat/completions", body, timeout=timeout or self.default_timeout)
                    choice = result["choices"][0]
                    if record_breaker:
                        self._breaker.record_success()
                    inc("llm_calls_total", {"result": "success"})
                    return {
                        "content": choice["message"]["content"],
                        "model": result.get("model", use_model),
                        "usage": result.get("usage", {}),
                        "finish_reason": choice.get("finish_reason", "stop"),
                    }
                except LLMClientError as e:
                    last_error = e
                    # 部分模型仅允许 temperature=1，自动降级重试
                    if "invalid temperature" in str(e) and body.get("temperature") != 1:
                        logger.warning(f"模型 {use_model} 仅允许 temperature=1，已自动调整重试")
                        body["temperature"] = 1
                        continue
                    # 429 / 5xx 重试
                    if e.status_code and (e.status_code == 429 or e.status_code >= 500):
                        wait = e.retry_after or (2 ** attempt)
                        logger.warning(f"LLM 请求失败 (attempt {attempt + 1}/{self.max_retries}), "
                                       f"status={e.status_code}, 等待 {wait:.1f}s: {e}")
                        await asyncio.sleep(wait)
                        continue
                    # 其他错误直接抛出
                    raise
                except (httpx.TimeoutException, httpx.ConnectError) as e:
                    last_error = LLMClientError(f"网络错误: {e}")
                    wait = 2 ** attempt
                    logger.warning(f"LLM 网络错误 (attempt {attempt + 1}/{self.max_retries}), 等待 {wait:.1f}s: {e}")
                    await asyncio.sleep(wait)
                    continue

            raise last_error or LLMClientError("LLM 调用失败，已达最大重试次数")
        except Exception:
            if record_breaker:
                self._breaker.record_failure()
            inc("llm_calls_total", {"result": "error"})
            raise

    async def chat_json(
        self,
        messages: list[dict],
        *,
        model: str | None = None,
        temperature: float = 0.1,
        max_tokens: int = 4096,
        timeout: float | None = None,
    ) -> dict:
        """
        聊天接口 + JSON 输出解析

        自动从 LLM 回复中提取 JSON，支持：
        - 纯 JSON 输出
        - ```json ... ``` 包裹的输出
        - 尝试 json-repair 修复

        Returns:
            {
                "data": dict,             # 解析后的 JSON 数据
                "raw_content": str,       # 原始 LLM 输出
                "usage": dict,            # Token 用量
                "model": str,             # 使用的模型
            }
        """
        # 尝试使用 response_format: json_object（不记录 breaker，由最终 outcome 决定）
        try:
            result = await self.chat(
                messages,
                model=model,
                temperature=temperature,
                max_tokens=max_tokens,
                response_format={"type": "json_object"},
                timeout=timeout,
                record_breaker=False,
            )
            self._breaker.record_success()
        except LLMClientError as e:
            if e.status_code == 503:
                raise
            # 如果不支持 json_object，回退到普通调用（terminal outcome 记录 breaker）
            result = await self.chat(
                messages,
                model=model,
                temperature=temperature,
                max_tokens=max_tokens,
                timeout=timeout,
            )

        content = result["content"]
        parsed = self._extract_json(content)

        return {
            "data": parsed,
            "raw_content": content,
            "usage": result.get("usage", {}),
            "model": result.get("model", model or self.model),
        }

    async def chat_stream(
        self,
        messages: list[dict],
        *,
        model: str | None = None,
        temperature: float = 0.1,
        max_tokens: int = 4096,
        timeout: float | None = None,
    ) -> AsyncIterator[str]:
        """流式聊天接口，逐 chunk 返回文本"""
        assert_llm_mode_allowed()
        if not self._breaker.allow():
            inc("llm_calls_total", {"result": "circuit_open"})
            raise LLMClientError("circuit_open", status_code=503)

        use_model = model or self.model
        body = {
            "model": use_model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
            "stream": True,
        }

        try:
            for _temp_adjusted in (False, True):
                client = self._get_http()
                async with client.stream(
                    "POST",
                    "/chat/completions",
                    headers={"Content-Type": "application/json"},
                    json=body,
                    timeout=timeout or self.default_timeout,
                ) as response:
                    if response.status_code != 200:
                        error_body = await response.aread()
                        # 部分模型仅允许 temperature=1，自动降级重试一次
                        if (not _temp_adjusted and response.status_code == 400
                                and b"invalid temperature" in error_body
                                and body.get("temperature") != 1):
                            logger.warning(f"模型 {use_model} 仅允许 temperature=1，已自动调整重试")
                            body["temperature"] = 1
                            continue
                        raise LLMClientError(
                            f"LLM API 返回 {response.status_code}: {error_body.decode()}",
                            status_code=response.status_code,
                        )
                    async for line in response.aiter_lines():
                        if not line.startswith("data: "):
                            continue
                        data = line[6:].strip()
                        if data == "[DONE]":
                            break
                        try:
                            chunk = json.loads(data)
                            delta = chunk["choices"][0].get("delta", {})
                            # 推理模型（如 DeepSeek reasoner）思维链阶段 delta 形如
                            # {"content": null, "reasoning_content": "..."}，正式答案
                            # 才在 content 出现。只下发非空 content，绝不 yield None
                            # （否则下游 "".join 崩溃、SSE 推空块）。
                            content = delta.get("content")
                            if content:
                                yield content
                        except (json.JSONDecodeError, KeyError, IndexError):
                            continue
                break
            self._breaker.record_success()
            inc("llm_calls_total", {"result": "success"})
        except Exception:
            self._breaker.record_failure()
            inc("llm_calls_total", {"result": "error"})
            raise

    # ---- 内部方法 ----

    async def _request(self, path: str, body: dict, timeout: float) -> dict:
        """发送 HTTP 请求"""
        client = self._get_http()
        response = await client.post(
            path,
            headers={"Content-Type": "application/json"},
            json=body,
            timeout=timeout,
        )

        if response.status_code != 200:
            retry_after = None
            if response.status_code == 429:
                ra = response.headers.get("retry-after")
                if ra:
                    try:
                        retry_after = float(ra)
                    except ValueError:
                        retry_after = 5.0
            raise LLMClientError(
                f"LLM API 返回 {response.status_code}: {response.text[:500]}",
                status_code=response.status_code,
                retry_after=retry_after,
            )

        return response.json()

    def _headers(self) -> dict:
        return {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }

    @staticmethod
    def _extract_json(content: str) -> dict:
        """从 LLM 输出中提取 JSON（兼容 markdown 围栏与轻度截断）。"""
        content = (content or "").strip()
        if not content:
            raise LLMClientError("LLM 输出为空，无法解析 JSON")

        # 去掉未闭合/已闭合的 ```json 围栏
        if content.startswith("```"):
            content = re.sub(r"^```(?:json)?\s*", "", content, count=1, flags=re.I)
            content = re.sub(r"\s*```\s*$", "", content)

        # 1. 尝试直接解析
        try:
            return json.loads(content)
        except json.JSONDecodeError:
            pass

        # 2. 提取 ```json ... ``` 包裹的内容
        json_match = re.search(r"```(?:json)?\s*\n?(.*?)\n?\s*```", content, re.DOTALL)
        if json_match:
            try:
                return json.loads(json_match.group(1).strip())
            except json.JSONDecodeError:
                pass

        # 3. 尝试提取最外层 { ... } 块（使用配对花括号计数，避免贪婪跨对象匹配）
        json_str = _extract_balanced_braces(content)
        candidates = [c for c in (json_str, content[content.find("{"):] if "{" in content else None) if c]
        for candidate in candidates:
            for attempt in (candidate, _repair_truncated_json(candidate)):
                if not attempt:
                    continue
                try:
                    return json.loads(attempt)
                except json.JSONDecodeError:
                    fixed = re.sub(r",\s*([}\]])", r"\1", attempt)
                    try:
                        return json.loads(fixed)
                    except json.JSONDecodeError:
                        pass

        # 5. 全部失败，抛出异常
        raise LLMClientError(f"无法从 LLM 输出中提取有效 JSON，原始输出前 500 字符: {content[:500]}")

    @staticmethod
    def estimate_tokens(text: str) -> int:
        """粗略估算 token 数量（中文约 1.5 token/字，英文约 0.75 token/word）"""
        chinese_chars = len(re.findall(r"[\u4e00-\u9fff]", text))
        other_chars = len(text) - chinese_chars
        return int(chinese_chars * 1.5 + other_chars * 0.5)


def _repair_truncated_json(text: str) -> str | None:
    """尽力闭合被截断的 JSON（补齐引号/括号）。无法修复则返回 None。"""
    if not text or "{" not in text:
        return None
    s = text[text.find("{") :].rstrip()
    # 去掉末尾悬空逗号/冒号
    s = re.sub(r"[,:\s]+$", "", s)

    in_string = False
    escape = False
    stack: list[str] = []
    for ch in s:
        if escape:
            escape = False
            continue
        if ch == "\\":
            if in_string:
                escape = True
            continue
        if ch == '"':
            in_string = not in_string
            continue
        if in_string:
            continue
        if ch in "{[":
            stack.append("}" if ch == "{" else "]")
        elif ch in "}]":
            if stack and stack[-1] == ch:
                stack.pop()

    if in_string:
        s += '"'
    # 去掉补齐前可能残留的悬空逗号
    s = re.sub(r",\s*$", "", s)
    while stack:
        s += stack.pop()
    return s


def _extract_balanced_braces(text: str) -> str | None:
    """使用花括号配对计数提取第一个完整的 JSON 对象，避免贪婪正则跨对象匹配。"""
    start = text.find("{")
    if start == -1:
        return None
    depth = 0
    in_string = False
    escape_next = False
    for i in range(start, len(text)):
        c = text[i]
        if escape_next:
            escape_next = False
            continue
        if c == "\\":
            escape_next = True
            continue
        if c == '"':
            in_string = not in_string
            continue
        if in_string:
            continue
        if c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
            if depth == 0:
                return text[start : i + 1]
    return None


# 全局单例
_audit_client: LLMClient | None = None
_chat_client: LLMClient | None = None


def get_audit_client() -> LLMClient:
    """获取审核/提取模型客户端（精度优先）"""
    global _audit_client
    assert_llm_mode_allowed()
    if _audit_client is None:
        _audit_client = LLMClient(breaker=get_audit_breaker())  # 使用默认 LLM_API_KEY/BASE/MODEL
    return _audit_client


def get_chat_client() -> LLMClient:
    """获取对话模型客户端（交互优先：低延迟、流式友好）

    对话模型配置留空时自动回退到审核模型配置。
    """
    global _chat_client
    assert_llm_mode_allowed()
    if _chat_client is None:
        _chat_client = LLMClient(
            api_key=settings.LLM_CHAT_API_KEY or None,  # None → 回退到 LLM_API_KEY
            api_base=settings.LLM_CHAT_API_BASE or None,
            model=settings.LLM_CHAT_MODEL or None,
            breaker=get_chat_breaker(),
        )
    return _chat_client


def get_llm_client() -> LLMClient:
    """获取 LLM 客户端（向后兼容，等同于 get_audit_client）"""
    assert_llm_mode_allowed()
    return get_audit_client()


async def close_llm_clients() -> None:
    """关闭全局 LLM 客户端及其底层 HTTP 连接池"""
    global _audit_client, _chat_client
    for c in (_audit_client, _chat_client):
        if c is not None:
            await c.aclose()
    _audit_client = None
    _chat_client = None


async def reset_llm_clients() -> None:
    """重置全局 LLM 客户端 + 熔断器，用于 admin 手动重置或诊断。

    关闭现有 HTTP 连接池并重建客户端单例，同时重置两个熔断器到 closed 状态。
    """
    global _audit_client, _chat_client
    await close_llm_clients()
    # 重建空单例（下次调用时惰性初始化新连接池）
    _audit_client = None
    _chat_client = None
    reset_llm_breaker()  # 已在文件顶部导入
