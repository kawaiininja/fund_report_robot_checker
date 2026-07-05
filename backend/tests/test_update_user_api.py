"""PUT /admin/users/{user_id} 端点验证测试"""
import uuid


class TestUpdateUser:
    def test_update_username_success(self, client):
        """管理员正常修改用户名"""
        users = client.get("/api/admin/users").json()["items"]
        target = users[0]
        res = client.put(
            f"/api/admin/users/{target['id']}",
            json={"username": "admin_renamed", "display_name": "新管理员"},
        )
        assert res.status_code == 200
        data = res.json()
        assert data["username"] == "admin_renamed"
        assert data["display_name"] == "新管理员"

    def test_update_username_too_short(self, client):
        """用户名过短返回 422"""
        users = client.get("/api/admin/users").json()["items"]
        target = users[0]
        res = client.put(
            f"/api/admin/users/{target['id']}",
            json={"username": "ab"},
        )
        assert res.status_code == 422

    def test_update_username_empty(self, client):
        """用户名为空返回 422"""
        users = client.get("/api/admin/users").json()["items"]
        target = users[0]
        res = client.put(
            f"/api/admin/users/{target['id']}",
            json={"username": "   "},
        )
        assert res.status_code == 422

    def test_update_no_fields(self, client):
        """未提供任何字段返回 400"""
        users = client.get("/api/admin/users").json()["items"]
        target = users[0]
        res = client.put(f"/api/admin/users/{target['id']}", json={})
        assert res.status_code == 400
        assert res.json()["detail"]["code"] == "NO_FIELDS"

    def test_update_invalid_role(self, client):
        """无效角色返回 400"""
        users = client.get("/api/admin/users").json()["items"]
        target = users[0]
        res = client.put(
            f"/api/admin/users/{target['id']}",
            json={"role": "superuser"},
        )
        assert res.status_code == 400
        assert res.json()["detail"]["code"] == "INVALID_ROLE"

    def test_update_user_not_found(self, client):
        """不存在的用户返回 404"""
        res = client.put(
            f"/api/admin/users/{uuid.uuid4()}",
            json={"username": "newname123"},
        )
        assert res.status_code == 404
        assert res.json()["detail"]["code"] == "USER_NOT_FOUND"
