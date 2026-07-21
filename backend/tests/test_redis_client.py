from app.core.redis_client import redact_redis_url


def test_redact_redis_url_with_password():
    url = "redis://:secret@localhost:6379/0"
    assert redact_redis_url(url) == "redis://:***@localhost:6379/0"


def test_redact_redis_url_with_username_and_password():
    url = "redis://user:secret@redis.example.com:6380/2"
    assert redact_redis_url(url) == "redis://:***@redis.example.com:6380/2"


def test_redact_redis_url_without_auth():
    url = "redis://localhost:6379/0"
    assert redact_redis_url(url) == "localhost:6379/0"
