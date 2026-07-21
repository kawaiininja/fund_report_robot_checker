"""In-process circuit breaker for outbound LLM calls."""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Callable

Clock = Callable[[], float]


@dataclass
class CircuitBreaker:
    failure_threshold: int = 5
    recovery_timeout_sec: float = 30.0
    clock: Clock = field(default=time.monotonic, repr=False)

    _failure_count: int = field(default=0, init=False, repr=False)
    _state: str = field(default="closed", init=False, repr=False)
    _opened_at: float | None = field(default=None, init=False, repr=False)

    @property
    def state(self) -> str:
        return self._state

    def allow(self) -> bool:
        if self._state == "closed":
            return True
        if self._state == "open":
            if (
                self._opened_at is not None
                and self.clock() - self._opened_at >= self.recovery_timeout_sec
            ):
                self._state = "half_open"
                return True
            return False
        return True

    def record_success(self) -> None:
        self._failure_count = 0
        self._state = "closed"
        self._opened_at = None

    def record_failure(self) -> None:
        if self._state == "half_open":
            self._state = "open"
            self._opened_at = self.clock()
            return

        self._failure_count += 1
        if self._failure_count >= self.failure_threshold:
            self._state = "open"
            self._opened_at = self.clock()


_llm_breaker: CircuitBreaker | None = None


def get_llm_breaker() -> CircuitBreaker:
    global _llm_breaker
    if _llm_breaker is None:
        _llm_breaker = CircuitBreaker()
    return _llm_breaker
