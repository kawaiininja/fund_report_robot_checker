"""BE-3（P1B-M6 / FR-M9）真实 Redis Lua EVAL 验证。

使用隔离 Redis 实例（`settings.REDIS_URL`，如 Docker `audit-redis`），仅读写
`audit:task:test-lua-*` 一次性键并在 `finally` 中删除；若无可用 Redis 则明确 skip
（skip 不计作通过）。
"""

from __future__ import annotations

import json
import uuid

import pytest
import redis

from app.core.config import settings
from app.routers.tasks import _BACKFILL_REPORT_ID_LUA


@pytest.fixture
def live_redis():
    client = redis.Redis.from_url(
        settings.REDIS_URL,
        decode_responses=True,
        socket_connect_timeout=2,
        socket_timeout=2,
    )
    try:
        client.ping()
    except redis.RedisError as exc:
        client.close()
        pytest.skip(f"真实 Redis 不可用，M6 EVAL 测试未验证: {exc}")

    created_keys: list[str] = []

    def _track(key: str) -> str:
        created_keys.append(key)
        return key

    client._track_scratch = _track  # type: ignore[attr-defined]
    try:
        yield client
    finally:
        if created_keys:
            client.delete(*created_keys)
        client.close()


def _scratch_key(live_redis) -> str:
    return live_redis._track_scratch(f"audit:task:test-lua-{uuid.uuid4()}")


def test_real_redis_lua_backfill_handles_all_variants_and_keeps_ttl(live_redis):
    new_rid = str(uuid.uuid4())
    existing_rid = str(uuid.uuid4())

    # 1. 缺失键 → -1
    missing_key = _scratch_key(live_redis)
    assert live_redis.eval(_BACKFILL_REPORT_ID_LUA, 1, missing_key, new_rid) == -1

    # 2. 损坏 JSON / 非对象 JSON → -2
    for bad_payload in ("not-json", "[1,2,3]"):
        bad_key = _scratch_key(live_redis)
        live_redis.set(bad_key, bad_payload, ex=500)
        assert live_redis.eval(_BACKFILL_REPORT_ID_LUA, 1, bad_key, new_rid) == -2
        assert live_redis.get(bad_key) == bad_payload

    # 3. 已有非空 report_id → 0 且不覆写
    owned_key = _scratch_key(live_redis)
    owned_raw = json.dumps({"task_id": "t1", "report_id": existing_rid, "stages": []})
    live_redis.set(owned_key, owned_raw, ex=500)
    assert live_redis.eval(_BACKFILL_REPORT_ID_LUA, 1, owned_key, new_rid) == 0
    assert json.loads(live_redis.get(owned_key))["report_id"] == existing_rid

    # 4. 空 JSON 对象 `{}` → 1 且保留 EX 500
    empty_key = _scratch_key(live_redis)
    live_redis.set(empty_key, "{}", ex=500)
    assert live_redis.eval(_BACKFILL_REPORT_ID_LUA, 1, empty_key, new_rid) == 1
    empty_raw = live_redis.get(empty_key)
    assert json.loads(empty_raw) == {"report_id": new_rid}
    assert 450 <= live_redis.ttl(empty_key) <= 500

    # 5. `"report_id": null` 与 `"report_id": ""` → 1，不得产生重复键且必须保留 stages:[] 与 TTL
    for initial_val in (None, ""):
        null_key = _scratch_key(live_redis)
        seed_raw = json.dumps({
            "report_id": initial_val,
            "task_id": "t-null",
            "status": "running",
            "stages": [],
        })
        live_redis.set(null_key, seed_raw, ex=500)
        code = live_redis.eval(_BACKFILL_REPORT_ID_LUA, 1, null_key, new_rid)
        assert code == 1
        raw = live_redis.get(null_key)
        assert raw.count('"report_id"') == 1, f"存在重复 report_id 键: {raw}"
        parsed = json.loads(raw)
        assert parsed["report_id"] == new_rid
        assert parsed["stages"] == []
        assert parsed["status"] == "running"
        assert 450 <= live_redis.ttl(null_key) <= 500

    # 6. 非空 stages 数组同样不得被破坏，且保留 TTL
    populated_key = _scratch_key(live_redis)
    live_redis.set(
        populated_key,
        json.dumps({
            "report_id": None,
            "task_id": "t-pop",
            "status": "running",
            "stages": [{"name": "parse", "progress": 0.5}],
        }),
        ex=500,
    )
    assert live_redis.eval(_BACKFILL_REPORT_ID_LUA, 1, populated_key, new_rid) == 1
    pop_raw = live_redis.get(populated_key)
    assert pop_raw.count('"report_id"') == 1
    pop_parsed = json.loads(pop_raw)
    assert pop_parsed["report_id"] == new_rid
    assert pop_parsed["stages"] == [{"name": "parse", "progress": 0.5}]
    assert 450 <= live_redis.ttl(populated_key) <= 500
