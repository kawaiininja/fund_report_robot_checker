"""字典管理 CRUD API 验证测试"""


class TestDictionary:
    def test_list_role_dict(self, client):
        """查询角色字典 —— 先通过 API 创建再查询"""
        client.post("/api/dictionary", json={
            "dict_type": "role",
            "code": "test_list_role",
            "label": "测试角色",
            "sort_order": 1,
        })
        res = client.get("/api/dictionary?dict_type=role")
        assert res.status_code == 200
        items = res.json()
        assert len(items) >= 1
        assert all(item["dict_type"] == "role" for item in items)

    def test_create_dict_success(self, client):
        """新增字典项"""
        res = client.post("/api/dictionary", json={
            "dict_type": "data_scope",
            "code": "test_scope",
            "label": "测试权限",
            "sort_order": 99,
        })
        assert res.status_code == 201
        data = res.json()
        assert data["code"] == "test_scope"
        assert data["label"] == "测试权限"
        assert data["dict_type"] == "data_scope"

    def test_create_dict_duplicate(self, client):
        """重复编码返回 409"""
        client.post("/api/dictionary", json={
            "dict_type": "role",
            "code": "dup_code",
            "label": "测试1",
        })
        res = client.post("/api/dictionary", json={
            "dict_type": "role",
            "code": "dup_code",
            "label": "测试2",
        })
        assert res.status_code == 409
        assert res.json()["detail"]["code"] == "DUPLICATE_CODE"

    def test_create_dict_invalid_type(self, client):
        """无效字典类型返回 422"""
        res = client.post("/api/dictionary", json={
            "dict_type": "invalid_type",
            "code": "x",
            "label": "x",
        })
        assert res.status_code == 422

    def test_update_dict(self, client):
        """编辑字典项"""
        create_res = client.post("/api/dictionary", json={
            "dict_type": "role",
            "code": "edit_me",
            "label": "原标签",
        })
        item_id = create_res.json()["id"]

        res = client.put(f"/api/dictionary/{item_id}", json={
            "label": "新标签",
            "sort_order": 10,
            "is_active": False,
        })
        assert res.status_code == 200
        data = res.json()
        assert data["label"] == "新标签"
        assert data["sort_order"] == 10
        assert data["is_active"] is False

    def test_delete_dict(self, client):
        """删除字典项"""
        create_res = client.post("/api/dictionary", json={
            "dict_type": "role",
            "code": "delete_me",
            "label": "待删除",
        })
        item_id = create_res.json()["id"]

        res = client.delete(f"/api/dictionary/{item_id}")
        assert res.status_code == 200
        assert res.json()["status"] == "deleted"

        # 确认已删除
        list_res = client.get("/api/dictionary?dict_type=role")
        codes = [item["code"] for item in list_res.json()]
        assert "delete_me" not in codes

    def test_delete_not_found(self, client):
        """删除不存在的字典项返回 404"""
        import uuid
        res = client.delete(f"/api/dictionary/{uuid.uuid4()}")
        assert res.status_code == 404
