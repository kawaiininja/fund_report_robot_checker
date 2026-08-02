"""In-process circuit breaker for outbound LLM calls.

Provides two independent breakers — one for the audit/extraction model
(deepseek) and one for the chat model (deepseek) — so that failures in one
provider do not block the other.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Callable

Clock = Callable[[], float]

_STATE_GAUGE = {"closed": 0, "half_open": 1, "open": 2}


@dataclass
class CircuitBreaker:
    failure_threshold: int = 5
    recovery_timeout_sec: float = 30.0
    clock: Clock = field(default=time.monotonic, repr=False)
    name: str = "llm"  # gauge name prefix, e.g. "llm_audit" → gauge "llm_audit_circuit_state"

    _failure_count: int = field(default=0, init=False, repr=False)
    _state: str = field(default="closed", init=False, repr=False)
    _opened_at: float | None = field(default=None, init=False, repr=False)

    def __post_init__(self) -> None:
        self._sync_gauge()

    @property
    def state(self) -> str:
        return self._state

    def _sync_gauge(self) -> None:
        from .metrics import set_gauge

        set_gauge(f"{self.name}_circuit_state", float(_STATE_GAUGE[self._state]))

    def allow(self) -> bool:
        if self._state == "closed":
            return True
        if self._state == "open":
            if (
                self._opened_at is not None
                and self.clock() - self._opened_at >= self.recovery_timeout_sec
            ):
                self._state = "half_open"
                self._sync_gauge()
                return True
            return False
        return True

    def record_success(self) -> None:
        self._failure_count = 0
        self._state = "closed"
        self._opened_at = None
        self._sync_gauge()

    def record_failure(self) -> None:
        if self._state == "half_open":
            self._state = "open"
            self._opened_at = self.clock()
            self._sync_gauge()
            return

        self._failure_count += 1
        if self._failure_count >= self.failure_threshold:
            self._state = "open"
            self._opened_at = self.clock()
            self._sync_gauge()


# ---- Two independent global singletons ----

_audit_breaker: CircuitBreaker | None = None
_chat_breaker: CircuitBreaker | None = None


def get_audit_breaker() -> CircuitBreaker:
    """审核/提取模型熔断器（deepseek 等）"""
    global _audit_breaker
    if _audit_breaker is None:
        _audit_breaker = CircuitBreaker(name="llm_audit")
    return _audit_breaker


def get_chat_breaker() -> CircuitBreaker:
    """对话模型熔断器（deepseek 等）"""
    global _chat_breaker
    if _chat_breaker is None:
        _chat_breaker = CircuitBreaker(name="llm_chat")
    return _chat_breaker


def get_llm_breaker() -> CircuitBreaker:
    """Legacy alias — returns audit breaker for backward compatibility.

    New code should use get_audit_breaker() or get_chat_breaker() directly.
    """
    return get_audit_breaker()


def reset_llm_breaker() -> None:
    """重置所有熔断器到 closed 状态（admin 手动触发或诊断脚本调用）。"""
    global _audit_breaker, _chat_breaker
    _audit_breaker = CircuitBreaker(name="llm_audit")
    _chat_breaker = CircuitBreaker(name="llm_chat")
