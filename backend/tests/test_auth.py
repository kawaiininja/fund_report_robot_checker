"""认证接口测试"""

import pytest
from tests.conftest import seed_user


class _FakeRedis:
    """滑动窗口限流 Lua 契约的最小内存实现（与 rate_limiter._RATE_LIMIT_LUA 同步）。"""

    def __init__(self):
        self.buckets: dict[str, list[tuple[float, str]]] = {}

    def eval(self, script, numkeys, key, now, cutoff, member, max_requests, ttl):
        now_f = float(now)
        cutoff_f = float(cutoff)
        max_req = int(max_requests)
        entries = [e for e in self.buckets.get(key, []) if e[0] > cutoff_f]
        count = len(entries)
        if count < max_req:
            entries.append((now_f, member))
            count += 1
        else:
            count = max_req + 1
        self.buckets[key] = entries
        return count

    def zrange(self, key, start, end, withscores=False):
        entries = sorted(self.buckets.get(key, []))
        window = entries[start : end + 1]
        if withscores:
            return [(member, score) for score, member in window]
        return [member for score, member in window]

    def delete(self, key):
        self.buckets.pop(key, None)


class TestLogin:
    def test_login_success(self, unauthenticated_client, db):
        """登录成功返回 token"""
        seed_user(db, username="admin1", role="admin")
        resp = unauthenticated_client.post("/api/auth/login", json={
            "username": "admin1",
            "password": "Test1234!",
        })
        assert resp.status_code == 200
        data = resp.json()
        assert "access_token" in data
        assert "refresh_token" in data
        assert data["user"]["username"] == "admin1"
        assert data["user"]["role"] == "admin"

    def test_login_wrong_password(self, unauthenticated_client, db):
        """密码错误返回 401"""
        seed_user(db, username="user1", role="auditor")
        resp = unauthenticated_client.post("/api/auth/login", json={
            "username": "user1",
            "password": "WrongPassword",
        })
        assert resp.status_code == 401

    def test_login_nonexistent_user(self, unauthenticated_client, db):
        """不存在的用户返回 401"""
        resp = unauthenticated_client.post("/api/auth/login", json={
            "username": "nobody",
            "password": "Test1234!",
        })
        assert resp.status_code == 401


class TestLoginRateLimit:
    """登录限流语义锁定：第 max_requests 次放行，第 max_requests + 1 次拒绝。

    rate_limiter.hit() 内部懒导入 `from .redis_client import get_redis`，
    因此必须 patch `app.core.redis_client.get_redis`（不触碰本地真实 Redis）。
    """

    def test_login_failure_limit_allows_five_attempts_then_blocks(
        self, monkeypatch, unauthenticated_client, db
    ):
        seed_user(db, username="limit-fail", role="auditor")
        fake = _FakeRedis()
        monkeypatch.setattr("app.core.redis_client.get_redis", lambda: fake)

        for attempt in range(5):
            resp = unauthenticated_client.post("/api/auth/login", json={
                "username": "limit-fail",
                "password": "WrongPassword",
            })
            assert resp.status_code == 401, f"第 {attempt + 1} 次失败尝试应为 401: {resp.text}"

        blocked = unauthenticated_client.post("/api/auth/login", json={
            "username": "limit-fail",
            "password": "WrongPassword",
        })
        assert blocked.status_code == 429
        assert blocked.json()["detail"]["code"] == "TOO_MANY_ATTEMPTS"

    def test_login_ip_limit_allows_ten_requests_then_blocks(
        self, monkeypatch, unauthenticated_client, db
    ):
        seed_user(db, username="limit-ip", role="auditor")
        fake = _FakeRedis()
        monkeypatch.setattr("app.core.redis_client.get_redis", lambda: fake)

        for attempt in range(10):
            resp = unauthenticated_client.post("/api/auth/login", json={
                "username": "limit-ip",
                "password": "Test1234!",
            })
            assert resp.status_code == 200, f"第 {attempt + 1} 次登录应为 200: {resp.text}"

        blocked = unauthenticated_client.post("/api/auth/login", json={
            "username": "limit-ip",
            "password": "Test1234!",
        })
        assert blocked.status_code == 429
        assert blocked.headers.get("Retry-After")


class TestRefreshToken:
    def test_refresh_success(self, unauthenticated_client, db):
        """刷新 token 成功"""
        seed_user(db, username="refresher", role="auditor")
        # 先登录获取 refresh_token
        login_resp = unauthenticated_client.post("/api/auth/login", json={
            "username": "refresher",
            "password": "Test1234!",
        })
        refresh_token = login_resp.json()["refresh_token"]

        resp = unauthenticated_client.post("/api/auth/refresh", json={
            "refresh_token": refresh_token,
        })
        assert resp.status_code == 200
        assert "access_token" in resp.json()

    def test_refresh_invalid_token(self, unauthenticated_client, db):
        """无效 refresh_token 返回 401"""
        resp = unauthenticated_client.post("/api/auth/refresh", json={
            "refresh_token": "invalid-token",
        })
        assert resp.status_code == 401


class TestGetCurrentUser:
    def test_get_me(self, client):
        """获取当前用户信息"""
        resp = client.get("/api/auth/me")
        assert resp.status_code == 200
        data = resp.json()
        assert data["username"] == "admin_test"
        assert data["role"] == "admin"

    def test_unauthenticated(self, unauthenticated_client, db):
        """未认证访问返回 401"""
        resp = unauthenticated_client.get("/api/auth/me")
        assert resp.status_code == 401
