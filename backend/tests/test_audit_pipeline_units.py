"""audit_pipeline.py 核心纯函数测试"""

import pytest

from app.services.audit_pipeline import (
    _attach_child,
    _build_highlight_pos,
    _resolve_issue_origin,
    _stamp_issue_origin,
)
from app.services.rule_models import IssueCandidate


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


def _make_candidate(**kwargs) -> IssueCandidate:
    defaults = dict(
        rule_code="RULE-001",
        severity="warning",
        section_id="sec1",
        title="测试问题",
        description="描述",
    )
    defaults.update(kwargs)
    return IssueCandidate(**defaults)


class TestStampIssueOrigin:
    """_stamp_issue_origin 为 IssueCandidate 列表打标 issue_source/element_type"""

    def test_returns_new_objects(self):
        """每个 candidate 返回新对象，不修改原对象"""
        original = _make_candidate()
        result = _stamp_issue_origin([original], issue_source="rule", element_type="data")
        assert len(result) == 1
        assert result[0] is not original
        assert original.issue_source is None
        assert original.element_type is None

    def test_sets_default_issue_source(self):
        """当 candidate.issue_source 为 None 时，使用传入的默认值"""
        c = _make_candidate(issue_source=None)
        result = _stamp_issue_origin([c], issue_source="rule", element_type="data")
        assert result[0].issue_source == "rule"

    def test_sets_default_element_type(self):
        """当 candidate.element_type 为 None 时，使用传入的默认值"""
        c = _make_candidate(element_type=None)
        result = _stamp_issue_origin([c], issue_source="rule", element_type="data")
        assert result[0].element_type == "data"

    def test_preserves_existing_issue_source(self):
        """已有 issue_source 的 candidate 不被覆盖"""
        c = _make_candidate(issue_source="data_validator")
        result = _stamp_issue_origin([c], issue_source="rule", element_type="data")
        assert result[0].issue_source == "data_validator"

    def test_preserves_existing_element_type(self):
        """已有 element_type 的 candidate 不被覆盖"""
        c = _make_candidate(element_type="text")
        result = _stamp_issue_origin([c], issue_source="rule", element_type="data")
        assert result[0].element_type == "text"

    def test_does_not_change_severity(self):
        """severity 字段不被 _stamp_issue_origin 影响"""
        c = _make_candidate(severity="danger")
        result = _stamp_issue_origin([c], issue_source="rule", element_type="data")
        assert result[0].severity == "danger"

    def test_empty_list(self):
        """空列表输入返回空列表"""
        result = _stamp_issue_origin([], issue_source="rule", element_type="data")
        assert result == []

    def test_multiple_candidates_mixed(self):
        """多个 candidate：有值的保留，无值的填充"""
        c1 = _make_candidate(issue_source=None, element_type=None)
        c2 = _make_candidate(issue_source="data_validator", element_type="text")
        result = _stamp_issue_origin([c1, c2], issue_source="rule", element_type="data")
        assert result[0].issue_source == "rule"
        assert result[0].element_type == "data"
        assert result[1].issue_source == "data_validator"
        assert result[1].element_type == "text"


class TestResolveIssueOrigin:
    """_resolve_issue_origin 仅对 None provenance 应用兼容 fallback"""

    def test_none_ufa_uses_fallback(self):
        candidate = _make_candidate(
            rule_code="UFA-001",
            issue_source=None,
            element_type=None,
        )

        assert _resolve_issue_origin(candidate) == ("data_validator", "data")

    def test_explicit_values_are_preserved(self):
        candidate = _make_candidate(
            rule_code="UFA-001",
            issue_source="ai_audit",
            element_type="text",
        )

        assert _resolve_issue_origin(candidate) == ("ai_audit", "text")

    def test_empty_strings_are_preserved(self):
        candidate = _make_candidate(
            rule_code="UFA-001",
            issue_source="",
            element_type="",
        )

        assert _resolve_issue_origin(candidate) == ("", "")


class TestBuildHighlightPos:
    """无表锚点时仍应持久化 recon，供前端按 ruleCode+scope 去重。"""

    def test_none_when_no_node_and_no_recon(self):
        assert _build_highlight_pos(_make_candidate(node_id="", recon_detail=None)) is None

    def test_recon_only_without_node_id(self):
        recon = {
            "formula": "A = B",
            "leftValue": "1",
            "rightValue": "2",
            "status": "failed",
            "ruleCode": "UFA-708",
            "ruleName": "跨期勾稽",
            "scope": "cross",
        }
        pos = _build_highlight_pos(_make_candidate(node_id="", recon_detail=recon))
        assert pos == {
            "type": "recon",
            "nodeId": "",
            "recon": recon,
        }

    def test_node_id_with_recon(self):
        recon = {"ruleCode": "UFA-100", "scope": "current", "status": "failed"}
        pos = _build_highlight_pos(
            _make_candidate(node_id="table_6", recon_detail=recon),
        )
        assert pos == {
            "type": "table",
            "nodeId": "table_6",
            "recon": recon,
        }

    def test_text_node_without_recon(self):
        pos = _build_highlight_pos(_make_candidate(node_id="sec1", recon_detail=None))
        assert pos == {"type": "text", "nodeId": "sec1"}
