"""Scoped 集成 API Key 双轨鉴权、管理/自助路由、实时失效与限流测试。

约束：
- 所有限流用例 monkeypatch `app.core.redis_client.get_redis`（rate_limiter.hit()
  内部懒导入该名字），不触碰本地真实 Redis。
- 测试只使用 `generate_api_key()` 生成的本地一次性 Key，绝不使用真实凭据。
"""

import hashlib
import json
import logging
import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app.core.config import settings
from app.core.data_access import require_fund_code_access
from app.core.security import (
    assert_force_rerun_allowed,
    create_access_token,
    require_scope,
)
from app.models.models import AuditLog, IntegrationApiKey, User
from app.services.api_key_service import (
    ALL_SCOPES,
    SCOPE_MIN_LEVEL,
    SELF_SERVICE_SCOPES,
    effective_scopes,
    generate_api_key,
    hash_api_key,
)
from app.services.integration_urls import build_workbench_url
from tests.conftest import seed_user

HEALTH = "/api/v1/integration/health"


class FakeRedis:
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


@pytest.fixture(autouse=True)
def fake_redis(monkeypatch):
    """本模块所有请求都走内存限流桶，避免访问/污染本地 Redis。"""
    fake = FakeRedis()
    monkeypatch.setattr("app.core.redis_client.get_redis", lambda: fake)
    return fake


def _aware(value: datetime | None) -> datetime:
    assert value is not None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value


def _bearer(raw_key: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {raw_key}"}


def _seed_key(
    db,
    user,
    scopes,
    *,
    name: str = "测试密钥",
    expires_in_days: int = 30,
    revoked: bool = False,
):
    raw_key, prefix, digest = generate_api_key()
    key = IntegrationApiKey(
        user_id=user.id,
        name=name,
        key_prefix=prefix,
        key_hash=digest,
        scopes=list(scopes),
        expires_at=datetime.now(timezone.utc) + timedelta(days=expires_in_days),
        revoked_at=datetime.now(timezone.utc) if revoked else None,
        created_by=user.id,
    )
    db.add(key)
    db.commit()
    return raw_key, key


# ---------------------------------------------------------------------------
# 真实认证链 / 实时失效
# ---------------------------------------------------------------------------


def test_revocation_user_disable_and_scope_changes_take_effect_next_request(
    db, unauthenticated_client
):
    user = seed_user(db, username="scoped-reviewer", role="reviewer", allowed_fund_codes=None)
    raw, prefix, digest = generate_api_key()
    key = IntegrationApiKey(
        user_id=user.id, name="本机复核", key_prefix=prefix, key_hash=digest,
        scopes=["reports:read"], expires_at=datetime.now(timezone.utc) + timedelta(days=30),
        created_by=user.id,
    )
    db.add(key)
    db.commit()
    headers = {"Authorization": f"Bearer {raw}"}
    assert unauthenticated_client.get("/api/v1/integration/health", headers=headers).status_code == 403
    key.scopes = ["metrics:read", "reports:read"]
    db.commit()
    assert unauthenticated_client.get("/api/v1/integration/health", headers=headers).status_code == 200
    key.revoked_at = datetime.now(timezone.utc)
    db.commit()
    denied = unauthenticated_client.get("/api/v1/integration/health", headers=headers)
    assert denied.status_code == 401
    assert denied.json()["code"] == "INVALID_API_KEY"


def test_user_disable_takes_effect_next_request(db, unauthenticated_client):
    user = seed_user(db, username="disable-target", role="reviewer")
    raw_key, _ = _seed_key(db, user, ["metrics:read"])
    assert unauthenticated_client.get(HEALTH, headers=_bearer(raw_key)).status_code == 200
    user.is_active = False
    db.commit()
    denied = unauthenticated_client.get(HEALTH, headers=_bearer(raw_key))
    assert denied.status_code == 403
    assert denied.json()["code"] == "USER_INACTIVE"


def test_missing_bearer_token_returns_unified_envelope(unauthenticated_client):
    resp = unauthenticated_client.get(HEALTH)
    assert resp.status_code == 401
    body = resp.json()
    assert body == {"ok": False, "code": "NOT_AUTHENTICATED", "error": "缺少认证凭据"}
    assert resp.headers.get("www-authenticate") == "Bearer"


def test_invalid_revoked_and_expired_keys_are_invalid_api_key(db, unauthenticated_client):
    user = seed_user(db, username="invalid-key-user", role="reviewer")

    unknown = unauthenticated_client.get(HEALTH, headers=_bearer("haw_ak_not-a-real-key"))
    assert unknown.status_code == 401
    assert unknown.json()["code"] == "INVALID_API_KEY"

    raw_revoked, _ = _seed_key(db, user, ["metrics:read"], revoked=True)
    revoked = unauthenticated_client.get(HEALTH, headers=_bearer(raw_revoked))
    assert revoked.status_code == 401
    assert revoked.json()["code"] == "INVALID_API_KEY"

    raw_expired, _ = _seed_key(db, user, ["metrics:read"], expires_in_days=-1)
    expired = unauthenticated_client.get(HEALTH, headers=_bearer(raw_expired))
    assert expired.status_code == 401
    assert expired.json()["code"] == "INVALID_API_KEY"


def test_revoked_and_expired_keys_share_uniform_401_and_structured_log(
    db, unauthenticated_client, caplog
):
    """FR-M2：吊销/过期对外 401 完全一致；内部日志只记 key_prefix 与失效原因。"""
    user = seed_user(db, username="uniform-invalid-key", role="reviewer")
    raw_revoked, revoked_key = _seed_key(db, user, ["metrics:read"], revoked=True)
    raw_expired, expired_key = _seed_key(db, user, ["metrics:read"], expires_in_days=-1)

    with caplog.at_level(logging.WARNING, logger="app.services.api_key_service"):
        revoked = unauthenticated_client.get(HEALTH, headers=_bearer(raw_revoked))
        expired = unauthenticated_client.get(HEALTH, headers=_bearer(raw_expired))

    expected = {"ok": False, "code": "INVALID_API_KEY", "error": "API Key 无效或已失效"}
    assert revoked.status_code == 401
    assert expired.status_code == 401
    assert revoked.json() == expired.json() == expected
    assert revoked.content == expired.content, "吊销/过期响应必须逐字节一致（防 oracle）"

    assert f"key_prefix={revoked_key.key_prefix}" in caplog.text
    assert f"key_prefix={expired_key.key_prefix}" in caplog.text
    assert "reason=revoked" in caplog.text
    assert "reason=expired" in caplog.text
    assert raw_revoked not in caplog.text
    assert raw_expired not in caplog.text


def test_insufficient_scope_returns_forbidden_scope_envelope(db, unauthenticated_client):
    user = seed_user(db, username="scope-short", role="reviewer")
    raw_key, _ = _seed_key(db, user, ["reports:read"])
    resp = unauthenticated_client.get(HEALTH, headers=_bearer(raw_key))
    assert resp.status_code == 403
    body = resp.json()
    assert body["ok"] is False
    assert body["code"] == "FORBIDDEN_SCOPE"


def test_pure_jwt_reaches_integration_health(db, unauthenticated_client, monkeypatch):
    user = seed_user(db, username="jwt-health", role="auditor")
    token = create_access_token({"sub": str(user.id), "role": user.role})
    monkeypatch.setattr(settings, "SERVER_ZERO_LLM_MODE", False)
    resp = unauthenticated_client.get(HEALTH, headers=_bearer(token))
    assert resp.status_code == 200
    # Phase 1b Task 5 扩展了 health 字段（UFA/修订号/禁用词/扫描器），
    # 本用例只钉纯 JWT 认证语义与 llm_mode；完整字段契约见 test_phase1b_health_evidence_brief.py。
    assert resp.json()["result"]["llm_mode"] == "standard"
    monkeypatch.setattr(settings, "SERVER_ZERO_LLM_MODE", True)
    resp = unauthenticated_client.get(HEALTH, headers=_bearer(token))
    assert resp.json()["result"]["llm_mode"] == "zero_llm"


def test_scoped_api_key_rejected_on_non_integration_routes(db, unauthenticated_client):
    admin_user = seed_user(db, username="ak-admin", role="admin")
    raw_key, _ = _seed_key(db, admin_user, ["metrics:read"])
    headers = _bearer(raw_key)
    # 绑定 admin 且仅含 metrics:read 的 Key 也绝不可越权调用非集成端点
    assert unauthenticated_client.get("/api/auth/me", headers=headers).status_code == 401
    assert unauthenticated_client.get("/api/admin/api-keys", headers=headers).status_code == 401
    assert unauthenticated_client.delete("/api/reports/clear-all", headers=headers).status_code == 401
    assert (
        unauthenticated_client.post(
            "/api/auth/api-keys",
            headers=headers,
            json={"name": "越权", "scopes": ["metrics:read"], "expires_in_days": 1},
        ).status_code
        == 401
    )


# ---------------------------------------------------------------------------
# Scope 常量与 effective_scopes / require_scope / 基金访问直接单测
# ---------------------------------------------------------------------------


def test_scope_constants_match_contract():
    level1 = {"metrics:read", "reports:audit", "reports:read", "evidence:read"}
    assert ALL_SCOPES == level1 | {"issues:write_external", "memory:read"}
    assert SELF_SERVICE_SCOPES == level1
    assert SCOPE_MIN_LEVEL == {
        "metrics:read": 1,
        "reports:audit": 1,
        "reports:read": 1,
        "evidence:read": 1,
        "issues:write_external": 2,
        "memory:read": 3,
    }


def test_effective_scopes_pure_jwt_follows_role_hierarchy():
    level1 = {"metrics:read", "reports:audit", "reports:read", "evidence:read"}
    assert effective_scopes(SimpleNamespace(role="auditor")) == level1
    assert effective_scopes(SimpleNamespace(role="fund_accountant")) == level1
    assert effective_scopes(SimpleNamespace(role="reviewer")) == level1 | {"issues:write_external"}
    assert effective_scopes(SimpleNamespace(role="rule_admin")) == ALL_SCOPES
    assert effective_scopes(SimpleNamespace(role="admin")) == ALL_SCOPES
    assert effective_scopes(SimpleNamespace(role="unknown-role")) == set()


def test_effective_scopes_intersects_key_and_uses_current_role():
    reviewer = SimpleNamespace(role="reviewer")
    key = SimpleNamespace(scopes=["reports:read", "memory:read"])
    assert effective_scopes(reviewer, key) == {"reports:read"}

    # 角色降级后即使 Key 里仍带高权限 Scope，运行时交集立即收缩
    auditor = SimpleNamespace(role="auditor")
    key_with_high_scope = SimpleNamespace(scopes=["issues:write_external", "metrics:read"])
    assert effective_scopes(auditor, key_with_high_scope) == {"metrics:read"}


async def test_require_scope_enforces_min_levels_directly():
    def request_with(api_key):
        return SimpleNamespace(state=SimpleNamespace(api_key=api_key))

    rule_admin = SimpleNamespace(role="rule_admin", id=uuid.uuid4())
    assert await require_scope("memory:read")(request=request_with(None), user=rule_admin) is rule_admin

    reviewer = SimpleNamespace(role="reviewer", id=uuid.uuid4())
    for scope in ("memory:read",):
        with pytest.raises(HTTPException) as exc_info:
            await require_scope(scope)(request=request_with(None), user=reviewer)
        assert exc_info.value.status_code == 403
        assert exc_info.value.detail["code"] == "FORBIDDEN_SCOPE"

    auditor = SimpleNamespace(role="auditor", id=uuid.uuid4())
    with pytest.raises(HTTPException) as exc_info:
        await require_scope("issues:write_external")(request=request_with(None), user=auditor)
    assert exc_info.value.detail["code"] == "FORBIDDEN_SCOPE"
    assert (
        await require_scope("issues:write_external")(request=request_with(None), user=reviewer)
        is reviewer
    )

    # API Key 收窄后，即使是 reviewer 也不能拿到 Key 之外的 Scope
    narrowed = SimpleNamespace(scopes=["reports:read"])
    with pytest.raises(HTTPException) as exc_info:
        await require_scope("issues:write_external")(request=request_with(narrowed), user=reviewer)
    assert exc_info.value.status_code == 403
    assert exc_info.value.detail["code"] == "FORBIDDEN_SCOPE"


def test_fund_access_helper_scopes_by_allowed_codes():
    auditor = SimpleNamespace(role="auditor", allowed_fund_codes=["040008"])
    require_fund_code_access(auditor, "040008")  # 白名单内不抛
    with pytest.raises(HTTPException) as exc_info:
        require_fund_code_access(auditor, "000001")
    assert exc_info.value.status_code == 403
    assert exc_info.value.detail["code"] == "FORBIDDEN_FUND"

    reviewer = SimpleNamespace(role="reviewer", allowed_fund_codes=None)
    require_fund_code_access(reviewer, "000001")  # 不受限角色放行


def test_assert_force_rerun_allowed_requires_rule_admin():
    reviewer = SimpleNamespace(role="reviewer")
    assert_force_rerun_allowed(reviewer, False)  # 非强制不校验
    with pytest.raises(HTTPException) as exc_info:
        assert_force_rerun_allowed(reviewer, True)
    assert exc_info.value.status_code == 403
    assert exc_info.value.detail["code"] == "FORCE_RERUN_FORBIDDEN"
    assert_force_rerun_allowed(SimpleNamespace(role="rule_admin"), True)
    assert_force_rerun_allowed(SimpleNamespace(role="admin"), True)


# ---------------------------------------------------------------------------
# Key 生成 / 限流 / last_used_at 节流
# ---------------------------------------------------------------------------


def test_generate_api_key_prefix_and_sha256_contract():
    raw_key, prefix, digest = generate_api_key()
    assert raw_key.startswith("haw_ak_")
    assert len(raw_key) > len("haw_ak_")
    assert prefix == raw_key[:12]
    assert len(digest) == 64
    assert digest == hashlib.sha256(raw_key.encode("utf-8")).hexdigest()
    assert digest == hash_api_key(raw_key)


def test_rate_limit_is_per_key_and_61st_rejected(db, unauthenticated_client, fake_redis):
    user = seed_user(db, username="rate-limit-user", role="auditor")
    raw_a, key_a = _seed_key(db, user, ["metrics:read"], name="桶A")
    raw_b, key_b = _seed_key(db, user, ["metrics:read"], name="桶B")

    # 两个 Key 各 60 次全部通过，桶互相隔离
    for label, raw_key in (("A", raw_a), ("B", raw_b)):
        for attempt in range(60):
            resp = unauthenticated_client.get(HEALTH, headers=_bearer(raw_key))
            assert resp.status_code == 200, (
                f"Key {label} 第 {attempt + 1} 次请求被拒绝: {resp.text}"
            )

    for label, raw_key in (("A", raw_a), ("B", raw_b)):
        limited = unauthenticated_client.get(HEALTH, headers=_bearer(raw_key))
        assert limited.status_code == 429, f"Key {label} 第 61 次请求应被限流"
        assert limited.json()["code"] == "RATE_LIMITED"
        assert limited.headers.get("Retry-After")

    assert len(fake_redis.buckets[f"rate_limit:integration:{key_a.id}"]) == 60
    assert len(fake_redis.buckets[f"rate_limit:integration:{key_b.id}"]) == 60


def test_last_used_at_updates_at_most_every_300_seconds(db, unauthenticated_client):
    user = seed_user(db, username="last-used-user", role="auditor")
    raw_key, key = _seed_key(db, user, ["metrics:read"])
    headers = _bearer(raw_key)

    assert unauthenticated_client.get(HEALTH, headers=headers).status_code == 200
    db.expire_all()
    first = db.query(IntegrationApiKey).filter(IntegrationApiKey.id == key.id).one()
    assert first.last_used_at is not None
    assert first.last_used_ip == "testclient"
    first_used_at = first.last_used_at

    # 300 秒内第二次请求不更新
    assert unauthenticated_client.get(HEALTH, headers=headers).status_code == 200
    db.expire_all()
    second = db.query(IntegrationApiKey).filter(IntegrationApiKey.id == key.id).one()
    assert second.last_used_at == first_used_at

    # 超过 300 秒后再请求会更新
    stale = datetime.now(timezone.utc) - timedelta(seconds=301)
    db.query(IntegrationApiKey).filter(IntegrationApiKey.id == key.id).update(
        {"last_used_at": stale}
    )
    db.commit()
    assert unauthenticated_client.get(HEALTH, headers=headers).status_code == 200
    db.expire_all()
    third = db.query(IntegrationApiKey).filter(IntegrationApiKey.id == key.id).one()
    assert _aware(third.last_used_at) > _aware(stale)


# ---------------------------------------------------------------------------
# 管理端 /api/admin/api-keys
# ---------------------------------------------------------------------------


def test_admin_create_returns_raw_key_once_and_writes_audit(db, client):
    target = seed_user(db, username="create-target", role="reviewer")
    resp = client.post(
        "/api/admin/api-keys",
        json={
            "user_id": str(target.id),
            "name": "本机复核",
            "scopes": ["reports:read", "metrics:read"],
        },
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()
    raw_key = data["raw_key"]
    assert raw_key.startswith("haw_ak_")
    assert data["key_prefix"] == raw_key[:12]
    assert data["user_id"] == str(target.id)
    assert data["scopes"] == ["reports:read", "metrics:read"]
    assert data["revoked_at"] is None

    # 缺省 90 天过期
    expires_at = _aware(datetime.fromisoformat(data["expires_at"]))
    assert abs((expires_at - datetime.now(timezone.utc)) - timedelta(days=90)) < timedelta(hours=1)

    row = db.query(IntegrationApiKey).filter(IntegrationApiKey.id == uuid.UUID(data["id"])).one()
    assert row.key_hash == hash_api_key(raw_key)
    assert len(row.key_hash) == 64
    assert row.user_id == target.id
    assert raw_key not in {row.key_prefix, row.key_hash, row.name}

    log = db.query(AuditLog).filter(AuditLog.action == "create_api_key").one()
    assert log.target_type == "api_key"
    assert log.target_id == data["id"]
    assert log.new_value["key_prefix"] == data["key_prefix"]
    assert log.new_value["scopes"] == ["reports:read", "metrics:read"]
    assert log.new_value["channel"] == "admin"
    assert log.new_value["target_user_id"] == str(target.id)
    assert raw_key not in json.dumps(log.new_value, ensure_ascii=False)

    # 列表只展示元数据，绝不回显 raw_key / key_hash
    listed = client.get("/api/admin/api-keys")
    assert listed.status_code == 200
    payload = listed.json()
    assert payload["total"] >= 1
    item = next(i for i in payload["items"] if i["id"] == data["id"])
    assert "raw_key" not in item
    assert "key_hash" not in item


def test_admin_list_paginates_keys(db, client):
    for index in range(3):
        user = seed_user(db, username=f"page-target-{index}", role="auditor")
        _seed_key(db, user, ["metrics:read"])

    resp = client.get("/api/admin/api-keys?page=2&page_size=1")

    assert resp.status_code == 200, resp.text
    payload = resp.json()
    assert payload["total"] == 3
    assert payload["page"] == 2
    assert payload["page_size"] == 1
    assert len(payload["items"]) == 1


def test_admin_list_eager_loads_usernames_without_n_plus_one(db, client):
    from sqlalchemy import event

    for index in range(3):
        user = seed_user(db, username=f"eager-target-{index}", role="auditor")
        _seed_key(db, user, ["metrics:read"])

    statements = []

    def capture_sql(_conn, _cursor, statement, _parameters, _context, _executemany):
        statements.append(statement)

    event.listen(db.get_bind(), "before_cursor_execute", capture_sql)
    try:
        resp = client.get("/api/admin/api-keys")
    finally:
        event.remove(db.get_bind(), "before_cursor_execute", capture_sql)

    assert resp.status_code == 200, resp.text
    selects = [sql for sql in statements if sql.lstrip().upper().startswith("SELECT")]
    assert len(selects) == 2, "列表应只执行 count 与 joinedload 两条 SELECT"


def test_admin_create_accepts_explicit_null_and_365_days(db, client):
    target = seed_user(db, username="expiry-target", role="auditor")
    base = {"user_id": str(target.id), "name": "过期策略", "scopes": ["metrics:read"]}

    no_expiry = client.post("/api/admin/api-keys", json={**base, "expires_in_days": None})
    assert no_expiry.status_code == 200, no_expiry.text
    assert no_expiry.json()["expires_at"] is None

    year = client.post("/api/admin/api-keys", json={**base, "expires_in_days": 365})
    assert year.status_code == 200, year.text
    expires_at = _aware(datetime.fromisoformat(year.json()["expires_at"]))
    assert abs((expires_at - datetime.now(timezone.utc)) - timedelta(days=365)) < timedelta(hours=1)


@pytest.mark.parametrize(
    "override,expected_status,expected_code",
    [
        ({"user_id": "not-a-uuid"}, 422, None),
        ({"name": "   "}, 422, None),
        ({"expires_in_days": True}, 422, None),
        ({"expires_in_days": 0}, 422, None),
        ({"expires_in_days": 366}, 422, None),
        ({"scopes": []}, 400, "INVALID_SCOPES"),
        ({"scopes": ["metrics:read", "bogus:scope"]}, 400, "INVALID_SCOPES"),
    ],
)
def test_admin_create_rejects_invalid_payloads(
    db, client, override, expected_status, expected_code
):
    target = seed_user(db, username="invalid-payload-target", role="admin")
    body = {"user_id": str(target.id), "name": "坏请求", "scopes": ["metrics:read"]}
    body.update(override)
    resp = client.post("/api/admin/api-keys", json=body)
    assert resp.status_code == expected_status, resp.text
    if expected_code:
        assert resp.json()["detail"]["code"] == expected_code


@pytest.mark.parametrize("bad_scope", ["issues:write_external", "memory:read"])
def test_admin_create_rejects_scopes_above_target_role(db, client, bad_scope):
    target = seed_user(db, username="low-level-target", role="auditor")
    resp = client.post(
        "/api/admin/api-keys",
        json={"user_id": str(target.id), "name": "越级", "scopes": [bad_scope]},
    )
    assert resp.status_code == 403
    assert resp.json()["detail"]["code"] == "SCOPE_EXCEEDS_ROLE"


def test_admin_create_allows_scopes_within_reviewer_role(db, client):
    reviewer = seed_user(db, username="reviewer-target", role="reviewer")
    resp = client.post(
        "/api/admin/api-keys",
        json={
            "user_id": str(reviewer.id),
            "name": "复核回写",
            "scopes": ["issues:write_external", "reports:read"],
        },
    )
    assert resp.status_code == 200, resp.text

    rule_admin = seed_user(db, username="rule-admin-target", role="rule_admin")
    resp = client.post(
        "/api/admin/api-keys",
        json={"user_id": str(rule_admin.id), "name": "记忆导出", "scopes": ["memory:read"]},
    )
    assert resp.status_code == 200, resp.text


def test_admin_create_rejects_unknown_or_inactive_target(db, client):
    unknown = client.post(
        "/api/admin/api-keys",
        json={"user_id": str(uuid.uuid4()), "name": "幽灵", "scopes": ["metrics:read"]},
    )
    assert unknown.status_code == 404
    assert unknown.json()["detail"]["code"] == "USER_NOT_FOUND"

    inactive = seed_user(db, username="inactive-target", role="auditor")
    inactive.is_active = False
    db.commit()
    resp = client.post(
        "/api/admin/api-keys",
        json={"user_id": str(inactive.id), "name": "停用", "scopes": ["metrics:read"]},
    )
    assert resp.status_code == 400
    assert resp.json()["detail"]["code"] == "USER_INACTIVE"


def test_non_admin_cannot_manage_api_keys(db, reviewer_client):
    target = seed_user(db, username="non-admin-target", role="auditor")
    assert reviewer_client.get("/api/admin/api-keys").status_code == 403
    resp = reviewer_client.post(
        "/api/admin/api-keys",
        json={"user_id": str(target.id), "name": "越权", "scopes": ["metrics:read"]},
    )
    assert resp.status_code == 403
    assert resp.json()["detail"]["code"] == "FORBIDDEN"


def test_admin_revoke_writes_audit_and_kills_key_in_realtime(db, client):
    target = seed_user(db, username="revoke-target", role="admin")
    created = client.post(
        "/api/admin/api-keys",
        json={
            "user_id": str(target.id),
            "name": "待吊销",
            "scopes": ["metrics:read"],
            "expires_in_days": 30,
        },
    )
    assert created.status_code == 200, created.text
    data = created.json()
    raw_key = data["raw_key"]
    headers = _bearer(raw_key)
    assert client.get(HEALTH, headers=headers).status_code == 200

    revoked = client.post(f"/api/admin/api-keys/{data['id']}/revoke")
    assert revoked.status_code == 200, revoked.text
    revoked_body = revoked.json()
    assert revoked_body["revoked_at"] is not None
    assert "raw_key" not in revoked_body

    denied = client.get(HEALTH, headers=headers)
    assert denied.status_code == 401
    assert denied.json()["code"] == "INVALID_API_KEY"

    log = db.query(AuditLog).filter(AuditLog.action == "revoke_api_key").one()
    assert log.target_type == "api_key"
    assert log.target_id == data["id"]
    assert raw_key not in json.dumps(log.new_value, ensure_ascii=False)

    assert client.post(f"/api/admin/api-keys/{uuid.uuid4()}/revoke").status_code == 404
    assert client.post("/api/admin/api-keys/not-a-uuid/revoke").status_code == 422
    assert client.post(f"/api/admin/api-keys/{data['id']}/revoke").status_code == 400


# ---------------------------------------------------------------------------
# 自助 POST /api/auth/api-keys
# ---------------------------------------------------------------------------


def test_self_service_disabled_by_default(db, reviewer_client, monkeypatch):
    monkeypatch.setattr(settings, "ALLOW_SELF_SERVICE_API_KEYS", False)
    resp = reviewer_client.post(
        "/api/auth/api-keys",
        json={"name": "自助", "scopes": ["metrics:read"], "expires_in_days": 30},
    )
    assert resp.status_code == 403
    assert resp.json()["detail"]["code"] == "SELF_SERVICE_DISABLED"


def test_self_service_issues_limited_key(db, reviewer_client, monkeypatch):
    monkeypatch.setattr(settings, "ALLOW_SELF_SERVICE_API_KEYS", True)
    resp = reviewer_client.post(
        "/api/auth/api-keys",
        json={
            "name": "自助本机",
            "scopes": ["metrics:read", "reports:read"],
            "expires_in_days": 30,
        },
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()
    raw_key = data["raw_key"]
    assert raw_key.startswith("haw_ak_")

    row = db.query(IntegrationApiKey).filter(IntegrationApiKey.id == uuid.UUID(data["id"])).one()
    me = db.query(User).filter(User.username == "reviewer_test").one()
    assert row.user_id == me.id  # 只能为本人签发
    assert row.scopes == ["metrics:read", "reports:read"]
    assert row.key_hash == hash_api_key(raw_key)
    assert abs(
        (_aware(row.expires_at) - datetime.now(timezone.utc)) - timedelta(days=30)
    ) < timedelta(hours=1)

    # 新 Key 立即可用
    assert reviewer_client.get(HEALTH, headers=_bearer(raw_key)).status_code == 200

    log = db.query(AuditLog).filter(AuditLog.action == "create_api_key").one()
    assert log.target_type == "api_key"
    assert log.target_id == data["id"]
    assert log.new_value["channel"] == "self_service"
    assert log.new_value["target_user_id"] == str(me.id)
    assert raw_key not in json.dumps(log.new_value, ensure_ascii=False)


@pytest.mark.parametrize(
    "scopes",
    [
        [],
        ["issues:write_external"],
        ["memory:read"],
        ["metrics:read", "bogus:scope"],
    ],
)
def test_self_service_rejects_privileged_or_empty_scopes(
    db, reviewer_client, monkeypatch, scopes
):
    monkeypatch.setattr(settings, "ALLOW_SELF_SERVICE_API_KEYS", True)
    resp = reviewer_client.post(
        "/api/auth/api-keys",
        json={"name": "越级", "scopes": scopes, "expires_in_days": 30},
    )
    assert resp.status_code == 400
    assert resp.json()["detail"]["code"] == "INVALID_SCOPES"


@pytest.mark.parametrize("expires", [None, True, 0, 91, 1.5])
def test_self_service_rejects_invalid_expires_in_days(
    db, reviewer_client, monkeypatch, expires
):
    monkeypatch.setattr(settings, "ALLOW_SELF_SERVICE_API_KEYS", True)
    resp = reviewer_client.post(
        "/api/auth/api-keys",
        json={"name": "时长", "scopes": ["metrics:read"], "expires_in_days": expires},
    )
    assert resp.status_code == 422


def test_self_service_rejects_blank_name(db, reviewer_client, monkeypatch):
    monkeypatch.setattr(settings, "ALLOW_SELF_SERVICE_API_KEYS", True)
    resp = reviewer_client.post(
        "/api/auth/api-keys",
        json={"name": "\t\n", "scopes": ["metrics:read"], "expires_in_days": 30},
    )
    assert resp.status_code == 422


# ---------------------------------------------------------------------------
# build_workbench_url
# ---------------------------------------------------------------------------


def test_build_workbench_url_uses_configured_base(monkeypatch):
    monkeypatch.setattr(settings, "INTEGRATION_WEB_BASE_URL", " https://workbench.example.com/ ")
    monkeypatch.setattr(settings, "APP_DEBUG", False)
    assert build_workbench_url("r1") == "https://workbench.example.com/audit/r1"
    assert (
        build_workbench_url("r1", "i9")
        == "https://workbench.example.com/audit/r1?issueId=i9"
    )


def test_build_workbench_url_rejects_invalid_config(monkeypatch):
    monkeypatch.setattr(settings, "APP_DEBUG", True)
    for bad in (
        "ftp://workbench.example.com",
        "workbench.example.com",
        "https://",
        "https://user:pass@workbench.example.com",
        "https://workbench.example.com/base?x=1",
        "https://workbench.example.com/base#fragment",
    ):
        monkeypatch.setattr(settings, "INTEGRATION_WEB_BASE_URL", bad)
        assert build_workbench_url("r1") is None


def test_build_workbench_url_percent_encodes_path_and_query_ids(monkeypatch):
    monkeypatch.setattr(settings, "INTEGRATION_WEB_BASE_URL", "https://workbench.example.com")
    monkeypatch.setattr(settings, "APP_DEBUG", False)
    assert build_workbench_url("r/1?", "i?#/") == (
        "https://workbench.example.com/audit/r%2F1%3F?issueId=i%3F%23%2F"
    )


def test_build_workbench_url_falls_back_only_in_debug(monkeypatch):
    monkeypatch.setattr(settings, "INTEGRATION_WEB_BASE_URL", "")
    monkeypatch.setattr(settings, "APP_DEBUG", False)
    assert build_workbench_url("r1") is None

    monkeypatch.setattr(settings, "APP_DEBUG", True)
    assert build_workbench_url("r1") == "http://localhost:5173/audit/r1"
    assert (
        build_workbench_url("r1", "i2")
        == "http://localhost:5173/audit/r1?issueId=i2"
    )
