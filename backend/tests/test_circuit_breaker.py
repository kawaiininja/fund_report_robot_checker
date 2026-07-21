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
    import app.core.circuit_breaker as cb_module
    from app.core.llm_client import LLMClient, LLMClientError

    t = [0.0]
    breaker = CircuitBreaker(failure_threshold=1, recovery_timeout_sec=10, clock=lambda: t[0])
    breaker.record_failure()
    assert breaker.state == "open"
    t[0] = 11.0
    assert breaker.allow() is True
    assert breaker.state == "half_open"

    cb_module._llm_breaker = breaker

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

    client = LLMClient(api_key="k", api_base="http://x/v1", model="m", max_retries=1)
    result = await client.chat_json([{"role": "user", "content": "hi"}])
    assert result["data"] == {"ok": True}
    assert breaker.state == "closed"
    assert call_count[0] == 2
