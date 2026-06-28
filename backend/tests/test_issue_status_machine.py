"""Issue 状态机转换校验测试"""

import pytest
from fastapi import HTTPException

from app.routers.issues import validate_status_transition, VALID_STATUSES, STATUS_TRANSITIONS


class TestValidateStatusTransition:
    """validate_status_transition 状态机校验"""

    # ---- 合法转换 ----

    def test_pending_to_confirmed(self):
        assert validate_status_transition("待处理", "已确认") is None

    def test_pending_to_rejected(self):
        assert validate_status_transition("待处理", "已驳回") is None

    def test_pending_to_ignored(self):
        assert validate_status_transition("待处理", "已忽略") is None

    def test_auto_cleared_to_confirmed(self):
        """已消除（系统自动标记）可被人工恢复为已确认"""
        assert validate_status_transition("已消除", "已确认") is None

    def test_confirmed_to_revised(self):
        assert validate_status_transition("已确认", "已修订") is None

    def test_confirmed_to_closed(self):
        assert validate_status_transition("已确认", "已关闭") is None

    def test_confirmed_to_ignored(self):
        assert validate_status_transition("已确认", "已忽略") is None

    def test_rejected_to_confirmed(self):
        assert validate_status_transition("已驳回", "已确认") is None

    def test_ignored_to_confirmed(self):
        assert validate_status_transition("已忽略", "已确认") is None

    def test_revised_to_closed(self):
        assert validate_status_transition("已修订", "已关闭") is None

    def test_revised_to_confirmed(self):
        assert validate_status_transition("已修订", "已确认") is None

    # ---- 非法转换 ----

    def test_pending_to_revised(self):
        """未确认就标记已修订 → 非法"""
        assert validate_status_transition("待处理", "已修订") is not None

    def test_pending_to_closed(self):
        """未确认就关闭 → 非法"""
        assert validate_status_transition("待处理", "已关闭") is not None

    def test_closed_to_confirmed(self):
        """已关闭不可重新打开"""
        assert validate_status_transition("已关闭", "已确认") is not None

    def test_closed_to_revised(self):
        """已关闭不可修改"""
        assert validate_status_transition("已关闭", "已修订") is not None

    def test_auto_cleared_to_ignored(self):
        """已消除只能恢复为已确认，不能直接忽略"""
        assert validate_status_transition("已消除", "已忽略") is not None

    def test_auto_cleared_to_revised(self):
        """已消除不能直接标记已修订"""
        assert validate_status_transition("已消除", "已修订") is not None

    def test_invalid_target_status(self):
        """无效的目标状态值"""
        assert validate_status_transition("待处理", "不存在") is not None

    def test_rejected_to_ignored(self):
        """驳回后不能直接忽略"""
        assert validate_status_transition("已驳回", "已忽略") is not None

    # ---- 终态校验 ----

    def test_closed_is_terminal(self):
        """已关闭是终态，不允许任何转换"""
        for target in VALID_STATUSES:
            if target == "已关闭":
                continue
            assert validate_status_transition("已关闭", target) is not None, \
                f"已关闭不应能转换到 {target}"


class TestStatusTransitionsCompleteness:
    """状态转换矩阵完整性校验"""

    def test_all_valid_statuses_covered(self):
        """所有合法状态都应在转换矩阵中（作为 key 或允许的目标）"""
        # 作为 key
        keys = set(STATUS_TRANSITIONS.keys())
        # 作为目标值
        targets = set()
        for allowed in STATUS_TRANSITIONS.values():
            targets.update(allowed)
        # 确保所有合法状态都在矩阵中出现
        assert VALID_STATUSES == keys | targets | {"已关闭"}

    def test_no_invalid_targets(self):
        """转换矩阵中不应包含非法状态值"""
        for from_status, allowed in STATUS_TRANSITIONS.items():
            for to_status in allowed:
                assert to_status in VALID_STATUSES, \
                    f"非法目标状态: {from_status} → {to_status}"
