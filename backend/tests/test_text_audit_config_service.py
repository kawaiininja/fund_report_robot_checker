"""通道 C 文字审核配置服务测试 —— normalize / 快照合并 / 缓存 / 兜底 / 变更日志。"""

import uuid

import pytest

from app.models.models import (
    ConfigChangeLog,
    RulesetRevision,
    TextAuditConfig,
    TextAuditPromptSegment,
    TextAuditRule,
)
from app.services import text_audit_config_service as svc
from app.services.text_audit_config_service import (
    ConflictError,
    bump_and_log_change,
    get_builtin_snapshot,
    get_cached_revision,
    get_snapshot,
    invalidate,
    normalize_report_type,
)
from tests.conftest import _TestingSessionLocal, seed_user


@pytest.fixture(autouse=True)
def _clear_snapshot_cache():
    invalidate()
    yield
    invalidate()


@pytest.fixture()
def patch_session(monkeypatch):
    """让 service 的 get_snapshot 走测试内存库。"""
    monkeypatch.setattr(svc, "SessionLocal", _TestingSessionLocal)
    return _TestingSessionLocal


# ---- normalize_report_type ----


class TestNormalizeReportType:
    @pytest.mark.parametrize("raw", [None, "", "   ", "global", "GLOBAL", "default", "Default"])
    def test_empty_tokens(self, raw):
        assert normalize_report_type(raw) == ""

    @pytest.mark.parametrize("raw", ["annual", "ANNUAL", "Annual", "年报", " 年报 "])
    def test_annual(self, raw):
        assert normalize_report_type(raw) == "annual"

    @pytest.mark.parametrize("raw", ["semi", "SEMI", "中报", "半年报"])
    def test_semi(self, raw):
        assert normalize_report_type(raw) == "semi"

    @pytest.mark.parametrize(
        "raw",
        ["quarterly", "QUARTERLY", "季报", "一季报", "二季报", "三季报", "四季报",
         "q1", "q2", "q3", "q4", "Q1", "  Q2  "],
    )
    def test_quarterly_aliases_do_not_fall_through(self, raw):
        assert normalize_report_type(raw) == "quarterly"

    def test_unknown_strict_raises(self):
        with pytest.raises(ValueError):
            normalize_report_type("月报", strict=True)

    def test_unknown_non_strict_returns_empty(self):
        assert normalize_report_type("月报") == ""


# ---- get_builtin_snapshot ----


class TestBuiltinSnapshot:
    def test_revision_and_report_type(self):
        snap = get_builtin_snapshot()
        assert snap.revision == 0
        assert snap.report_type == ""

    def test_dimensions_match_appendix_a(self):
        snap = get_builtin_snapshot()
        assert [d.code for d in snap.dimensions] == [
            "disclosure_completeness",
            "text_compliance",
            "risk_disclosure",
            "format_norm",
            "semantic_consistency",
        ]
        assert [d.severity for d in snap.dimensions] == [
            "danger", "warning", "warning", "info", "warning",
        ]
        assert [d.sort_order for d in snap.dimensions] == [1, 2, 3, 4, 5]
        assert snap.dimensions[0].name == "法定披露完整性"

    def test_section_requirements_match_appendix_a(self):
        snap = get_builtin_snapshot()
        assert [s.code for s in snap.section_requirements] == [
            "sec1", "sec2", "sec3", "sec4", "sec5", "sec6", "sec7",
        ]
        sec7 = snap.section_requirements[-1]
        assert sec7.name == "其他重要信息"
        assert sec7.content == "披露影响投资者决策的其他重要事项及其说明"

    def test_banned_words(self):
        snap = get_builtin_snapshot()
        assert [w.code for w in snap.banned_words] == ["保证", "稳赚"]

    def test_prompt_segments(self):
        snap = get_builtin_snapshot()
        assert set(snap.prompt_segments) == {
            ("role_instruction", ""),
            ("cross_check_instruction", ""),
        }
        assert "基金定期报告文字审核专家" in snap.prompt_segments[("role_instruction", "")]

    def test_exec_params(self):
        snap = get_builtin_snapshot()
        assert snap.exec_params == {
            "confidence_downgrade_threshold": 0.6,
            "section_max_chars": 6000,
            "section_timeout_sec": 120,
            "llm_call_timeout_sec": 60,
            "section_max_retries": 1,
            "cross_check_max_sections": 10,
            "cross_check_excerpt_chars": 500,
        }
        assert isinstance(snap.exec_params["confidence_downgrade_threshold"], float)
        assert isinstance(snap.exec_params["section_max_chars"], int)


# ---- helpers ----


def _rule(rule_type, code, name="显示名", content="内容", severity="warning",
          report_type="", enabled=True, sort_order=0):
    return TextAuditRule(
        id=uuid.uuid4(), rule_type=rule_type, code=code, name=name, content=content,
        default_severity=severity, report_type=report_type, enabled=enabled,
        sort_order=sort_order,
    )


def _segment(segment_key, template_text="tpl", dimension_code="", report_type="", enabled=True):
    return TextAuditPromptSegment(
        id=uuid.uuid4(), segment_key=segment_key, dimension_code=dimension_code,
        template_text=template_text, report_type=report_type, enabled=enabled,
    )


def _config(key, value, report_type=""):
    return TextAuditConfig(id=uuid.uuid4(), key=key, value=value, report_type=report_type)


# ---- get_snapshot 合并规则 ----


class TestSnapshotMerge:
    def test_type_override_disables_global(self, db, patch_session):
        db.add(_rule("dimension", "risk_disclosure", sort_order=1))
        db.add(_rule("dimension", "risk_disclosure", report_type="annual", enabled=False))
        db.commit()

        snap_global = get_snapshot("")
        assert [d.code for d in snap_global.dimensions] == ["risk_disclosure"]

        invalidate()
        snap_annual = get_snapshot("annual")
        # 类型行 enabled=False 压掉全局行；合并后维度为空 → 兜底内置快照
        assert snap_annual == get_builtin_snapshot()

    def test_type_row_wins_over_global(self, db, patch_session):
        db.add(_rule("dimension", "text_compliance", content="全局内容", sort_order=1))
        db.add(_rule("dimension", "text_compliance", content="年报专属", report_type="annual"))
        db.commit()

        snap = get_snapshot("annual")
        assert len(snap.dimensions) == 1
        assert snap.dimensions[0].content == "年报专属"

    def test_global_disabled_dim_excluded(self, db, patch_session):
        db.add(_rule("dimension", "format_norm", enabled=False))
        db.add(_rule("dimension", "risk_disclosure", sort_order=1))
        db.commit()

        snap = get_snapshot("")
        assert [d.code for d in snap.dimensions] == ["risk_disclosure"]

    def test_sort_order(self, db, patch_session):
        db.add(_rule("dimension", "b_dim", sort_order=2))
        db.add(_rule("dimension", "a_dim", sort_order=1))
        db.commit()

        snap = get_snapshot("")
        assert [d.code for d in snap.dimensions] == ["a_dim", "b_dim"]

    def test_segment_merge_and_suppress(self, db, patch_session):
        db.add(_rule("dimension", "risk_disclosure"))
        db.add(_segment("role_instruction", "全局角色"))
        db.add(_segment("role_instruction", "年报角色", report_type="annual"))
        db.add(_segment("cross_check_instruction", "全局交叉"))
        db.add(_segment("cross_check_instruction", report_type="annual", enabled=False))
        db.commit()

        snap = get_snapshot("annual")
        assert snap.prompt_segments[("role_instruction", "")] == "年报角色"
        assert ("cross_check_instruction", "") not in snap.prompt_segments

    def test_exec_params_merge_and_type_parse(self, db, patch_session):
        db.add(_rule("dimension", "risk_disclosure"))
        db.add(_config("section_max_chars", "8000"))
        db.add(_config("section_max_chars", "4000", report_type="annual"))
        db.add(_config("confidence_downgrade_threshold", "0.75"))
        db.commit()

        snap = get_snapshot("annual")
        assert snap.exec_params["section_max_chars"] == 4000
        assert isinstance(snap.exec_params["section_max_chars"], int)
        assert snap.exec_params["confidence_downgrade_threshold"] == 0.75
        assert isinstance(snap.exec_params["confidence_downgrade_threshold"], float)

    def test_exec_param_invalid_value_falls_back_to_builtin(self, db, patch_session):
        db.add(_rule("dimension", "risk_disclosure"))
        db.add(_config("section_max_chars", "not-a-number"))
        db.commit()

        snap = get_snapshot("")
        assert snap.exec_params["section_max_chars"] == 6000

    def test_snapshot_revision_from_ruleset_revision(self, db, patch_session):
        db.add(RulesetRevision(id=1, revision=42))
        db.add(_rule("dimension", "risk_disclosure"))
        db.commit()

        snap = get_snapshot("")
        assert snap.revision == 42
        assert snap.report_type == ""

    def test_noncanonical_input_normalized(self, db, patch_session):
        db.add(_rule("dimension", "risk_disclosure", report_type="quarterly"))
        db.commit()

        snap = get_snapshot("Q3")
        assert snap.report_type == "quarterly"
        assert [d.code for d in snap.dimensions] == ["risk_disclosure"]


# ---- 缓存语义 ----


class TestCache:
    def test_cache_hit_then_invalidate(self, db, patch_session):
        db.add(_rule("dimension", "risk_disclosure"))
        db.commit()

        s1 = get_snapshot("")
        assert [d.code for d in s1.dimensions] == ["risk_disclosure"]
        assert get_cached_revision() is not None

        # 改库但未 invalidate：缓存照旧
        db.add(_rule("dimension", "format_norm", sort_order=2))
        db.commit()
        s2 = get_snapshot("")
        assert s2 is s1

        invalidate()
        assert get_cached_revision() is None
        s3 = get_snapshot("")
        assert [d.code for d in s3.dimensions] == ["risk_disclosure", "format_norm"]

    def test_cache_keyed_by_report_type(self, db, patch_session):
        db.add(_rule("dimension", "risk_disclosure"))
        db.add(_rule("dimension", "format_norm", report_type="annual"))
        db.commit()

        snap_global = get_snapshot("")
        snap_annual = get_snapshot("annual")
        assert [d.code for d in snap_global.dimensions] == ["risk_disclosure"]
        assert {d.code for d in snap_annual.dimensions} == {"risk_disclosure", "format_norm"}


# ---- 兜底 ----


class TestFallback:
    def test_load_throws_returns_builtin(self, monkeypatch):
        class _Boom:
            def __init__(self, *args, **kwargs):
                raise RuntimeError("db down")

        monkeypatch.setattr(svc, "SessionLocal", _Boom)
        snap = get_snapshot("")
        assert snap == get_builtin_snapshot()

    def test_empty_dimensions_returns_builtin(self, db, patch_session):
        snap = get_snapshot("")
        assert snap == get_builtin_snapshot()


# ---- bump_and_log_change ----


class TestBumpAndLogChange:
    def test_writes_changelog_and_bumps_revision(self, db):
        operator = seed_user(db)
        db.add(RulesetRevision(id=1, revision=5))
        db.commit()

        record = _rule("dimension", "risk_disclosure")
        db.add(record)
        db.commit()

        new_revision = bump_and_log_change(
            db,
            operator_id=operator.id,
            reason="更新维度",
            table_name="text_audit_rule",
            record_id=str(record.id),
            action="update",
            old={"content": "内容"},
            new={"content": "新内容"},
            changed_fields={"content": {"old": "内容", "new": "新内容"}},
            record=record,
            expected_record_version=1,
        )
        db.commit()

        assert new_revision == 6
        assert record.version == 2

        log = db.query(ConfigChangeLog).filter_by(table_name="text_audit_rule").one()
        assert log.action == "update"
        assert log.change_type == "explicit"
        assert log.operator_id == operator.id
        assert log.revision_before == 5
        assert log.revision_after == 6
        assert log.new_value == {"content": "新内容"}

        rev = db.query(RulesetRevision).filter_by(id=1).one()
        assert rev.revision == 6

    def test_creates_revision_row_if_missing(self, db):
        operator = seed_user(db)
        new_revision = bump_and_log_change(
            db,
            operator_id=operator.id,
            reason="首次变更",
            table_name="text_audit_config",
            record_id=str(uuid.uuid4()),
            action="create",
            old=None,
            new={"key": "section_max_chars", "value": "6000"},
            changed_fields=None,
        )
        db.commit()
        assert new_revision == 1

    def test_version_conflict_raises(self, db):
        operator = seed_user(db)
        record = _rule("dimension", "risk_disclosure")
        db.add(record)
        db.commit()
        assert record.version == 1

        with pytest.raises(ConflictError):
            bump_and_log_change(
                db,
                operator_id=operator.id,
                reason="并发冲突",
                table_name="text_audit_rule",
                record_id=str(record.id),
                action="update",
                old=None,
                new=None,
                changed_fields=None,
                record=record,
                expected_record_version=99,
            )
        db.rollback()
        assert record.version == 1


# ---- 附录 A seed 与内置快照等价性钉住 ----


class TestBuiltinSeedEquivalence:
    """把迁移 seed（附录 A，全部 report_type=''）写入测试库，
    断言 get_snapshot('') 与 get_builtin_snapshot() 逐字段相等。"""

    def test_snapshot_from_seed_equals_builtin(self, db, patch_session):
        rules = [
            # dimension 5 行
            ("dimension", "disclosure_completeness", "法定披露完整性",
             "检查是否遗漏法律法规要求的必须披露事项", "danger", 1),
            ("dimension", "text_compliance", "文字表述合规性",
             "检查是否使用了禁用词、绝对化表述或不当用语", "warning", 2),
            ("dimension", "risk_disclosure", "风险提示充分性",
             "检查风险提示是否覆盖要求的风险类别", "warning", 3),
            ("dimension", "format_norm", "格式规范性",
             "检查标题层级、编号连续性、标点使用等格式问题", "info", 4),
            ("dimension", "semantic_consistency", "语义一致性",
             "检查不同章节对同一事项的描述是否存在矛盾", "warning", 5),
            # section_requirement 7 行
            ("section_requirement", "sec1", "重要提示章节",
             "必须包含基金经理承诺、投资有风险提示", "warning", 1),
            ("section_requirement", "sec2", "基金简介章节",
             "必须完整披露基金基本信息", "warning", 2),
            ("section_requirement", "sec3", "主要财务指标/净值表现章节",
             "数据必须有文字说明", "warning", 3),
            ("section_requirement", "sec4", "管理人报告章节",
             "必须包含公平交易专项说明", "warning", 4),
            ("section_requirement", "sec5", "投资组合报告章节",
             "必须披露前十大重仓股、行业分布", "warning", 5),
            ("section_requirement", "sec6", "开放式基金份额变动章节",
             "必须说明份额变动原因", "warning", 6),
            ("section_requirement", "sec7", "其他重要信息",
             "披露影响投资者决策的其他重要事项及其说明", "warning", 7),
            # banned_word 2 行
            ("banned_word", "保证", "保证",
             "绝对化收益承诺用语，基金宣传推介与定期报告中禁止使用", "warning", 1),
            ("banned_word", "稳赚", "稳赚",
             "绝对化收益承诺用语，暗示保本保收益，禁止使用", "warning", 2),
        ]
        for rule_type, code, name, content, severity, sort_order in rules:
            db.add(_rule(rule_type, code, name=name, content=content,
                         severity=severity, sort_order=sort_order))

        db.add(_segment(
            "role_instruction",
            "你是一名基金定期报告文字审核专家。请对以下章节文本进行审核，检查以下维度的问题：",
        ))
        db.add(_segment(
            "cross_check_instruction",
            "你是基金定期报告审核专家。请检查以下不同章节之间是否存在表述矛盾或不一致。",
        ))

        configs = [
            ("confidence_downgrade_threshold", "0.6"),
            ("section_max_chars", "6000"),
            ("section_timeout_sec", "120"),
            ("llm_call_timeout_sec", "60"),
            ("section_max_retries", "1"),
            ("cross_check_max_sections", "10"),
            ("cross_check_excerpt_chars", "500"),
        ]
        for key, value in configs:
            db.add(_config(key, value))
        db.commit()

        snap = get_snapshot("")
        builtin = get_builtin_snapshot()

        assert snap.report_type == builtin.report_type == ""
        assert snap.revision == builtin.revision == 0
        assert snap.dimensions == builtin.dimensions
        assert snap.section_requirements == builtin.section_requirements
        assert snap.banned_words == builtin.banned_words
        assert dict(snap.prompt_segments) == dict(builtin.prompt_segments)
        assert dict(snap.exec_params) == dict(builtin.exec_params)


# ---- exec_params 解析加固 ----


class TestExecParamParsing:
    @pytest.mark.parametrize("raw", ["nan", "inf", "-inf", "-5", "not-a-number"])
    def test_float_param_invalid_falls_back(self, db, patch_session, raw):
        db.add(_rule("dimension", "risk_disclosure"))
        db.add(_config("confidence_downgrade_threshold", raw))
        db.commit()

        snap = get_snapshot("")
        assert snap.exec_params["confidence_downgrade_threshold"] == 0.6

    def test_float_param_zero_accepted(self, db, patch_session):
        """0 非负且有限 —— 读路径仅拒绝负数/非有限值，范围校验归 Task 4。"""
        db.add(_rule("dimension", "risk_disclosure"))
        db.add(_config("confidence_downgrade_threshold", "0"))
        db.commit()

        snap = get_snapshot("")
        assert snap.exec_params["confidence_downgrade_threshold"] == 0.0

    def test_int_param_rejects_float_string(self, db, patch_session):
        db.add(_rule("dimension", "risk_disclosure"))
        db.add(_config("section_max_chars", "8000.0"))
        db.commit()

        snap = get_snapshot("")
        assert snap.exec_params["section_max_chars"] == 6000

    def test_int_param_rejects_negative(self, db, patch_session):
        db.add(_rule("dimension", "risk_disclosure"))
        db.add(_config("section_max_chars", "-5"))
        db.commit()

        snap = get_snapshot("")
        assert snap.exec_params["section_max_chars"] == 6000


# ---- 快照不可变性 / 兜底不写缓存 ----


class TestSnapshotImmutabilityAndFallbackCache:
    def test_snapshot_mappings_are_read_only(self, db, patch_session):
        db.add(_rule("dimension", "risk_disclosure"))
        db.commit()

        snap = get_snapshot("")
        with pytest.raises(TypeError):
            snap.exec_params["section_max_chars"] = 1
        with pytest.raises(TypeError):
            snap.prompt_segments[("role_instruction", "")] = "x"

    def test_builtin_fallback_not_cached(self, db, patch_session):
        """维度为空 → 兜底内置快照，但不写缓存（下次调用应重试查库）。"""
        snap = get_snapshot("")
        assert snap == get_builtin_snapshot()
        assert get_cached_revision() is None

        # 补数据后无需 invalidate 即可拿到真快照
        db.add(_rule("dimension", "risk_disclosure"))
        db.commit()
        snap2 = get_snapshot("")
        assert [d.code for d in snap2.dimensions] == ["risk_disclosure"]
        assert get_cached_revision() is not None


# ---- 乐观锁 TOCTOU：重查 + 行锁 ----


class TestOptimisticLockRelock:
    def test_stale_in_memory_version_detected(self, db):
        """并发事务已 bump version：helper 必须以 DB 当前值（重查行）校验，
        而非调用方内存里的过期 version。"""
        operator = seed_user(db)
        record = _rule("dimension", "risk_disclosure")
        db.add(record)
        db.commit()
        assert record.version == 1

        # 模拟并发事务在另一会话中抢先提交 version=2
        other = _TestingSessionLocal()
        concurrent_row = other.query(TextAuditRule).filter_by(id=record.id).one()
        concurrent_row.version = 2
        other.commit()
        other.close()

        with pytest.raises(ConflictError):
            bump_and_log_change(
                db,
                operator_id=operator.id,
                reason="基于过期版本的修改",
                table_name="text_audit_rule",
                record_id=str(record.id),
                action="update",
                old=None,
                new=None,
                changed_fields=None,
                record=record,
                expected_record_version=1,  # 调用方内存里的旧 version
            )
        db.rollback()

    def test_pending_field_edits_survive_helper(self, db):
        """钉住 populate_existing 丢脏字段的 bug：调用方先改业务字段再调
        helper，commit 后字段修改与 version 递增须同次 UPDATE 落库。"""
        operator = seed_user(db)
        record = _rule("dimension", "risk_disclosure")
        db.add(record)
        db.commit()

        # Task 4 路由的自然写法：加载行 → 应用字段修改 → 调 helper → commit
        record.content = "NEW"
        bump_and_log_change(
            db,
            operator_id=operator.id,
            reason="正常更新",
            table_name="text_audit_rule",
            record_id=str(record.id),
            action="update",
            old={"content": "内容"},
            new={"content": "NEW"},
            changed_fields=None,
            record=record,
            expected_record_version=1,
        )
        db.commit()

        assert record.content == "NEW"
        assert record.version == 2
        # 用全新会话从 DB 复核，排除 identity map 假象
        fresh = _TestingSessionLocal()
        row = fresh.query(TextAuditRule).filter_by(id=record.id).one()
        fresh.close()
        assert row.content == "NEW"
        assert row.version == 2

    def test_increment_without_expected_version(self, db):
        """expected_record_version=None：跳过版本比对但仍递增（传 record 即递增）。"""
        operator = seed_user(db)
        record = _rule("dimension", "risk_disclosure")
        db.add(record)
        db.commit()

        bump_and_log_change(
            db,
            operator_id=operator.id,
            reason="无比对递增",
            table_name="text_audit_rule",
            record_id=str(record.id),
            action="update",
            old=None,
            new=None,
            changed_fields=None,
            record=record,
            expected_record_version=None,
        )
        db.commit()
        assert record.version == 2

    def test_record_deleted_concurrently_raises(self, db):
        operator = seed_user(db)
        record = _rule("dimension", "risk_disclosure")
        db.add(record)
        db.commit()

        other = _TestingSessionLocal()
        other.query(TextAuditRule).filter_by(id=record.id).delete()
        other.commit()
        other.close()

        with pytest.raises(ConflictError):
            bump_and_log_change(
                db,
                operator_id=operator.id,
                reason="行已被并发删除",
                table_name="text_audit_rule",
                record_id=str(record.id),
                action="update",
                old=None,
                new=None,
                changed_fields=None,
                record=record,
                expected_record_version=1,
            )
        db.rollback()
