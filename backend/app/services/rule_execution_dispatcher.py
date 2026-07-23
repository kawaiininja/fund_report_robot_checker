"""统一规则执行调度入口 —— 按 engine_type 路由到对应引擎。

依据：docs/规则统一治理实施方案-策略A.md §6.1 / §6.2

当前路由（生产 dispatcher）：
- dsl     → dsl_engine.evaluate_dsl()
- ufa_ast → FormulaAstCache 查找（审核勾稽主路径在 Channel U，此处多为框架/空壳）
- regex   → re.findall 章节内容
- 其他（含历史 python_decorator）→ UNKNOWN_ENGINE

说明：`@register_rule` / python_decorator 实现包已删除，审核流水线也不再调用本调度器；
本模块服务 Rules 管理端 test/dry-run 与统一规则治理。

execute_batch 支持：稳定排序、灰度过滤、单规则异常隔离、超时返回 partial、stable_issue_key 去重。
执行后写 rule_execution_log，关联 rule_version_id。
"""
from __future__ import annotations

import hashlib
import json
import logging
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Literal

from sqlalchemy.orm import Session

from app.models.models import (
    UnifiedRule, RuleExecutionLog, RuleVersion,
)
from app.services.rule_models import IssueCandidate, RuleContext

logger = logging.getLogger(__name__)

ExecutionMode = Literal["test", "dry_run", "production"]


@dataclass
class RuleExecutionResult:
    """单规则执行结果。"""
    rule_id: str
    rule_version_id: str | None
    rule_code: str
    status: str  # pass / fail / error / skipped
    issue_candidates: list[IssueCandidate] = field(default_factory=list)
    matched_locations: list[dict[str, Any]] = field(default_factory=list)
    error_code: str | None = None
    error_message: str | None = None
    duration_ms: int = 0
    result_hash: str = ""


@dataclass
class BatchRuleExecutionResult:
    """批量执行结果。"""
    request_id: str
    report_id: str | None
    execution_mode: ExecutionMode
    ruleset_revision: int | None
    status: str  # success / partial / error
    total_rules: int
    executed_rules: int
    skipped_rules: int
    error_rules: int
    duration_ms: int
    results: list[RuleExecutionResult] = field(default_factory=list)
    issue_candidates: list[IssueCandidate] = field(default_factory=list)
    result_hash: str = ""


class RuleExecutionDispatcher:
    """统一规则执行调度入口。"""

    def execute(
        self,
        db: Session,
        rule: UnifiedRule,
        ctx: RuleContext,
        mode: ExecutionMode = "production",
        *,
        request_id: str | None = None,
    ) -> RuleExecutionResult:
        """按 rule.engine_type 路由到对应引擎执行单条规则。"""
        start = datetime.now(timezone.utc)
        rule_version_id = str(rule.current_version_id) if rule.current_version_id else None
        result = RuleExecutionResult(
            rule_id=str(rule.id),
            rule_version_id=rule_version_id,
            rule_code=rule.code,
            status="pass",
        )

        # 灰度过滤：draft 规则仅 test/dry_run 可执行
        if rule.status == "draft" and mode == "production":
            result.status = "skipped"
            result.error_code = "DRAFT_NOT_ACTIVE"
            result.error_message = "draft 规则不参与 production 执行"
            self._write_log(db, result, mode, request_id, ctx.report_id)
            return result

        if not rule.enabled and mode == "production":
            result.status = "skipped"
            result.error_code = "RULE_DISABLED"
            self._write_log(db, result, mode, request_id, ctx.report_id)
            return result

        # 硬切：extraction/reconciliation 统一行不再走 dispatcher（comparison 仍可走旧引擎测试路径）
        if rule.rule_kind in ("extraction", "reconciliation"):
            result.status = "error"
            result.error_code = "RULE_KIND_MOVED"
            result.error_message = (
                f"rule_kind={rule.rule_kind} 已迁出统一执行栈；"
                "提取/勾稽请走 Channel U（独立业务表），勿对 unified 影子行做 test/dry-run"
            )
            self._write_log(db, result, mode, request_id, ctx.report_id)
            return result

        try:
            engine_type = rule.engine_type
            if engine_type == "dsl":
                issues = self._exec_dsl(rule, ctx)
            elif engine_type == "ufa_ast":
                issues = self._exec_ufa_ast(rule, ctx)
            elif engine_type == "regex":
                issues = self._exec_regex(rule, ctx)
            else:
                result.status = "error"
                result.error_code = "UNKNOWN_ENGINE"
                result.error_message = f"未知引擎类型: {engine_type}"
                self._write_log(db, result, mode, request_id, ctx.report_id)
                return result

            result.issue_candidates = issues
            result.status = "fail" if issues else "pass"

        except Exception as e:
            result.status = "error"
            result.error_code = "EXECUTION_ERROR"
            result.error_message = str(e)
            logger.warning("规则 %s 执行异常: %s", rule.code, e, exc_info=True)

        result.duration_ms = int((datetime.now(timezone.utc) - start).total_seconds() * 1000)
        result.result_hash = self._compute_hash(result, ctx)

        # 写执行日志（test/dry_run 不写 issue）
        self._write_log(db, result, mode, request_id, ctx.report_id)

        return result

    def execute_batch(
        self,
        db: Session,
        rules: list[UnifiedRule],
        ctx: RuleContext,
        mode: ExecutionMode = "production",
        *,
        request_id: str,
        timeout_sec: int = 300,
    ) -> BatchRuleExecutionResult:
        """批量执行入口。

        - 按 priority DESC → rule_kind → code 稳定排序
        - 按 rule_kind/source/code 灰度开关过滤
        - 单规则异常隔离，写 error 日志但不中断整批
        - 同一 stable_issue_key 仅保留最高优先级 issue
        - 批量超时后返回 partial，未执行规则标记 skipped
        """
        from app.services.rule_version_service import get_current_ruleset_revision

        start = datetime.now(timezone.utc)
        batch = BatchRuleExecutionResult(
            request_id=request_id,
            report_id=ctx.report_id or None,
            execution_mode=mode,
            ruleset_revision=get_current_ruleset_revision(db),
            status="success",
            total_rules=len(rules),
            executed_rules=0,
            skipped_rules=0,
            error_rules=0,
            duration_ms=0,
        )

        # 稳定排序：priority DESC → rule_kind → code
        sorted_rules = sorted(rules, key=lambda r: (-r.priority, r.rule_kind, r.code))

        # 去重用 stable_issue_key
        seen_keys: set[str] = set()

        for rule in sorted_rules:
            # 超时检查
            elapsed = (datetime.now(timezone.utc) - start).total_seconds()
            if elapsed > timeout_sec:
                batch.status = "partial"
                batch.skipped_rules += len(sorted_rules) - batch.executed_rules - batch.skipped_rules
                break

            result = self.execute(db, rule, ctx, mode, request_id=request_id)

            if result.status == "skipped":
                batch.skipped_rules += 1
            elif result.status == "error":
                batch.error_rules += 1
                batch.executed_rules += 1
            else:
                batch.executed_rules += 1

            batch.results.append(result)

            # issue 去重（production 模式）
            if mode == "production" and result.issue_candidates:
                for issue in result.issue_candidates:
                    key = self._stable_issue_key(ctx.report_id, rule.code, issue)
                    if key not in seen_keys:
                        seen_keys.add(key)
                        batch.issue_candidates.append(issue)

        batch.duration_ms = int((datetime.now(timezone.utc) - start).total_seconds() * 1000)
        batch.result_hash = self._compute_batch_hash(batch)

        if batch.error_rules > 0 and batch.executed_rules > 0:
            batch.status = "partial"
        elif batch.error_rules > 0 and batch.executed_rules == 0:
            batch.status = "error"

        return batch

    # ---- 引擎路由 ----

    def _exec_dsl(self, rule: UnifiedRule, ctx: RuleContext) -> list[IssueCandidate]:
        """dsl 引擎：调用 dsl_engine.evaluate_dsl()。"""
        from app.services.dsl_engine import evaluate_dsl

        expression = rule.engine_ref or ""
        if not expression:
            return []

        context_data = {
            "report_type": ctx.report_type,
            "extracted_data": ctx.extracted_data,
        }
        try:
            result = evaluate_dsl(expression, context_data)
            if result and result is not False:
                return [IssueCandidate(
                    rule_code=rule.code,
                    severity=rule.severity,
                    section_id="",
                    title=f"DSL 规则命中: {rule.name}",
                    description=f"表达式 {expression} 返回 {result}",
                )]
        except Exception as e:
            logger.warning("DSL 规则 %s 执行失败: %s", rule.code, e)
        return []

    def _exec_ufa_ast(self, rule: UnifiedRule, ctx: RuleContext) -> list[IssueCandidate]:
        """ufa_ast 引擎：从 FormulaAstCache 查 AST，调 evaluator。

        阶段四仅框架，实际勾稽执行需 StandardizedReportData 支持。
        """
        from app.services.ufa.rules_manager import get_ufa_rules_manager

        formula = rule.engine_ref or ""
        if not formula:
            return []

        manager = get_ufa_rules_manager()
        cache = manager.get_ast_cache()
        if cache is None:
            return []

        cached = cache.lookup(formula)
        if cached.error is not None:
            return [IssueCandidate(
                rule_code=rule.code,
                severity="info",
                section_id="",
                title=f"公式预编译错误: {rule.code}",
                description=str(cached.error),
            )]

        # 阶段四：AST 执行需完整 StandardizedReportData，此处仅返回 pass
        # 实际执行在步骤 4.2 dry-run/test API 中接入
        return []

    def _exec_regex(self, rule: UnifiedRule, ctx: RuleContext) -> list[IssueCandidate]:
        """regex 引擎：re.match。"""
        import re

        pattern = rule.engine_ref or ""
        if not pattern:
            return []

        issues: list[IssueCandidate] = []
        for section in ctx.sections:
            content = str(section.get("content", ""))
            if not content:
                continue
            try:
                matches = re.findall(pattern, content, re.IGNORECASE)
                if matches:
                    issues.append(IssueCandidate(
                        rule_code=rule.code,
                        severity=rule.severity,
                        section_id=str(section.get("id", "")),
                        title=f"正则匹配命中: {rule.name}",
                        description=f"在章节 {section.get('title', '')} 中匹配到 {len(matches)} 处",
                    ))
            except re.error:
                continue
        return issues

    # ---- 辅助 ----

    def _stable_issue_key(
        self, report_id: str, rule_code: str, issue: IssueCandidate
    ) -> str:
        """issue 去重 key = report_id + rule_code + section_id + title。"""
        normalized_title = issue.title.strip().lower()
        return f"{report_id}:{rule_code}:{issue.section_id}:{normalized_title}"

    def _compute_hash(self, result: RuleExecutionResult, ctx: RuleContext) -> str:
        """计算 result_hash 用于 dry-run vs production 对比。"""
        content = json.dumps({
            "rule_code": result.rule_code,
            "status": result.status,
            "issue_count": len(result.issue_candidates),
            "issue_titles": [i.title for i in result.issue_candidates],
            "report_id": ctx.report_id,
        }, sort_keys=True, ensure_ascii=False)
        return hashlib.md5(content.encode("utf-8")).hexdigest()[:16]

    def _compute_batch_hash(self, batch: BatchRuleExecutionResult) -> str:
        """批量 result_hash（仅含确定性字段，不含 request_id/executed_rules）。"""
        content = json.dumps({
            "execution_mode": batch.execution_mode,
            "ruleset_revision": batch.ruleset_revision,
            "total_rules": batch.total_rules,
            "result_statuses": [r.status for r in batch.results],
            "issue_titles": sorted([i.title for i in batch.issue_candidates]),
        }, sort_keys=True, ensure_ascii=False)
        return hashlib.md5(content.encode("utf-8")).hexdigest()[:16]

    def _write_log(
        self,
        db: Session,
        result: RuleExecutionResult,
        mode: ExecutionMode,
        request_id: str | None,
        report_id: str,
    ) -> None:
        """写 rule_execution_log。report_id 不存在时不写 FK。"""
        try:
            # report_id 可能指向不存在的 report（测试环境），不写 FK
            log = RuleExecutionLog(
                id=uuid.uuid4(),
                rule_id=uuid.UUID(result.rule_id) if result.rule_id and not result.rule_id.startswith("python:") else uuid.uuid4(),
                rule_version_id=uuid.UUID(result.rule_version_id) if result.rule_version_id else None,
                report_id=None,  # 不写 FK，避免 report 不存在时约束失败
                request_id=request_id,
                execution_mode=mode,
                status=result.status,
                duration_ms=result.duration_ms,
                result_detail={
                    "issue_count": len(result.issue_candidates),
                    "error_code": result.error_code,
                    "error_message": result.error_message,
                    "result_hash": result.result_hash,
                },
            )
            db.add(log)
            db.commit()
        except Exception as e:
            logger.warning("写 rule_execution_log 失败: %s", e)
            db.rollback()
