"""Schema 校验 + 运维清理 + 草稿过期 测试"""

import uuid
from datetime import datetime, timedelta, timezone

import pytest

from app.models.models import (
    ConfigChangeLog,
    ModuleFormDraft,
    ModuleViewState,
    PageModuleRegistry,
    User,
)
from app.services.page_config_service import (
    clean_expired_drafts,
    clean_old_change_logs,
    validate_state,
)


# ============================================================
# Schema 校验测试
# ============================================================


class TestValidateState:
    """[修订4] config_schema 校验"""

    def test_no_schema_returns_as_is(self):
        """无 schema 时不校验，原样返回"""
        data = {"foo": "bar", "baz": 123}
        result = validate_state(data, None)
        assert result == data

    def test_empty_schema_returns_as_is(self):
        """空 schema 时不校验"""
        data = {"foo": "bar"}
        result = validate_state(data, {})
        assert result == data

    def test_missing_field_fills_default(self):
        """缺失字段填充 schema 中的 default 值"""
        schema = {
            "type": "object",
            "properties": {
                "activeSheet": {"type": "string", "default": "默认Sheet"},
                "page": {"type": "integer", "default": 1},
            },
        }
        result = validate_state({}, schema)
        assert result["activeSheet"] == "默认Sheet"
        assert result["page"] == 1

    def test_missing_field_fills_type_default(self):
        """缺失字段无 default 时按类型填充"""
        schema = {
            "type": "object",
            "properties": {
                "search": {"type": "string"},
                "pageSize": {"type": "integer"},
                "selectAll": {"type": "boolean"},
                "filters": {"type": "object"},
            },
        }
        result = validate_state({}, schema)
        assert result["search"] == ""
        assert result["pageSize"] == 0
        assert result["selectAll"] is False
        assert result["filters"] == {}

    def test_existing_fields_preserved(self):
        """已有字段不被覆盖"""
        schema = {
            "type": "object",
            "properties": {
                "search": {"type": "string", "default": "default"},
                "page": {"type": "integer", "default": 1},
            },
        }
        result = validate_state({"search": "custom", "extra": "kept"}, schema)
        assert result["search"] == "custom"
        assert result["extra"] == "kept"  # schema 外的字段也保留

    def test_upsert_state_validates(self, client, db):
        """upsert_state 调用时触发校验"""
        # 创建带 schema 的模块
        client.post("/api/page-config/modules", json={
            "page_key": "schema_test",
            "module_key": "schema_mod",
            "display_name": "Schema 测试",
            "config_schema": {
                "type": "object",
                "properties": {
                    "activeSheet": {"type": "string", "default": "默认"},
                    "page": {"type": "integer", "default": 1},
                },
            },
        })

        # PUT 空 state_data → 应回填默认值
        res = client.put("/api/page-config/state/schema_mod", json={
            "state_data": {},
            "version": 1,
        }, params={"page_key": "schema_test"})
        assert res.status_code == 200
        data = res.json()["state_data"]
        assert data["activeSheet"] == "默认"
        assert data["page"] == 1

    def test_patch_state_validates_merged(self, client, db):
        """patch_state 合并后校验"""
        client.post("/api/page-config/modules", json={
            "page_key": "patch_schema",
            "module_key": "patch_mod",
            "display_name": "Patch Schema",
            "config_schema": {
                "type": "object",
                "properties": {
                    "page": {"type": "integer", "default": 1},
                },
            },
        })

        # 先 PUT 初始状态
        client.put("/api/page-config/state/patch_mod", json={
            "state_data": {"search": "foo"},
            "version": 1,
        }, params={"page_key": "patch_schema"})

        # PATCH 新字段 → 合并后应回填 schema 中的默认值
        res = client.patch("/api/page-config/state/patch_mod", json={
            "state_data": {"activeSheet": "Sheet2"},
            "version": 1,
        }, params={"page_key": "patch_schema"})
        assert res.status_code == 200
        data = res.json()["state_data"]
        assert data["search"] == "foo"       # 原有保留
        assert data["activeSheet"] == "Sheet2"  # PATCH 新增
        assert data["page"] == 1              # schema 默认值回填


# ============================================================
# 运维清理测试
# ============================================================


class TestCleanup:
    """过期草稿 + 旧日志清理"""

    def _seed_user(self, db):
        from tests.conftest import seed_user
        return seed_user(db, username=f"cleanup_{uuid.uuid4().hex[:6]}", role="admin")

    def _seed_module(self, db, page_key="cleanup_page", module_key="cleanup_mod"):
        module = PageModuleRegistry(
            id=uuid.uuid4(),
            page_key=page_key,
            module_key=module_key,
            display_name="清理测试",
            is_active=True,
            version=1,
        )
        db.add(module)
        db.commit()
        return module

    def test_clean_expired_drafts(self, db):
        """清理过期草稿"""
        user = self._seed_user(db)
        self._seed_module(db, page_key="clean_draft", module_key="clean_mod")

        # 过期草稿
        expired = ModuleFormDraft(
            id=uuid.uuid4(),
            user_id=user.id,
            page_key="clean_draft",
            module_key="clean_mod",
            draft_type="new_rule",
            target_id=None,
            draft_data={"name": "过期"},
            version=1,
            expires_at=datetime.now(timezone.utc) - timedelta(hours=1),
        )
        # 未过期草稿
        valid = ModuleFormDraft(
            id=uuid.uuid4(),
            user_id=user.id,
            page_key="clean_draft",
            module_key="clean_mod",
            draft_type="edit_rule",
            target_id=None,
            draft_data={"name": "有效"},
            version=1,
            expires_at=datetime.now(timezone.utc) + timedelta(days=1),
        )
        # 永不过期草稿
        forever = ModuleFormDraft(
            id=uuid.uuid4(),
            user_id=user.id,
            page_key="clean_draft",
            module_key="clean_mod",
            draft_type="import_config",
            target_id=None,
            draft_data={"name": "永久"},
            version=1,
            expires_at=None,
        )
        db.add_all([expired, valid, forever])
        db.commit()

        count = clean_expired_drafts(db)
        assert count == 1

        # 验证只有过期草稿被删除
        db.expire_all()
        remaining = db.query(ModuleFormDraft).filter_by(page_key="clean_draft").all()
        assert len(remaining) == 2
        types = [r.draft_type for r in remaining]
        assert "edit_rule" in types
        assert "import_config" in types
        assert "new_rule" not in types  # 过期的被删了

    def test_clean_no_expired_drafts(self, db):
        """无过期草稿时返回 0"""
        user = self._seed_user(db)
        self._seed_module(db, page_key="no_expire", module_key="no_mod")

        valid = ModuleFormDraft(
            id=uuid.uuid4(),
            user_id=user.id,
            page_key="no_expire",
            module_key="no_mod",
            draft_type="new_rule",
            target_id=None,
            draft_data={"x": 1},
            version=1,
            expires_at=None,
        )
        db.add(valid)
        db.commit()

        count = clean_expired_drafts(db)
        assert count == 0

    def test_clean_old_change_logs(self, db):
        """清理旧变更日志"""
        user = self._seed_user(db)

        # 100 天前的日志
        old_log = ConfigChangeLog(
            id=uuid.uuid4(),
            table_name="module_view_state",
            record_id=str(uuid.uuid4()),
            action="update",
            change_type="explicit",
            old_value={"a": 1},
            new_value={"a": 2},
            operator_id=user.id,
            created_at=datetime.now(timezone.utc) - timedelta(days=100),
        )
        # 10 天前的日志
        recent_log = ConfigChangeLog(
            id=uuid.uuid4(),
            table_name="module_view_state",
            record_id=str(uuid.uuid4()),
            action="update",
            change_type="explicit",
            old_value={"b": 1},
            new_value={"b": 2},
            operator_id=user.id,
            created_at=datetime.now(timezone.utc) - timedelta(days=10),
        )
        db.add_all([old_log, recent_log])
        db.commit()

        count = clean_old_change_logs(db, retention_days=90)
        assert count == 1

        # 验证只有旧日志被删除
        db.expire_all()
        remaining = db.query(ConfigChangeLog).filter_by(operator_id=user.id).all()
        assert len(remaining) == 1
        # 验证保留的是 10 天前的日志（非 100 天前）
        assert remaining[0].new_value == {"b": 2}

    def test_clean_old_logs_custom_retention(self, db):
        """自定义保留期"""
        user = self._seed_user(db)

        # 5 天前的日志
        log = ConfigChangeLog(
            id=uuid.uuid4(),
            table_name="test",
            record_id=str(uuid.uuid4()),
            action="create",
            change_type="explicit",
            new_value={"x": 1},
            operator_id=user.id,
            created_at=datetime.now(timezone.utc) - timedelta(days=5),
        )
        db.add(log)
        db.commit()

        # 保留 3 天 → 5 天前的应被清理
        count = clean_old_change_logs(db, retention_days=3)
        assert count == 1

    def test_clean_autosave_logs(self, db):
        """测试自动保存审计日志生命周期管理 (默认 7 天)"""
        user = self._seed_user(db)
        
        # 1. 8 天前的 autosave 日志
        old_autosave = ConfigChangeLog(
            id=uuid.uuid4(),
            table_name="module_view_state",
            record_id=str(uuid.uuid4()),
            action="update",
            change_type="autosave",
            new_value={"x": 1},
            operator_id=user.id,
            created_at=datetime.now(timezone.utc) - timedelta(days=8),
        )
        # 2. 6 天前的 autosave 日志
        recent_autosave = ConfigChangeLog(
            id=uuid.uuid4(),
            table_name="module_view_state",
            record_id=str(uuid.uuid4()),
            action="update",
            change_type="autosave",
            new_value={"x": 2},
            operator_id=user.id,
            created_at=datetime.now(timezone.utc) - timedelta(days=6),
        )
        # 3. 10 天前的 explicit 日志
        old_explicit = ConfigChangeLog(
            id=uuid.uuid4(),
            table_name="module_view_state",
            record_id=str(uuid.uuid4()),
            action="update",
            change_type="explicit",
            new_value={"y": 1},
            operator_id=user.id,
            created_at=datetime.now(timezone.utc) - timedelta(days=10),
        )
        
        db.add_all([old_autosave, recent_autosave, old_explicit])
        db.commit()
        
        # 默认清理策略 (autosave 7天，explicit 90天)
        # 结果应：删除 8天前的 autosave；保留 6天前的 autosave，以及 10天前的 explicit
        count = clean_old_change_logs(db, retention_days=90, autosave_retention_days=7)
        assert count == 1
        
        db.expire_all()
        remaining = db.query(ConfigChangeLog).filter_by(operator_id=user.id).all()
        assert len(remaining) == 2
        
        change_types = [r.change_type for r in remaining]
        assert "autosave" in change_types
        assert "explicit" in change_types
        
        # 8 天前的已没，剩下的 autosave 的值为 {"x": 2}
        autosave_log = [r for r in remaining if r.change_type == "autosave"][0]
        assert autosave_log.new_value == {"x": 2}

    def test_draft_with_expires_at_via_api(self, client, db):
        """API 设置草稿过期时间"""
        client.post("/api/page-config/modules", json={
            "page_key": "exp_api",
            "module_key": "exp_mod",
            "display_name": "过期 API",
        })

        future = (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()
        res = client.put("/api/page-config/drafts/exp_mod", json={
            "page_key": "exp_api",
            "draft_type": "new_rule",
            "draft_data": {"name": "带过期"},
            "version": 1,
            "expires_at": future,
        })
        assert res.status_code == 200
        assert res.json()["expires_at"] is not None


# ============================================================
# 启动清理集成测试
# ============================================================


class TestStartupCleanup:
    """验证 main.py lifespan 中的清理调用"""

    def test_cleanup_functions_importable(self):
        """清理函数可正常导入"""
        from app.services.page_config_service import clean_expired_drafts, clean_old_change_logs
        assert callable(clean_expired_drafts)
        assert callable(clean_old_change_logs)
