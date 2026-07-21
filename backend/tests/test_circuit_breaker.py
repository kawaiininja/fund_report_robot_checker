from app.core.circuit_breaker import CircuitBreaker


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
