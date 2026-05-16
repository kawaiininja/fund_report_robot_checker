"""认证接口测试"""

import pytest
from tests.conftest import seed_user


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
