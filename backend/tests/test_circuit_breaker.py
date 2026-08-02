from app.core.circuit_breaker import CircuitBreaker
import pytest


def test_opens_after_threshold_failures():
    b = CircuitBreaker(failure_threshold=3, recovery_timeout_sec=60)
    assert b.allow() is True
    for _ in range(3):
        b.record_failure()
    assert b.state == "open"
    assert b.allow() is False


def test_half_open_after_timeout():
    t = [0.0]
    b = CircuitBreaker(failure_threshold=1, recovery_timeout_sec=10, clock=lambda: t[0])
    b.record_failure()
    assert b.state == "open"
    t[0] = 11.0
    assert b.allow() is True
    assert b.state == "half_open"
    b.record_success()
    assert b.state == "closed"


@pytest.mark.asyncio
async def test_chat_json_fallback_succeeds_in_half_open(monkeypatch):
    from app.core.llm_client import LLMClient, LLMClientError

    t = [0.0]
    breaker = CircuitBreaker(failure_threshold=1, recovery_timeout_sec=10, clock=lambda: t[0])
    breaker.record_failure()
    assert breaker.state == "open"
    t[0] = 11.0
    assert breaker.allow() is True
    assert breaker.state == "half_open"

    call_count = [0]

    async def fake_request(self, path, body, timeout):
        call_count[0] += 1
        if body.get("response_format") == {"type": "json_object"}:
            raise LLMClientError("json_object not supported", status_code=400)
        return {
            "choices": [{"message": {"content": '{"ok": true}'}, "finish_reason": "stop"}],
            "model": "m",
            "usage": {},
        }

    monkeypatch.setattr(LLMClient, "_request", fake_request)

    client = LLMClient(
        api_key="k", api_base="http://x/v1", model="m", max_retries=1, breaker=breaker
    )
    result = await client.chat_json([{"role": "user", "content": "hi"}])
    assert result["data"] == {"ok": True}
    assert breaker.state == "closed"
    assert call_count[0] == 2


@pytest.mark.asyncio
async def test_chat_stream_respects_circuit_breaker(monkeypatch):
    from app.core.llm_client import LLMClient, LLMClientError
    from app.core.metrics import render_prometheus

    breaker = CircuitBreaker(failure_threshold=1, recovery_timeout_sec=60)
    breaker.record_failure()
    assert breaker.allow() is False

    client = LLMClient(
        api_key="k", api_base="http://x/v1", model="m", max_retries=1, breaker=breaker
    )
    with pytest.raises(LLMClientError, match="circuit_open") as exc:
        async for _ in client.chat_stream([{"role": "user", "content": "hi"}]):
            pass
    assert exc.value.status_code == 503
    assert 'llm_calls_total{result="circuit_open"}' in render_prometheus()


@pytest.mark.asyncio
async def test_chat_stream_records_success_and_failure(monkeypatch):
    import httpx
    from app.core.llm_client import LLMClient, LLMClientError
    from app.core.metrics import render_prometheus

    breaker = CircuitBreaker(failure_threshold=5, recovery_timeout_sec=60)

    class FakeStreamResponse:
        status_code = 200

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def aread(self):
            return b""

        async def aiter_lines(self):
            yield 'data: {"choices":[{"delta":{"content":"hi"}}]}'
            yield "data: [DONE]"

    class FakeAsyncClient:
        def __init__(self, *a, **k):
            self.is_closed = False

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def aclose(self):
            self.is_closed = True

        def stream(self, *a, **k):
            return FakeStreamResponse()

        async def post(self, *a, **k):
            req = httpx.Request("POST", "http://x/v1/chat/completions")
            return httpx.Response(200, json={}, request=req)

    monkeypatch.setattr(httpx, "AsyncClient", FakeAsyncClient)
    client = LLMClient(
        api_key="k", api_base="http://x/v1", model="m", max_retries=1, breaker=breaker
    )
    chunks = [c async for c in client.chat_stream([{"role": "user", "content": "hi"}])]
    assert chunks == ["hi"]
    assert breaker.state == "closed"
    assert 'llm_calls_total{result="success"}' in render_prometheus()

    class FailStreamResponse:
        status_code = 500

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def aread(self):
            return b"server error"

        async def aiter_lines(self):
            return
            yield  # pragma: no cover

    class FailAsyncClient(FakeAsyncClient):
        def stream(self, *a, **k):
            return FailStreamResponse()

    monkeypatch.setattr(httpx, "AsyncClient", FailAsyncClient)
    client2 = LLMClient(
        api_key="k", api_base="http://x/v1", model="m", max_retries=1, breaker=breaker
    )
    with pytest.raises(LLMClientError):
        async for _ in client2.chat_stream([{"role": "user", "content": "hi"}]):
            pass
    assert breaker._failure_count == 1
    assert 'llm_calls_total{result="error"}' in render_prometheus()


def test_audit_and_chat_breakers_are_independent():
    """审核熔断器与对话熔断器互不影响"""
    from app.core.circuit_breaker import get_audit_breaker, get_chat_breaker, reset_llm_breaker

    # 单例测试必须自带隔离：前后重置，避免污染/被污染（进程内其他测试共享单例）。
    reset_llm_breaker()
    try:
        audit = get_audit_breaker()
        chat = get_chat_breaker()

        # 初始状态均为 closed
        assert audit.state == "closed"
        assert chat.state == "closed"

        # 审核熔断器连续失败 → 打开
        for _ in range(5):
            audit.record_failure()
        assert audit.state == "open"

        # 对话熔断器不受影响，仍然 closed
        assert chat.state == "closed"
        assert chat.allow() is True
    finally:
        reset_llm_breaker()
