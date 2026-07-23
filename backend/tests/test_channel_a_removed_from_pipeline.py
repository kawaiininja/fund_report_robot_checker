"""回归：审核流水线已退役通道 A（DSL / @register_rule）。

背景：
  rules/ 包删除后，run_rules 只加载 UnifiedRule(enabled+production)，
  生产库恒为 0，通道 A 空转。一期从 audit_pipeline 数值子任务摘除。

保留：
  Rules 管理页 / UnifiedRule / dry-run / rules_engine 模块本身
"""

import inspect

from app.services.audit_pipeline import run_audit_pipeline


class TestChannelARemovedFromPipeline:
    def test_numeric_subtask_does_not_call_run_rules(self):
        source = inspect.getsource(run_audit_pipeline)
        assert "run_rules(" not in source, (
            "run_audit_pipeline 不得再调用 run_rules（通道 A 已退役）"
        )
        assert "from ..services.rules_engine import" not in source
        assert "RuleContext(" not in source, (
            "run_audit_pipeline 不得再构建 RuleContext（通道 A 已退役）"
        )

    def test_numeric_subtask_keeps_channel_u_and_b(self):
        source = inspect.getsource(run_audit_pipeline)
        assert "run_channel_u" in source
        assert "run_db_validation" in source
        assert "run_text_audit" in source

    def test_no_ufa_store_load_for_channel_a(self):
        """通道 A 退役后不再为 RuleContext 预加载 ufa_store。"""
        source = inspect.getsource(run_audit_pipeline)
        assert "PostgresDataLoader" not in source
        assert "load_store" not in source

    def test_disabled_codes_still_passed_to_channel_u(self):
        source = inspect.getsource(run_audit_pipeline)
        assert "disabled_rule_codes=disabled_codes" in source
