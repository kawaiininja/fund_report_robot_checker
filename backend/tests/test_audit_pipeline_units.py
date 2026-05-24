"""audit_pipeline.py 核心纯函数测试"""

import pytest

from app.services.audit_pipeline import _attach_child


class TestAttachChild:
    """_attach_child 递归将 child 节点挂载到 parent 树中 target_id 下"""

    def test_attach_to_root(self):
        parent = {"id": "root", "children": []}
        child = {"id": "child1", "children": []}
        assert _attach_child(parent, "root", child) is True
        assert len(parent["children"]) == 1
        assert parent["children"][0]["id"] == "child1"

    def test_attach_to_nested(self):
        tree = {
            "id": "root",
            "children": [
                {"id": "sec1", "children": []},
                {"id": "sec2", "children": []},
            ],
        }
        child = {"id": "sec1.1", "children": []}
        assert _attach_child(tree, "sec1", child) is True
        assert len(tree["children"][0]["children"]) == 1
        assert tree["children"][0]["children"][0]["id"] == "sec1.1"

    def test_attach_to_deep_nested(self):
        tree = {
            "id": "root",
            "children": [
                {
                    "id": "sec1",
                    "children": [
                        {"id": "sec1.1", "children": []},
                    ],
                },
            ],
        }
        child = {"id": "sec1.1.1", "children": []}
        assert _attach_child(tree, "sec1.1", child) is True
        assert tree["children"][0]["children"][0]["children"][0]["id"] == "sec1.1.1"

    def test_target_not_found(self):
        tree = {"id": "root", "children": [{"id": "sec1", "children": []}]}
        child = {"id": "orphan", "children": []}
        assert _attach_child(tree, "nonexistent", child) is False
        assert len(tree["children"]) == 1  # 无变化

    def test_empty_children_list(self):
        tree = {"id": "root", "children": []}
        child = {"id": "c1", "children": []}
        # children 为空列表但 id 匹配 → 应挂载成功
        assert _attach_child(tree, "root", child) is True

    def test_no_children_key(self):
        """节点没有 children 键且 id 匹配 → KeyError（代码要求 children 存在）"""
        tree = {"id": "root"}
        child = {"id": "c1", "children": []}
        with pytest.raises(KeyError):
            _attach_child(tree, "root", child)
