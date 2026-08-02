"""Channel L 审计技能存储 —— ORM 模型与迁移覆盖测试

测试限制说明（SQLite vs PostgreSQL）：
- 测试库为 SQLite 内存库（conftest 将 JSONB→JSON、PG UUID→CHAR(36)）。
- SQLite 不强制 VARCHAR 长度：issue_source String(32) 的宽度约束仅 PG 生效，
  此处只验证模型映射可正常读写 9 字符（channel_l）与 32 字符值。
- slug 格式 CHECK（^[a-z0-9-]+$）使用 PG 正则运算符 `~`，SQLite 无此运算符，
  故只在迁移（ck_audit_skill_slug_format，PG）中声明，模型层不声明；
  对应拒绝测试仅在 PG 方言下运行，SQLite 下 skip。
- alter_column / 原生 UUID 为 PG 专属行为，已通过 `alembic downgrade -1 &&
  alembic upgrade head` 在本地 PG 验证（见迁移文件与任务提交说明）。
- 循环外键（audit_skill.published_version_id ↔ audit_skill_version.skill_id）
  与 unified_rule 同理：测试结束前须将指针 SET NULL，避免 conftest 清表时
  子表先删导致悬空引用（PRAGMA foreign_keys=ON）。
"""

import uuid

import pytest
from sqlalchemy.exc import IntegrityError

from app.models.models import AuditIssue, AuditSkill, AuditSkillRun, AuditSkillVersion
from tests.conftest import seed_fund, seed_issue, seed_report


def _make_skill(**kw):
    defaults = dict(
        slug="filter-non-ufa-issues",
        name="非 UFA 问题复核",
        description="test",
        mode="filter",
        status="draft",
    )
    defaults.update(kw)
    return AuditSkill(**defaults)


def _make_version(skill, **kw):
    defaults = dict(
        skill_id=skill.id,
        version=1,
        state="draft",
        title="v1",
        system_prompt="sys",
        user_prompt_template="{{issue_title}}",
        config={"scope": {"skip_ufa": True}},
    )
    defaults.update(kw)
    return AuditSkillVersion(**defaults)


def test_audit_skill_tables_exist(db):
    skill = AuditSkill(
        id="00000000-0000-0000-0000-000000000001",
        slug="filter-non-ufa-issues",
        name="非 UFA 问题复核",
        description="test",
        mode="filter",
        status="draft",
    )
    db.add(skill)
    db.flush()
    ver = AuditSkillVersion(
        id="00000000-0000-0000-0000-000000000002",
        skill_id=skill.id,
        version=1,
        state="draft",
        title="v1",
        system_prompt="sys",
        user_prompt_template="{{issue_title}}",
        config={"scope": {"skip_ufa": True}},
    )
    db.add(ver)
    db.flush()
    assert ver.skill_id == skill.id


def test_publish_pointer_settable_after_both_rows_exist(db):
    """循环 FK 可用：两行都落库后再写 published_version_id 发布指针。"""
    skill = _make_skill(id=uuid.uuid4())
    db.add(skill)
    db.flush()
    ver = _make_version(skill, id=uuid.uuid4())
    db.add(ver)
    db.flush()

    skill.published_version_id = ver.id
    skill.status = "published"
    ver.state = "published"
    db.flush()
    assert skill.published_version_id == ver.id

    # 还原指针，避免 conftest 清表时循环 FK 删除失败（同 unified_rule SET NULL）
    skill.published_version_id = None
    db.flush()


def test_audit_skill_run_insert(db):
    """运行台账：一行执行记录，快照指针指向不可变版本。"""
    fund = seed_fund(db)
    report = seed_report(db, fund)
    skill = _make_skill(id=uuid.uuid4())
    db.add(skill)
    db.flush()
    ver = _make_version(skill, id=uuid.uuid4())
    db.add(ver)
    db.flush()

    run = AuditSkillRun(
        id=uuid.uuid4(),
        skill_id=skill.id,
        skill_version_id=ver.id,
        report_id=report.id,
        trigger="robot",
        status="queued",
        progress={"done": 0, "total": 0, "message": ""},
        result_summary={},
    )
    db.add(run)
    db.flush()
    assert run.skill_version_id == ver.id
    assert run.attempt_count == 0


def test_issue_source_accepts_channel_l_and_32_chars(db):
    fund = seed_fund(db)
    report = seed_report(db, fund)
    i1 = seed_issue(db, report, issue_source="channel_l")
    i2 = seed_issue(db, report, issue_source="x" * 32)
    assert i1.issue_source == "channel_l"
    assert len(i2.issue_source) == 32


def test_audit_issue_skill_run_id_link(db):
    """问题溯源列：skill_run_id 可写入/置空（留存删除置 NULL，不级联删 issue）。"""
    fund = seed_fund(db)
    report = seed_report(db, fund)
    skill = _make_skill(id=uuid.uuid4())
    db.add(skill)
    db.flush()
    ver = _make_version(skill, id=uuid.uuid4())
    db.add(ver)
    db.flush()
    run = AuditSkillRun(
        id=uuid.uuid4(),
        skill_id=skill.id,
        skill_version_id=ver.id,
        report_id=report.id,
        trigger="pipeline",
        status="succeeded",
        progress={"done": 1, "total": 1, "message": "ok"},
        result_summary={"new_issue_ids": []},
    )
    db.add(run)
    db.flush()
    issue = seed_issue(db, report, issue_source="channel_l")
    issue.skill_run_id = run.id
    db.flush()
    assert issue.skill_run_id == run.id


def test_mode_check_rejects_bad_value(db):
    skill = _make_skill(id=uuid.uuid4(), mode="bad-mode")
    db.add(skill)
    with pytest.raises(IntegrityError):
        db.flush()
    db.rollback()


def test_version_state_check_rejects_bad_value(db):
    skill = _make_skill(id=uuid.uuid4())
    db.add(skill)
    db.flush()
    ver = _make_version(skill, id=uuid.uuid4(), state="bad-state")
    db.add(ver)
    with pytest.raises(IntegrityError):
        db.flush()
    db.rollback()


def test_unique_skill_id_version(db):
    skill = _make_skill(id=uuid.uuid4())
    db.add(skill)
    db.flush()
    db.add(_make_version(skill, id=uuid.uuid4(), version=1))
    db.flush()
    db.add(_make_version(skill, id=uuid.uuid4(), version=1, title="dup"))
    with pytest.raises(IntegrityError):
        db.flush()
    db.rollback()


def test_slug_format_check_rejects_bad_value_pg_only(db):
    """slug 正则 CHECK 仅 PG 强制（SQLite 无 `~` 正则运算符，模型层未声明）。"""
    if db.get_bind().dialect.name != "postgresql":
        pytest.skip("slug regex CHECK 为 PG 专属（迁移 ck_audit_skill_slug_format）")
    skill = _make_skill(id=uuid.uuid4(), slug="Bad_Slug")
    db.add(skill)
    with pytest.raises(IntegrityError):
        db.flush()
    db.rollback()
