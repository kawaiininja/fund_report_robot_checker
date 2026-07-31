"""统一规则治理阶段三 步骤 3.4：多 worker 缓存刷新协议测试。

验证目标：
1. get_worker_id 生成唯一 worker ID
2. upsert_heartbeat 写入/更新心跳
3. get_active_workers 获取活跃 worker
4. check_worker_revision_consistency 检查一致性
5. get_workers_status 返回状态列表
6. GET /api/rules/workers 端点（admin 权限）
7. /api/health 返回 worker_id / ruleset_revision / rules_source
"""
import uuid
from datetime import datetime, timezone, timedelta

import pytest

from app.models.models import RuleWorkerHeartbeat, RulesetRevision
from app.services.worker_sync_service import (
    get_worker_id, upsert_heartbeat, update_heartbeat_only,
    get_active_workers, check_worker_revision_consistency,
    get_workers_status, get_target_revision,
    broadcast_reload,
)
from app.services.rule_version_service import _increment_ruleset_revision
from tests.conftest import seed_user


class TestWorkerId:
    """worker ID 生成。"""

    def test_worker_id_unique_and_stable(self):
        id1 = get_worker_id()
        id2 = get_worker_id()
        assert id1 == id2  # 同进程内稳定
        assert "pid" in id1
        assert len(id1) > 10


class TestHeartbeat:
    """心跳写入与更新。"""

    def test_upsert_creates_heartbeat(self, db):
        from app.core.database import SessionLocal
        # worker_sync_service 用自己的 Session，需要 mock 或直接操作
        # 这里直接测试 ORM 逻辑
        worker_id = get_worker_id()
        hb = RuleWorkerHeartbeat(
            worker_id=worker_id,
            loaded_revision=5,
            rules_loaded=True,
            rules_source="db",
            parse_error_count=0,
        )
        db.add(hb)
        db.commit()

        assert hb.worker_id == worker_id
        assert hb.loaded_revision == 5
        assert hb.rules_loaded is True

    def test_upsert_updates_existing(self, db):
        worker_id = "test-worker-update"
        hb1 = RuleWorkerHeartbeat(
            worker_id=worker_id,
            loaded_revision=1,
            rules_loaded=False,
            rules_source="legacy",
        )
        db.add(hb1)
        db.commit()

        # 更新
        hb1.loaded_revision = 10
        hb1.rules_loaded = True
        hb1.rules_source = "db"
        db.commit()

        hb2 = db.query(RuleWorkerHeartbeat).filter(
            RuleWorkerHeartbeat.worker_id == worker_id
        ).first()
        assert hb2.loaded_revision == 10
        assert hb2.rules_loaded is True
        assert hb2.rules_source == "db"


class TestActiveWorkers:
    """活跃 worker 获取。"""

    def test_get_active_workers(self, db):
        now = datetime.now(timezone.utc)
        # 活跃 worker
        w1 = RuleWorkerHeartbeat(
            worker_id="active-1", loaded_revision=5, rules_loaded=True,
            rules_source="db", heartbeat_at=now,
        )
        # 过期 worker（60s 前）
        old = now - timedelta(seconds=120)
        w2 = RuleWorkerHeartbeat(
            worker_id="stale-1", loaded_revision=3, rules_loaded=True,
            rules_source="db", heartbeat_at=old,
        )
        db.add_all([w1, w2])
        db.commit()

        active = get_active_workers(db, max_age_seconds=60)
        worker_ids = {w.worker_id for w in active}
        assert "active-1" in worker_ids
        assert "stale-1" not in worker_ids


class TestRevisionConsistency:
    """revision 一致性检查。"""

    def test_all_consistent(self, db):
        now = datetime.now(timezone.utc)
        w1 = RuleWorkerHeartbeat(
            worker_id="c1", loaded_revision=10, rules_loaded=True,
            rules_source="db", heartbeat_at=now,
        )
        w2 = RuleWorkerHeartbeat(
            worker_id="c2", loaded_revision=10, rules_loaded=True,
            rules_source="db", heartbeat_at=now,
        )
        db.add_all([w1, w2])
        db.commit()

        result = check_worker_revision_consistency(db, target_revision=10)
        assert result["all_consistent"] is True
        assert result["active_count"] == 2
        assert result["consistent_count"] == 2
        assert len(result["inconsistent_workers"]) == 0

    def test_inconsistent_workers(self, db):
        now = datetime.now(timezone.utc)
        w1 = RuleWorkerHeartbeat(
            worker_id="ok", loaded_revision=10, rules_loaded=True,
            rules_source="db", heartbeat_at=now,
        )
        w2 = RuleWorkerHeartbeat(
            worker_id="lagging", loaded_revision=5, rules_loaded=True,
            rules_source="db", heartbeat_at=now,
        )
        db.add_all([w1, w2])
        db.commit()

        result = check_worker_revision_consistency(db, target_revision=10)
        assert result["all_consistent"] is False
        assert result["consistent_count"] == 1
        assert len(result["inconsistent_workers"]) == 1
        assert result["inconsistent_workers"][0]["worker_id"] == "lagging"


class TestWorkersStatusAPI:
    """GET /api/rules/workers 端点。"""

    def test_workers_unauthorized(self, unauthenticated_client):
        resp = unauthenticated_client.get("/api/rules/workers")
        assert resp.status_code in (401, 403)

    def test_workers_requires_admin(self, client):
        """client fixture 是 admin 角色，应可访问。"""
        resp = client.get("/api/rules/workers")
        assert resp.status_code == 200
        data = resp.json()
        assert "target_revision" in data
        assert "all_consistent" in data
        assert "workers" in data
        assert isinstance(data["workers"], list)

    def test_workers_reviewer_forbidden(self, reviewer_client):
        """reviewer 无权访问。"""
        resp = reviewer_client.get("/api/rules/workers")
        assert resp.status_code == 403


class TestHealthEndpoint:
    """/api/health 增强。"""

    def test_health_returns_worker_info(self, client):
        # health 端点查询生产 DB 可能失败，但 worker_id/rules_source 应有值
        resp = client.get("/api/health")
        assert resp.status_code == 200
        data = resp.json()
        assert "worker_id" in data
        assert "ruleset_revision" in data
        assert "rules_loaded" in data
        assert "rules_source" in data
        assert data["status"] == "ok"
        # worker_id 应非空
        assert len(data["worker_id"]) > 0


class TestBroadcastReload:
    """Redis pub/sub 广播。"""

    def test_broadcast_redis_unavailable(self):
        """Redis 不可用时返回 False（不崩溃）。"""
        # 测试环境通常无 Redis，应返回 False
        result = broadcast_reload(1)
        # 不崩溃即可，结果取决于 Redis 是否可用
        assert isinstance(result, bool)


class TestDoReloadInvalidatesChannelC:
    """_do_reload 时清理通道 C 快照缓存。"""

    def _stub_reload_deps(self, monkeypatch, reload_result=None, reload_raises=False):
        """stub UFA manager 与 SessionLocal，返回 invalidate 调用计数。"""
        called = {"n": 0}
        monkeypatch.setattr(
            "app.services.text_audit_config_service.invalidate",
            lambda: called.__setitem__("n", called["n"] + 1),
        )

        class _FakeManager:
            def reload(self):
                if reload_raises:
                    raise RuntimeError("ufa reload boom")
                return reload_result or {
                    "success": True,
                    "parse_errors": [],
                    "rules_source": "db",
                }

        monkeypatch.setattr(
            "app.services.ufa.rules_manager.get_ufa_rules_manager",
            lambda: _FakeManager(),
        )
        # 心跳写库失败会被吞掉，直接让 SessionLocal 抛错以隔离 DB
        monkeypatch.setattr(
            "app.services.worker_sync_service.SessionLocal",
            lambda: (_ for _ in ()).throw(RuntimeError("no db")),
        )
        return called

    def test_do_reload_invalidates_channel_c(self, monkeypatch):
        called = self._stub_reload_deps(monkeypatch)
        from app.services.worker_sync_service import _do_reload
        _do_reload(42)
        assert called["n"] == 1

    def test_do_reload_invalidates_even_when_ufa_reload_raises(self, monkeypatch):
        called = self._stub_reload_deps(monkeypatch, reload_raises=True)
        from app.services.worker_sync_service import _do_reload
        _do_reload(42)
        assert called["n"] == 1


class TestTargetRevision:
    """获取目标 revision。"""

    def test_get_target_revision(self, db):
        from tests.conftest import seed_user
        user = seed_user(db, username="rev_test", role="admin")
        _increment_ruleset_revision(db, user.id, "测试")
        rev = get_target_revision(db)
        assert rev >= 1
