"""规则引擎页面配置持久化 — 测试

覆盖：
- 模块注册 CRUD + 乐观锁
- 视图状态 CRUD + 乐观锁 + merge patch
- 表单草稿 CRUD + 乐观锁 + 孤儿草稿惰性清理
- 变更审计日志
"""

import uuid

import pytest

from app.models.models import PageModuleRegistry, ModuleViewState, ModuleFormDraft, ConfigChangeLog


# ============================================================
# 模块注册测试
# ============================================================


class TestModuleRegistry:
    """模块注册 CRUD"""

    def test_list_modules_empty(self, client):
        """空列表（测试 fixture 清理后无种子数据）"""
        res = client.get("/api/page-config/modules?page_key=non_existent")
        assert res.status_code == 200
        data = res.json()
        assert data["page_key"] == "non_existent"
        assert data["modules"] == []

    def test_create_module(self, client):
        """创建模块"""
        res = client.post("/api/page-config/modules", json={
            "page_key": "test_page",
            "module_key": "test_module",
            "display_name": "测试模块",
            "icon": "🔧",
            "sort_order": 1,
            "config_schema": {"type": "object", "properties": {"foo": {"type": "string"}}},
        })
        assert res.status_code == 201
        data = res.json()
        assert data["page_key"] == "test_page"
        assert data["module_key"] == "test_module"
        assert data["display_name"] == "测试模块"
        assert data["version"] == 1
        assert data["is_active"] is True

    def test_create_duplicate_module(self, client):
        """重复创建应 409"""
        payload = {
            "page_key": "dup_page",
            "module_key": "dup_module",
            "display_name": "模块1",
        }
        client.post("/api/page-config/modules", json=payload)
        res = client.post("/api/page-config/modules", json=payload)
        assert res.status_code == 409

    def test_update_module_optimistic_lock(self, client):
        """乐观锁：正确版本号可更新，错误版本号返回 409"""
        create_res = client.post("/api/page-config/modules", json={
            "page_key": "lock_page",
            "module_key": "lock_module",
            "display_name": "原名",
        })
        module_id = create_res.json()["id"]

        # 正确版本号
        res = client.put(f"/api/page-config/modules/{module_id}", json={
            "display_name": "新名",
            "version": 1,
        })
        assert res.status_code == 200
        assert res.json()["display_name"] == "新名"
        assert res.json()["version"] == 2

        # 错误版本号 → 409
        res = client.put(f"/api/page-config/modules/{module_id}", json={
            "display_name": "冲突名",
            "version": 1,
        })
        assert res.status_code == 409
        assert res.json()["detail"]["code"] == "VERSION_CONFLICT"
        assert res.json()["detail"]["current_version"] == 2
        assert res.json()["detail"]["your_version"] == 1

    def test_delete_module_cascade(self, client, db):
        """删除模块应级联清理状态与草稿"""
        create_res = client.post("/api/page-config/modules", json={
            "page_key": "cascade_page",
            "module_key": "cascade_module",
            "display_name": "待删除",
        })
        module_id = create_res.json()["id"]

        # 创建状态和草稿
        from app.models.models import User
        from tests.conftest import seed_user
        user = seed_user(db, username="cascade_user", role="admin")

        state = ModuleViewState(
            id=uuid.uuid4(), user_id=user.id,
            page_key="cascade_page", module_key="cascade_module",
            state_data={"foo": "bar"}, version=1,
        )
        draft = ModuleFormDraft(
            id=uuid.uuid4(), user_id=user.id,
            page_key="cascade_page", module_key="cascade_module",
            draft_type="new_rule", target_id=None,
            draft_data={"name": "草稿"}, version=1,
        )
        db.add_all([state, draft])
        db.commit()

        # 删除模块
        res = client.delete(f"/api/page-config/modules/{module_id}")
        assert res.status_code == 200

        # 验证级联清理
        db.expire_all()
        assert db.query(ModuleViewState).filter_by(page_key="cascade_page").count() == 0
        assert db.query(ModuleFormDraft).filter_by(page_key="cascade_page").count() == 0

    def test_reorder_modules(self, client):
        """批量重排序"""
        for i, name in enumerate(["C", "A", "B"]):
            client.post("/api/page-config/modules", json={
                "page_key": "reorder_page",
                "module_key": f"mod_{name}",
                "display_name": name,
                "sort_order": i,
            })

        res = client.put("/api/page-config/modules/reorder", json={
            "page_key": "reorder_page",
            "items": [
                {"module_key": "mod_A", "sort_order": 1},
                {"module_key": "mod_B", "sort_order": 2},
                {"module_key": "mod_C", "sort_order": 3},
            ],
        })
        assert res.status_code == 200
        modules = res.json()["modules"]
        assert [m["module_key"] for m in modules] == ["mod_A", "mod_B", "mod_C"]


# ============================================================
# 视图状态测试
# ============================================================


class TestViewState:
    """视图状态 CRUD + 乐观锁 + merge patch"""

    def _ensure_module(self, client, page_key="vs_page", module_key="vs_module"):
        """确保测试模块存在"""
        client.post("/api/page-config/modules", json={
            "page_key": page_key,
            "module_key": module_key,
            "display_name": "VS测试模块",
        })

    def test_put_state_create(self, client):
        """PUT 新建状态"""
        self._ensure_module(client)
        res = client.put("/api/page-config/state/vs_module", json={
            "state_data": {"activeSheet": "sheet1", "page": 1},
            "version": 1,
        }, params={"page_key": "vs_page"})
        assert res.status_code == 200
        data = res.json()
        assert data["state_data"]["activeSheet"] == "sheet1"
        assert data["version"] == 1

    def test_put_state_update(self, client):
        """PUT 更新状态（乐观锁）"""
        self._ensure_module(client)

        # 新建
        res = client.put("/api/page-config/state/vs_module", json={
            "state_data": {"page": 1},
            "version": 1,
        }, params={"page_key": "vs_page"})
        assert res.status_code == 200

        # 更新
        res = client.put("/api/page-config/state/vs_module", json={
            "state_data": {"page": 2},
            "version": 1,
        }, params={"page_key": "vs_page"})
        assert res.status_code == 200
        assert res.json()["version"] == 2

        # 版本冲突
        res = client.put("/api/page-config/state/vs_module", json={
            "state_data": {"page": 3},
            "version": 1,
        }, params={"page_key": "vs_page"})
        assert res.status_code == 409

    def test_patch_state_merge(self, client):
        """PATCH merge patch：字段级合并"""
        self._ensure_module(client)

        # 新建
        client.put("/api/page-config/state/vs_module", json={
            "state_data": {"activeSheet": "A", "search": "foo", "page": 1},
            "version": 1,
        }, params={"page_key": "vs_page"})

        # PATCH 仅改 search
        res = client.patch("/api/page-config/state/vs_module", json={
            "state_data": {"search": "bar"},
            "version": 1,
        }, params={"page_key": "vs_page"})
        assert res.status_code == 200
        data = res.json()
        # activeSheet 保留原值
        assert data["state_data"]["activeSheet"] == "A"
        # search 被更新
        assert data["state_data"]["search"] == "bar"
        # page 保留原值
        assert data["state_data"]["page"] == 1
        assert data["version"] == 2

    def test_patch_state_delete_field(self, client):
        """PATCH merge patch：null 值删除字段"""
        self._ensure_module(client)

        client.put("/api/page-config/state/vs_module", json={
            "state_data": {"search": "foo", "page": 1},
            "version": 1,
        }, params={"page_key": "vs_page"})

        res = client.patch("/api/page-config/state/vs_module", json={
            "state_data": {"search": None},
            "version": 1,
        }, params={"page_key": "vs_page"})
        assert res.status_code == 200
        assert "search" not in res.json()["state_data"]
        assert res.json()["state_data"]["page"] == 1

    def test_list_states(self, client):
        """批量获取状态"""
        self._ensure_module(client)
        client.post("/api/page-config/modules", json={
            "page_key": "vs_page",
            "module_key": "vs_module2",
            "display_name": "模块2",
        })

        client.put("/api/page-config/state/vs_module", json={
            "state_data": {"a": 1}, "version": 1,
        }, params={"page_key": "vs_page"})
        client.put("/api/page-config/state/vs_module2", json={
            "state_data": {"b": 2}, "version": 1,
        }, params={"page_key": "vs_page"})

        res = client.get("/api/page-config/state", params={"page_key": "vs_page"})
        assert res.status_code == 200
        states = res.json()["states"]
        assert len(states) == 2

    def test_delete_state(self, client):
        """删除状态"""
        self._ensure_module(client)
        client.put("/api/page-config/state/vs_module", json={
            "state_data": {"x": 1}, "version": 1,
        }, params={"page_key": "vs_page"})

        res = client.delete("/api/page-config/state/vs_module", params={"page_key": "vs_page"})
        assert res.status_code == 200

        # 确认已删除
        res = client.get("/api/page-config/state/vs_module", params={"page_key": "vs_page"})
        assert res.status_code == 404

    def test_state_module_not_found(self, client):
        """模块不存在时操作状态应 404"""
        res = client.put("/api/page-config/state/nonexistent", json={
            "state_data": {"x": 1}, "version": 1,
        }, params={"page_key": "no_page"})
        assert res.status_code == 404


# ============================================================
# 表单草稿测试
# ============================================================


class TestFormDraft:
    """表单草稿 CRUD + 乐观锁 + 孤儿草稿"""

    def _ensure_module(self, client, page_key="fd_page", module_key="fd_module"):
        client.post("/api/page-config/modules", json={
            "page_key": page_key,
            "module_key": module_key,
            "display_name": "FD测试模块",
        })

    def test_upsert_draft_create(self, client):
        """新建草稿"""
        self._ensure_module(client)
        res = client.put("/api/page-config/drafts/fd_module", json={
            "page_key": "fd_page",
            "draft_type": "new_rule",
            "draft_data": {"name": "草稿1", "pattern": "\\d+"},
            "version": 1,
        })
        assert res.status_code == 200
        data = res.json()
        assert data["draft_data"]["name"] == "草稿1"
        assert data["version"] == 1
        assert data["target_id"] is None

    def test_upsert_draft_update(self, client):
        """更新草稿（乐观锁）"""
        self._ensure_module(client)

        # 新建
        client.put("/api/page-config/drafts/fd_module", json={
            "page_key": "fd_page",
            "draft_type": "new_rule",
            "draft_data": {"name": "v1"},
            "version": 1,
        })

        # 更新
        res = client.put("/api/page-config/drafts/fd_module", json={
            "page_key": "fd_page",
            "draft_type": "new_rule",
            "draft_data": {"name": "v2"},
            "version": 1,
        })
        assert res.status_code == 200
        assert res.json()["draft_data"]["name"] == "v2"
        assert res.json()["version"] == 2

        # 版本冲突
        res = client.put("/api/page-config/drafts/fd_module", json={
            "page_key": "fd_page",
            "draft_type": "new_rule",
            "draft_data": {"name": "v3"},
            "version": 1,
        })
        assert res.status_code == 409

    def test_new_draft_uniqueness(self, client):
        """[修订1] 新建草稿唯一性：同一用户每模块每类型仅 1 条 target_id=NULL 草稿"""
        self._ensure_module(client)

        # 第一条：新建成功（version=1）
        res = client.put("/api/page-config/drafts/fd_module", json={
            "page_key": "fd_page",
            "draft_type": "new_rule",
            "draft_data": {"name": "first"},
            "version": 1,
        })
        assert res.status_code == 200
        assert res.json()["version"] == 1

        # 同一 key 再用 version=1：应成功更新（version 匹配），而非创建第二条
        res = client.put("/api/page-config/drafts/fd_module", json={
            "page_key": "fd_page",
            "draft_type": "new_rule",
            "draft_data": {"name": "second"},
            "version": 1,
        })
        assert res.status_code == 200
        assert res.json()["version"] == 2
        assert res.json()["draft_data"]["name"] == "second"

        # 用过期 version=1 再试：应 409 冲突
        res = client.put("/api/page-config/drafts/fd_module", json={
            "page_key": "fd_page",
            "draft_type": "new_rule",
            "draft_data": {"name": "third"},
            "version": 1,
        })
        assert res.status_code == 409

    def test_edit_draft_with_target_id(self, client, db):
        """编辑草稿（带 target_id）：不同 target_id 可并存"""
        if db.bind.dialect.name == "sqlite":
            import pytest
            pytest.skip("SQLite partial index not supported")
        self._ensure_module(client)

        # 创建两个统一规则作为 target
        from app.models.models import UnifiedRule
        rule1 = UnifiedRule(id=uuid.uuid4(), rule_kind="classification", code="R-T1", name="规则1")
        rule2 = UnifiedRule(id=uuid.uuid4(), rule_kind="classification", code="R-T2", name="规则2")
        db.add_all([rule1, rule2])
        db.commit()

        target1 = str(rule1.id)
        target2 = str(rule2.id)

        # 草稿1（target=rule1）
        res = client.put("/api/page-config/drafts/fd_module", json={
            "page_key": "fd_page",
            "draft_type": "edit_rule",
            "target_id": target1,
            "draft_data": {"name": "编辑规则1"},
            "version": 1,
        })
        assert res.status_code == 200

        # 草稿2（target=rule2）— 应成功（不同 target_id）
        res = client.put("/api/page-config/drafts/fd_module", json={
            "page_key": "fd_page",
            "draft_type": "edit_rule",
            "target_id": target2,
            "draft_data": {"name": "编辑规则2"},
            "version": 1,
        })
        assert res.status_code == 200

    def test_orphan_draft_lazy_cleanup(self, client, db):
        """[修订3] 孤儿草稿惰性清理：target 被删除后读取草稿返回 404 并自动清理"""
        self._ensure_module(client)

        from app.models.models import UnifiedRule
        rule = UnifiedRule(id=uuid.uuid4(), rule_kind="classification", code="R-ORPHAN", name="待删规则")
        db.add(rule)
        db.commit()

        target_id = str(rule.id)

        # 创建编辑草稿
        client.put("/api/page-config/drafts/fd_module", json={
            "page_key": "fd_page",
            "draft_type": "edit_rule",
            "target_id": target_id,
            "draft_data": {"name": "编辑草稿"},
            "version": 1,
        })

        # 删除规则
        db.delete(rule)
        db.commit()

        # 读取草稿 → 应返回 404 并自动清理
        res = client.get("/api/page-config/drafts/fd_module", params={
            "page_key": "fd_page",
            "draft_type": "edit_rule",
            "target_id": target_id,
        })
        assert res.status_code == 404

        # 确认草稿已被清理
        db.expire_all()
        from app.models.models import ModuleFormDraft
        count = db.query(ModuleFormDraft).filter_by(
            page_key="fd_page", module_key="fd_module", draft_type="edit_rule",
        ).count()
        assert count == 0

    def test_delete_draft(self, client):
        """删除草稿"""
        self._ensure_module(client)
        client.put("/api/page-config/drafts/fd_module", json={
            "page_key": "fd_page",
            "draft_type": "new_rule",
            "draft_data": {"x": 1},
            "version": 1,
        })

        res = client.delete("/api/page-config/drafts/fd_module", params={
            "page_key": "fd_page",
            "draft_type": "new_rule",
        })
        assert res.status_code == 200

        # 确认已删除
        res = client.get("/api/page-config/drafts/fd_module", params={
            "page_key": "fd_page",
            "draft_type": "new_rule",
        })
        assert res.status_code == 404


# ============================================================
# 变更审计日志测试
# ============================================================


class TestChangeLog:
    """变更审计日志"""

    def test_module_create_logs(self, client, db):
        """模块创建产生日志"""
        client.post("/api/page-config/modules", json={
            "page_key": "log_page",
            "module_key": "log_module",
            "display_name": "日志测试",
        })

        logs = db.query(ConfigChangeLog).filter_by(
            table_name="page_module_registry",
        ).all()
        assert len(logs) >= 1
        create_log = [l for l in logs if l.action == "create"][0]
        assert create_log.new_value is not None
        assert create_log.old_value is None

    def test_state_update_logs_diff(self, client, db):
        """视图状态更新产生 diff 日志"""
        client.post("/api/page-config/modules", json={
            "page_key": "log_page2",
            "module_key": "log_module2",
            "display_name": "状态日志",
        })

        client.put("/api/page-config/state/log_module2", json={
            "state_data": {"search": "foo"},
            "version": 1,
        }, params={"page_key": "log_page2"})

        client.patch("/api/page-config/state/log_module2", json={
            "state_data": {"search": "bar"},
            "version": 1,
        }, params={"page_key": "log_page2"})

        logs = db.query(ConfigChangeLog).filter_by(
            table_name="module_view_state",
        ).all()
        assert len(logs) >= 2  # create + update

        update_logs = [l for l in logs if l.action == "update"]
        assert len(update_logs) >= 1
        # merge patch 的 changed_fields 应记录 diff
        assert update_logs[0].changed_fields is not None
