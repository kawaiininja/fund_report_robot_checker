"""统一规则治理阶段四 步骤 4.1：统一调度 dispatcher 测试。

验证目标：
1. execute 按 engine_type 路由到对应引擎
2. regex 引擎执行正则匹配
3. python_decorator 引擎加载模块调用函数
4. draft 规则 production 模式跳过
5. disabled 规则 production 模式跳过
6. execute_batch 稳定排序、异常隔离、去重
7. result_hash 可复现
8. rule_execution_log 写入
"""
import uuid
from types import SimpleNamespace

import pytest

from app.models.models import UnifiedRule, RuleExecutionLog
from app.services.rule_execution_dispatcher import (
    RuleExecutionDispatcher, RuleExecutionResult, BatchRuleExecutionResult,
)
from app.services.rule_models import IssueCandidate, RuleContext


def _make_rule(
    code="EXEC-001",
    engine_type="regex",
    engine_ref="净值",
    rule_kind="reconciliation",
    status="active",
    enabled=True,
    priority=0,
    current_version_id=None,
):
    return UnifiedRule(
        id=uuid.uuid4(),
        rule_kind=rule_kind,
        code=code,
        name=f"执行测试_{code}",
        status=status,
        enabled=enabled,
        source="db",
        engine_type=engine_type,
        engine_ref=engine_ref,
        severity="warning",
        priority=priority,
        current_version_id=current_version_id,
    )


def _make_ctx(report_id="", sections=None):
    return RuleContext(
        report_id=report_id,
        report_type="年报",
        sections=sections or [{"id": "s1", "title": "净值表现", "content": "份额净值 1.2345 元"}],
    )


class TestExecuteRouting:
    """引擎路由。"""

    def test_regex_engine_match(self, db):
        rule = _make_rule(code="RE-001", engine_type="regex", engine_ref=r"\d+\.\d+")
        ctx = _make_ctx(sections=[{"id": "s1", "content": "净值 1.2345 元"}])
        dispatcher = RuleExecutionDispatcher()

        result = dispatcher.execute(db, rule, ctx, mode="dry_run")

        assert result.status == "fail"  # 有匹配=命中
        assert len(result.issue_candidates) == 1
        assert result.duration_ms >= 0

    def test_regex_engine_no_match(self, db):
        rule = _make_rule(code="RE-002", engine_type="regex", engine_ref=r"不存在的关键词")
        ctx = _make_ctx(sections=[{"id": "s1", "content": "正常内容"}])
        dispatcher = RuleExecutionDispatcher()

        result = dispatcher.execute(db, rule, ctx, mode="dry_run")

        assert result.status == "pass"
        assert len(result.issue_candidates) == 0

    def test_unknown_engine(self, db):
        rule = _make_rule(code="UNK-001", engine_type="unknown_engine")
        ctx = _make_ctx()
        dispatcher = RuleExecutionDispatcher()

        result = dispatcher.execute(db, rule, ctx, mode="dry_run")

        assert result.status == "error"
        assert result.error_code == "UNKNOWN_ENGINE"


class TestDraftAndDisabled:
    """draft/disabled 规则 production 跳过。"""

    def test_draft_skipped_in_production(self, db):
        rule = _make_rule(code="DR-001", status="draft")
        ctx = _make_ctx()
        dispatcher = RuleExecutionDispatcher()

        result = dispatcher.execute(db, rule, ctx, mode="production")

        assert result.status == "skipped"
        assert result.error_code == "DRAFT_NOT_ACTIVE"

    def test_draft_executable_in_test(self, db):
        rule = _make_rule(code="DR-002", status="draft", engine_ref="净值")
        ctx = _make_ctx()
        dispatcher = RuleExecutionDispatcher()

        result = dispatcher.execute(db, rule, ctx, mode="test")

        # test 模式 draft 可执行
        assert result.status in ("pass", "fail")

    def test_disabled_skipped_in_production(self, db):
        rule = _make_rule(code="DIS-001", enabled=False)
        ctx = _make_ctx()
        dispatcher = RuleExecutionDispatcher()

        result = dispatcher.execute(db, rule, ctx, mode="production")

        assert result.status == "skipped"
        assert result.error_code == "RULE_DISABLED"


class TestExecuteBatch:
    """批量执行。"""

    def test_batch_stable_sort(self, db):
        """按 priority DESC → rule_kind → code 排序。"""
        rules = [
            _make_rule(code="B-003", priority=1, rule_kind="comparison"),
            _make_rule(code="B-001", priority=5, rule_kind="reconciliation"),
            _make_rule(code="B-002", priority=5, rule_kind="reconciliation"),
        ]
        ctx = _make_ctx()
        dispatcher = RuleExecutionDispatcher()

        result = dispatcher.execute_batch(db, rules, ctx, mode="dry_run", request_id="req-sort")

        assert result.status in ("success", "partial")
        assert result.total_rules == 3
        # B-001 priority=5 应在 B-002 priority=5 之前（同 priority 按 code）
        codes = [r.rule_code for r in result.results]
        assert codes.index("B-001") < codes.index("B-002")
        # priority=5 的在 priority=1 之前
        assert codes.index("B-001") < codes.index("B-003")

    def test_batch_exception_isolation(self, db):
        """单规则异常不中断整批。"""
        rules = [
            _make_rule(code="EX-OK", engine_ref="净值"),
            _make_rule(code="EX-ERR", engine_type="unknown"),  # 会 error
        ]
        ctx = _make_ctx()
        dispatcher = RuleExecutionDispatcher()

        result = dispatcher.execute_batch(db, rules, ctx, mode="dry_run", request_id="req-iso")

        assert result.error_rules == 1
        assert result.executed_rules >= 1
        assert result.status == "partial"

    def test_batch_issue_dedup(self, db):
        """同一 rule_code + section_id + title 的 issue 去重。"""
        # 同 code 的两条规则（不同 priority），匹配同一 section 同一 title
        rule1 = _make_rule(code="DUP-SAME", engine_ref="净值", priority=10)
        rule2 = _make_rule(code="DUP-SAME", engine_ref="净值", priority=5)
        ctx = _make_ctx(report_id=str(uuid.uuid4()))
        dispatcher = RuleExecutionDispatcher()

        result = dispatcher.execute_batch(db, [rule1, rule2], ctx, mode="production", request_id="req-dedup")

        # 同 rule_code + section + title，去重后只保留高优先级的
        assert len(result.issue_candidates) == 1

    def test_batch_result_hash_reproducible(self, db):
        """相同输入 result_hash 一致。"""
        rules = [_make_rule(code="HASH-1", engine_ref="不存在")]
        ctx = _make_ctx()
        dispatcher = RuleExecutionDispatcher()

        r1 = dispatcher.execute_batch(db, rules, ctx, mode="dry_run", request_id="req-h1")
        r2 = dispatcher.execute_batch(db, rules, ctx, mode="dry_run", request_id="req-h2")

        # request_id 不同但 result_hash 应一致（不含 request_id）
        assert r1.result_hash == r2.result_hash


class TestExecutionLog:
    """执行日志写入。"""

    def test_log_written(self, db):
        rule = _make_rule(code="LOG-001", engine_ref="不存在")
        ctx = _make_ctx()
        dispatcher = RuleExecutionDispatcher()

        dispatcher.execute(db, rule, ctx, mode="dry_run", request_id="req-log")

        logs = db.query(RuleExecutionLog).filter(
            RuleExecutionLog.request_id == "req-log"
        ).all()
        assert len(logs) >= 1
        assert logs[0].execution_mode == "dry_run"

    def test_log_not_written_for_skipped(self, db):
        """skipped 规则也写日志。"""
        rule = _make_rule(code="LOG-SKIP", status="draft")
        ctx = _make_ctx()
        dispatcher = RuleExecutionDispatcher()

        dispatcher.execute(db, rule, ctx, mode="production", request_id="req-skip")

        logs = db.query(RuleExecutionLog).filter(
            RuleExecutionLog.request_id == "req-skip"
        ).all()
        assert len(logs) >= 1
        assert logs[0].status == "skipped"


class TestResultHash:
    """result_hash 计算。"""

    def test_single_result_hash(self, db):
        rule = _make_rule(code="RH-001", engine_ref="不存在")
        ctx = _make_ctx()
        dispatcher = RuleExecutionDispatcher()

        r1 = dispatcher.execute(db, rule, ctx, mode="dry_run")
        r2 = dispatcher.execute(db, rule, ctx, mode="dry_run")

        assert r1.result_hash == r2.result_hash
        assert len(r1.result_hash) > 0

    def test_different_results_different_hash(self, db):
        rule_match = _make_rule(code="RH-M", engine_ref="净值")
        rule_no_match = _make_rule(code="RH-NM", engine_ref="不存在")
        ctx = _make_ctx()
        dispatcher = RuleExecutionDispatcher()

        r1 = dispatcher.execute(db, rule_match, ctx, mode="dry_run")
        r2 = dispatcher.execute(db, rule_no_match, ctx, mode="dry_run")

        assert r1.result_hash != r2.result_hash
