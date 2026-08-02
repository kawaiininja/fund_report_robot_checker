"""H-1 / H-2 修复验证测试

H-1: reports.py 不再是 God Object（Pipeline 已提取到 services/audit_pipeline.py，导出已提取到 services/export.py）
H-2: LLM 复核从串行改为并发（asyncio.gather + Semaphore + 总超时）
"""

import asyncio
import inspect
import pytest
import time
from unittest.mock import AsyncMock, MagicMock, patch
from datetime import datetime, timezone


# ============================================================
# H-1: 架构拆分验证
# ============================================================

class TestH1_ArchitectureRefactor:
    """验证 _run_audit_pipeline 和 CSV 导出已从 reports.py 中提取"""

    def test_pipeline_in_services_not_routers(self):
        """run_audit_pipeline 应在 services/audit_pipeline.py 中可导入"""
        from app.services.audit_pipeline import run_audit_pipeline
        assert callable(run_audit_pipeline)

    def test_export_in_services(self):
        """CSV 导出函数应在 services/export.py 中可导入"""
        from app.services.export import (
            reports_csv_stream,
            count_issues,
            batch_count_issues,
            _empty_counts,
        )
        assert callable(reports_csv_stream)
        assert callable(count_issues)
        assert callable(batch_count_issues)
        assert _empty_counts() == {"danger": 0, "warning": 0, "info": 0, "skip": 0}

    def test_reports_router_no_pipeline(self):
        """reports.py 路由模块不应再包含 _run_audit_pipeline 定义"""
        import app.routers.reports as reports_module

        assert not hasattr(reports_module, "_run_audit_pipeline"), (
            "_run_audit_pipeline 仍定义在 reports.py 中，应已提取到 services/audit_pipeline.py"
        )

        assert hasattr(reports_module, "run_audit_pipeline"), (
            "reports.py 应导入 run_audit_pipeline from services.audit_pipeline"
        )

    def test_reports_router_uses_imported_pipeline(self):
        """reports.py 的 trigger_audit 端点存在"""
        from app.routers.reports import router

        route_names = [r.name for r in router.routes if hasattr(r, "name")]
        assert "trigger_audit" in route_names

    def test_scanner_uses_services_pipeline(self):
        """scanner.py 应从 services/extraction_pipeline 导入 run_extraction_pipeline"""
        import app.services.scanner as scanner_module

        source = inspect.getsource(scanner_module)
        assert "from ..routers.reports import _run_audit_pipeline" not in source, (
            "scanner.py 仍从 reports.py 导入 _run_audit_pipeline，应改为从 services 导入"
        )
        assert "from ..services.extraction_pipeline import run_extraction_pipeline" in source, (
            "scanner.py 应从 services.extraction_pipeline 导入 run_extraction_pipeline"
        )

    def test_reports_router_line_count_reduced(self):
        """reports.py 行数应显著减少（原 1211 行；安全加固 ed2831c/8bcd365
        与提取管道改进后基线 742，阈值 < 800 防再度膨胀）"""
        import app.routers.reports as reports_module
        source_lines = len(inspect.getsource(reports_module).splitlines())
        assert source_lines < 800, (
            f"reports.py 仍有 {source_lines} 行，预期 < 800 行（原 1211 行）"
        )

    def test_pipeline_filter_via_shared_runtime(self):
        """Stage 4 复核循环唯一实现：channel_l_runtime.run_filter_for_pipeline

        Task 5 起 _batch_llm_review/_review_single_issue 已删除，
        pipeline 与按需路径共用运行时的唯一 LLM 复核循环。
        """
        import app.services.audit_pipeline as pipeline_module
        from app.services.channel_l_runtime import run_filter_for_pipeline

        assert callable(run_filter_for_pipeline)
        assert not hasattr(pipeline_module, "_batch_llm_review"), (
            "_batch_llm_review 应已迁移到 channel_l_runtime，禁止双循环并存"
        )
        assert not hasattr(pipeline_module, "_review_single_issue")


# ============================================================
# H-2: LLM 并发复核验证
# ============================================================

class TestH2_ConcurrentLLMReview:
    """验证 LLM 复核使用 asyncio.gather + Semaphore + 超时

    Task 5 起复核循环唯一实现迁移至 channel_l_runtime.run_filter_for_pipeline，
    本组测试经该入口验证并发/否决/未复核/超时语义（skill_version=None →
    空模板路径，直接调传入的 review_fn，与旧 _batch_llm_review 行为一致）。
    """

    @pytest.fixture
    def mock_structured(self):
        """模拟 structured 对象（含 sections）"""
        section = MagicMock()
        section.id = "sec1"
        section.full_text = "测试章节内容"
        structured = MagicMock()
        structured.sections = [section]
        return structured

    @pytest.fixture
    def mock_rule_map(self):
        """模拟 rule_map"""
        rule = MagicMock()
        rule.id = "rule-001"
        rule.description = "测试规则描述"
        return {"R001": rule}

    @pytest.fixture
    def mock_candidates(self):
        """模拟 10 个 IssueCandidate"""
        candidates = []
        for i in range(10):
            c = MagicMock()
            c.rule_code = "R001"
            c.section_id = "sec1"
            c.title = f"测试问题 {i}"
            c.description = f"问题描述 {i}"
            c.node_id = None
            candidates.append(c)
        return candidates

    @pytest.mark.asyncio
    async def test_concurrent_review_faster_than_serial(self, mock_candidates, mock_structured, mock_rule_map):
        """并发复核应比串行快（10 个 issue × 0.1s/个，串行需 1s，并发 < 0.5s）"""
        from app.services.channel_l_runtime import run_filter_for_pipeline

        async def slow_review(**kwargs):
            await asyncio.sleep(0.1)
            return {"confirmed": True, "reasoning": "确认", "confidence": 0.9}

        with patch("app.services.channel_l_runtime.settings") as mock_settings:
            mock_settings.LLM_API_KEY = "test-key"
            start = time.monotonic()
            results = await run_filter_for_pipeline(
                candidates=mock_candidates,
                structured=mock_structured,
                rule_map=mock_rule_map,
                call_llm_for_review=slow_review,
            )
            elapsed = time.monotonic() - start

        # 10 个 issue，并发度 5，理论耗时 ≈ 0.2s（2 批 × 0.1s）
        assert elapsed < 0.6, f"并发复核耗时 {elapsed:.2f}s，预期 < 0.6s（串行需 1.0s）"

        # 所有结果非 None 且 skip=False（confirmed=True 不跳过）
        for r in results:
            assert r is not None
            assert r.get("skip") is False

    @pytest.mark.asyncio
    async def test_confirmed_false_skipped(self, mock_candidates, mock_structured, mock_rule_map):
        """LLM 明确否决（confirmed=False）的 issue 应返回 None 标记跳过"""
        from app.services.channel_l_runtime import run_filter_for_pipeline

        async def reject_review(**kwargs):
            return {"confirmed": False, "reasoning": "误报", "confidence": 0.9}

        with patch("app.services.channel_l_runtime.settings") as mock_settings:
            mock_settings.LLM_API_KEY = "test-key"
            results = await run_filter_for_pipeline(
                candidates=mock_candidates,
                structured=mock_structured,
                rule_map=mock_rule_map,
                call_llm_for_review=reject_review,
            )

        for r in results:
            assert r is None, "confirmed=False 的 issue 应返回 None 表示跳过"

    @pytest.mark.asyncio
    async def test_confirmed_none_marked_unreviewed(self, mock_candidates, mock_structured, mock_rule_map):
        """LLM 返回 confirmed=None 时应标记为未复核"""
        from app.services.channel_l_runtime import run_filter_for_pipeline

        async def unreviewed_review(**kwargs):
            return {"confirmed": None, "reasoning": "调用失败", "confidence": 0.0}

        with patch("app.services.channel_l_runtime.settings") as mock_settings:
            mock_settings.LLM_API_KEY = "test-key"
            results = await run_filter_for_pipeline(
                candidates=mock_candidates,
                structured=mock_structured,
                rule_map=mock_rule_map,
                call_llm_for_review=unreviewed_review,
            )

        for r in results:
            assert r is not None, "confirmed=None 不应跳过，应保留"
            assert r.get("unreviewed") is True
            assert "[未复核]" in (r.get("ai_suggestion") or "")

    @pytest.mark.asyncio
    async def test_no_rule_no_review(self, mock_structured):
        """无对应规则的 candidate 不做复核，直接保留"""
        from app.services.channel_l_runtime import run_filter_for_pipeline

        candidate = MagicMock()
        candidate.rule_code = "NONEXISTENT"

        with patch("app.services.channel_l_runtime.settings") as mock_settings:
            mock_settings.LLM_API_KEY = "test-key"
            results = await run_filter_for_pipeline(
                candidates=[candidate],
                structured=mock_structured,
                rule_map={},
                call_llm_for_review=AsyncMock(),
            )

        assert len(results) == 1
        assert results[0] is not None
        assert results[0].get("skip") is False

    @pytest.mark.asyncio
    async def test_llm_review_disabled(self, mock_candidates, mock_structured, mock_rule_map):
        """复核未开启（缺 LLM key）时跳过复核，所有 issue 保留

        pipeline 侧 effective_llm_review=False 的 skip 路径为内联全保留；
        本测试覆盖运行时等价门：缺 LLM_API_KEY → 全部保留且不失败。
        """
        from app.services.channel_l_runtime import run_filter_for_pipeline

        with patch("app.services.channel_l_runtime.settings") as mock_settings:
            mock_settings.LLM_API_KEY = ""
            results = await run_filter_for_pipeline(
                candidates=mock_candidates,
                structured=mock_structured,
                rule_map=mock_rule_map,
                call_llm_for_review=AsyncMock(),
            )

        assert len(results) == len(mock_candidates)
        for r in results:
            assert r is not None
            assert r.get("skip") is False

    @pytest.mark.asyncio
    async def test_semaphore_limits_concurrency(self, mock_structured, mock_rule_map):
        """Semaphore 应限制并发数不超过 _LLM_REVIEW_CONCURRENCY"""
        from app.services.channel_l_runtime import _LLM_REVIEW_CONCURRENCY, run_filter_for_pipeline

        max_concurrent = 0
        current_concurrent = 0

        async def tracking_review(**kwargs):
            nonlocal max_concurrent, current_concurrent
            current_concurrent += 1
            max_concurrent = max(max_concurrent, current_concurrent)
            await asyncio.sleep(0.05)
            current_concurrent -= 1
            return {"confirmed": True, "reasoning": "OK", "confidence": 0.9}

        candidates = []
        for i in range(_LLM_REVIEW_CONCURRENCY * 3):
            c = MagicMock()
            c.rule_code = "R001"
            c.section_id = "sec1"
            candidates.append(c)

        with patch("app.services.channel_l_runtime.settings") as mock_settings:
            mock_settings.LLM_API_KEY = "test-key"
            await run_filter_for_pipeline(
                candidates=candidates,
                structured=mock_structured,
                rule_map=mock_rule_map,
                call_llm_for_review=tracking_review,
            )

        assert max_concurrent <= _LLM_REVIEW_CONCURRENCY, (
            f"最大并发数 {max_concurrent} 超过限制 {_LLM_REVIEW_CONCURRENCY}"
        )

    @pytest.mark.asyncio
    async def test_timeout_marks_unreviewed(self, mock_candidates, mock_structured, mock_rule_map):
        """整体超时后，未完成的 review 应标记为未复核"""
        from app.services.channel_l_runtime import run_filter_for_pipeline

        # 模拟超慢的 LLM 调用（远超超时时间）
        async def timeout_review(**kwargs):
            await asyncio.sleep(100)  # 远超超时
            return {"confirmed": True, "reasoning": "OK", "confidence": 0.9}

        # 用很短的超时来快速测试
        with patch("app.services.channel_l_runtime.settings") as mock_settings, \
             patch("app.services.channel_l_runtime._LLM_REVIEW_TIMEOUT_SEC", 0.2):
            mock_settings.LLM_API_KEY = "test-key"
            results = await run_filter_for_pipeline(
                candidates=mock_candidates,
                structured=mock_structured,
                rule_map=mock_rule_map,
                call_llm_for_review=timeout_review,
            )

        # 超时后，未完成的应标记为未复核
        unreviewed_count = sum(1 for r in results if r and r.get("unreviewed"))
        assert unreviewed_count > 0, "超时后应有未完成的 review 被标记为未复核"

    @pytest.mark.asyncio
    async def test_single_llm_failure_does_not_block_others(self, mock_structured, mock_rule_map):
        """单个 LLM 复核异常不应阻塞其他 issue"""
        from app.services.channel_l_runtime import run_filter_for_pipeline

        call_count = 0

        async def partially_failing_review(**kwargs):
            nonlocal call_count
            call_count += 1
            if call_count == 2:
                raise RuntimeError("LLM 调用失败")
            return {"confirmed": True, "reasoning": "OK", "confidence": 0.9}

        candidates = [MagicMock(rule_code="R001", section_id="sec1") for _ in range(5)]

        with patch("app.services.channel_l_runtime.settings") as mock_settings:
            mock_settings.LLM_API_KEY = "test-key"
            results = await run_filter_for_pipeline(
                candidates=candidates,
                structured=mock_structured,
                rule_map=mock_rule_map,
                call_llm_for_review=partially_failing_review,
            )

        # 所有 candidate 都应有结果（异常的不应阻塞）
        assert len(results) == 5
        # 异常的 issue 应保留（非 None）
        failed_result = results[1]
        assert failed_result is not None
        assert failed_result.get("skip") is False
