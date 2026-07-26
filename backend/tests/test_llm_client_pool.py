import httpx
import pytest
from app.core.circuit_breaker import CircuitBreaker
from app.core.llm_client import LLMClient


@pytest.mark.asyncio
async def test_llm_client_reuses_same_async_client(monkeypatch):
    created = []

    class FakeAsyncClient:
        def __init__(self, *a, **k):
            created.append(self)
            self.is_closed = False

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def aclose(self):
            self.is_closed = True

        async def post(self, *a, **k):
            req = httpx.Request("POST", "http://example.test/v1/chat/completions")
            return httpx.Response(
                200,
                json={
                    "choices": [{"message": {"content": "ok"}, "finish_reason": "stop"}],
                    "model": "m",
                    "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
                },
                request=req,
            )

    monkeypatch.setattr(httpx, "AsyncClient", FakeAsyncClient)
    # 独立熔断器：全量套件中前序测试可能打开全局单例熔断器
    client = LLMClient(api_key="k", api_base="http://example.test/v1", model="m", max_retries=1,
                       breaker=CircuitBreaker(name="test_llm_pool"))
    await client.chat([{"role": "user", "content": "hi"}])
    await client.chat([{"role": "user", "content": "hi2"}])
    assert len(created) == 1
    await client.aclose()
    assert created[0].is_closed is True
