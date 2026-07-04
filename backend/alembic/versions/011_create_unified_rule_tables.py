"""create unified rule tables

统一规则治理（策略 A）阶段一：建立统一 DB 表族 + 分类注册表。
依据 docs/规则统一治理实施方案-策略A.md §2.2 - §2.5、§2.8.2、§6.3.1。

Revision ID: 011_create_unified_rule_tables
Revises: 010_add_ufa_channel_tables
Create Date: 2026-06-28 20:15:00.000000

注意：
- unified_rule.current_version_id → rule_version.id 与 rule_version.rule_id → unified_rule.id
  构成循环外键，先建表时不带该 FK，最后用 op.create_foreign_key 补建。
- audit_issue 新增 unified_rule_id / rule_version_id nullable FK，兼容期与旧 rule_id 并存。
- JSONB GIN 索引提升适用范围过滤性能（R5 预防）。
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = "011_create_unified_rule_tables"
down_revision = "010_add_ufa_channel_tables"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # 1. rule_category —— 分类树节点
    op.create_table(
        "rule_category",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("parent_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("code", sa.String(length=50), nullable=False),
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column("icon", sa.String(length=10), nullable=True),
        sa.Column("rule_kind", sa.String(length=20), nullable=True),
        sa.Column("sort_order", sa.Integer(), nullable=False, server_default="0"),
        sa.ForeignKeyConstraint(["parent_id"], ["rule_category.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("code", name="uq_rule_category_code"),
    )
    op.create_index("ix_rule_category_parent", "rule_category", ["parent_id"])
    op.create_index("ix_rule_category_sort", "rule_category", ["sort_order"])

    # 2. unified_rule —— 统一规则主表（暂不带 current_version_id FK，循环外键稍后补建）
    op.create_table(
        "unified_rule",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("category_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("rule_kind", sa.String(length=20), nullable=False),
        sa.Column("code", sa.String(length=50), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("severity", sa.String(length=10), nullable=False, server_default="warning"),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("status", sa.String(length=20), nullable=False, server_default="draft"),
        sa.Column("source", sa.String(length=20), nullable=False, server_default="db"),
        sa.Column("engine_type", sa.String(length=20), nullable=False, server_default="dsl"),
        sa.Column("engine_ref", sa.String(length=200), nullable=True),
        sa.Column("import_batch_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("priority", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("effective_from", sa.Date(), nullable=True),
        sa.Column("effective_to", sa.Date(), nullable=True),
        sa.Column("applicable_fund_types", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("excluded_fund_types", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("applicable_fund_codes", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("excluded_fund_codes", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("applicable_report_types", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("skip_new_fund", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("source_fingerprint", sa.String(length=128), nullable=True),
        sa.Column("current_version_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_by", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("updated_by", postgresql.UUID(as_uuid=True), nullable=True),
        sa.ForeignKeyConstraint(["category_id"], ["rule_category.id"]),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"]),
        sa.ForeignKeyConstraint(["updated_by"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_unified_rule_kind_enabled", "unified_rule", ["rule_kind", "enabled"])
    op.create_index("ix_unified_rule_category", "unified_rule", ["category_id"])
    op.create_index("ix_unified_rule_code", "unified_rule", ["code"], unique=True)
    op.create_index("ix_unified_rule_status", "unified_rule", ["status"])
    # JSONB GIN 索引（R5 预防：适用范围过滤）
    op.create_index(
        "ix_unified_rule_applicable_fund_types",
        "unified_rule",
        ["applicable_fund_types"],
        postgresql_using="gin",
    )
    op.create_index(
        "ix_unified_rule_applicable_fund_codes",
        "unified_rule",
        ["applicable_fund_codes"],
        postgresql_using="gin",
    )

    # 3. 四类规则子表（1:1 扩展）
    op.create_table(
        "classification_rule",
        sa.Column("rule_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("classify_target", sa.String(length=20), nullable=False),
        sa.Column("keywords", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("output_value", sa.String(length=100), nullable=False),
        sa.Column("priority", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("production_enabled", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.ForeignKeyConstraint(["rule_id"], ["unified_rule.id"]),
        sa.PrimaryKeyConstraint("rule_id"),
    )

    op.create_table(
        "extraction_rule",
        sa.Column("rule_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("report_type", sa.String(length=20), nullable=False),
        sa.Column("table_name", sa.String(length=100), nullable=False),
        sa.Column("total_cols", sa.String(length=10), nullable=False),
        sa.Column("item_col", sa.String(length=5), nullable=True),
        sa.Column("data_start_col", sa.String(length=5), nullable=True),
        sa.Column("item_start_row", sa.Integer(), nullable=True),
        sa.Column("column_names", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("split_col", sa.String(length=5), nullable=True),
        sa.Column("split_keyword", sa.String(length=50), nullable=True),
        sa.Column("share_count", sa.Integer(), nullable=True),
        sa.ForeignKeyConstraint(["rule_id"], ["unified_rule.id"]),
        sa.PrimaryKeyConstraint("rule_id"),
    )

    op.create_table(
        "comparison_rule",
        sa.Column("rule_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("left_ufa", sa.Text(), nullable=False),
        sa.Column("right_ufa", sa.Text(), nullable=False),
        sa.Column("operator", sa.String(length=10), nullable=False),
        sa.Column("tolerance_abs", sa.Numeric(precision=18, scale=4), nullable=True),
        sa.Column("tolerance_pct", sa.Numeric(precision=5, scale=4), nullable=True),
        sa.Column("mapping_direction", sa.String(length=20), nullable=True),
        sa.ForeignKeyConstraint(["rule_id"], ["unified_rule.id"]),
        sa.PrimaryKeyConstraint("rule_id"),
    )

    op.create_table(
        "reconciliation_rule",
        sa.Column("rule_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("recon_scope", sa.String(length=10), nullable=False),
        sa.Column("formula", sa.Text(), nullable=False),
        sa.Column("raw_formula", sa.Text(), nullable=True),
        sa.Column("problem_type", sa.String(length=50), nullable=True),
        sa.Column("rule_sheet", sa.String(length=50), nullable=True),
        sa.Column("rule_no", sa.String(length=20), nullable=True),
        sa.Column("remark", sa.Text(), nullable=True),
        sa.ForeignKeyConstraint(["rule_id"], ["unified_rule.id"]),
        sa.PrimaryKeyConstraint("rule_id"),
    )

    # 4. rule_version —— 版本快照
    op.create_table(
        "rule_version",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("rule_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("version_no", sa.Integer(), nullable=False),
        sa.Column("snapshot", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("change_summary", sa.Text(), nullable=True),
        sa.Column("changed_fields", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("created_by", postgresql.UUID(as_uuid=True), nullable=True),
        sa.ForeignKeyConstraint(["rule_id"], ["unified_rule.id"]),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_rule_version_rule_id", "rule_version", ["rule_id"])
    op.create_index("ix_rule_version_created", "rule_version", ["created_at"])

    # 5. 补建循环外键：unified_rule.current_version_id → rule_version.id
    op.create_foreign_key(
        "fk_unified_rule_current_version",
        "unified_rule",
        "rule_version",
        ["current_version_id"],
        ["id"],
    )

    # 6. rule_execution_log —— 执行日志
    op.create_table(
        "rule_execution_log",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("rule_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("rule_version_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("report_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("task_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("issue_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("request_id", sa.String(length=100), nullable=True),
        sa.Column("execution_mode", sa.String(length=20), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("duration_ms", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("worker_id", sa.String(length=100), nullable=True),
        sa.Column("result_detail", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("executed_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["report_id"], ["report.id"]),
        sa.ForeignKeyConstraint(["task_id"], ["audit_task.id"]),
        sa.ForeignKeyConstraint(["issue_id"], ["audit_issue.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_rule_exec_log_rule_time", "rule_execution_log", ["rule_id", "executed_at"])
    op.create_index("ix_rule_exec_log_report", "rule_execution_log", ["report_id"])
    op.create_index("ix_rule_exec_log_mode_status", "rule_execution_log", ["execution_mode", "status"])

    # 7. rule_test_case —— 测试用例
    op.create_table(
        "rule_test_case",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("rule_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("input_data", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("expected_status", sa.String(length=20), nullable=False),
        sa.Column("expected_detail", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("last_run_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_run_passed", sa.Boolean(), nullable=True),
        sa.ForeignKeyConstraint(["rule_id"], ["unified_rule.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_rule_test_case_rule_id", "rule_test_case", ["rule_id"])

    # 8. rule_approval —— 审批记录
    op.create_table(
        "rule_approval",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("rule_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("target_version_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("action", sa.String(length=20), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False, server_default="pending"),
        sa.Column("requested_by", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("approved_by", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["rule_id"], ["unified_rule.id"]),
        sa.ForeignKeyConstraint(["target_version_id"], ["rule_version.id"]),
        sa.ForeignKeyConstraint(["requested_by"], ["users.id"]),
        sa.ForeignKeyConstraint(["approved_by"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_rule_approval_rule_id", "rule_approval", ["rule_id"])
    op.create_index("ix_rule_approval_status", "rule_approval", ["status"])

    # 9. ruleset_revision —— 全局修订号（单行表）
    op.create_table(
        "ruleset_revision",
        sa.Column("id", sa.Integer(), nullable=False, autoincrement=False),
        sa.Column("revision", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("changed_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("changed_by", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("change_reason", sa.Text(), nullable=True),
        sa.ForeignKeyConstraint(["changed_by"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    # 初始化单行记录
    op.execute("INSERT INTO ruleset_revision (id, revision) VALUES (1, 0)")

    # 10. rule_worker_heartbeat —— worker 心跳
    op.create_table(
        "rule_worker_heartbeat",
        sa.Column("worker_id", sa.String(length=100), nullable=False),
        sa.Column("loaded_revision", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("rules_loaded", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("rules_source", sa.String(length=20), nullable=True),
        sa.Column("parse_error_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("last_reload_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("heartbeat_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("error_summary", sa.Text(), nullable=True),
        sa.PrimaryKeyConstraint("worker_id"),
    )
    op.create_index("ix_rule_worker_heartbeat_at", "rule_worker_heartbeat", ["heartbeat_at"])

    # 11. audit_issue 新增兼容字段（unified_rule_id / rule_version_id nullable FK）
    op.add_column("audit_issue", sa.Column("unified_rule_id", postgresql.UUID(as_uuid=True), nullable=True))
    op.add_column("audit_issue", sa.Column("rule_version_id", postgresql.UUID(as_uuid=True), nullable=True))
    op.create_foreign_key(
        "fk_audit_issue_unified_rule",
        "audit_issue",
        "unified_rule",
        ["unified_rule_id"],
        ["id"],
    )
    op.create_foreign_key(
        "fk_audit_issue_rule_version",
        "audit_issue",
        "rule_version",
        ["rule_version_id"],
        ["id"],
    )


def downgrade() -> None:
    # 撤销 audit_issue 兼容字段
    op.drop_constraint("fk_audit_issue_rule_version", "audit_issue", type_="foreignkey")
    op.drop_constraint("fk_audit_issue_unified_rule", "audit_issue", type_="foreignkey")
    op.drop_column("audit_issue", "rule_version_id")
    op.drop_column("audit_issue", "unified_rule_id")

    # 撤销循环外键
    op.drop_constraint("fk_unified_rule_current_version", "unified_rule", type_="foreignkey")

    # 按 create 的逆序删表
    op.drop_index("ix_rule_worker_heartbeat_at", table_name="rule_worker_heartbeat")
    op.drop_table("rule_worker_heartbeat")

    op.drop_table("ruleset_revision")

    op.drop_index("ix_rule_approval_status", table_name="rule_approval")
    op.drop_index("ix_rule_approval_rule_id", table_name="rule_approval")
    op.drop_table("rule_approval")

    op.drop_index("ix_rule_test_case_rule_id", table_name="rule_test_case")
    op.drop_table("rule_test_case")

    op.drop_index("ix_rule_exec_log_mode_status", table_name="rule_execution_log")
    op.drop_index("ix_rule_exec_log_report", table_name="rule_execution_log")
    op.drop_index("ix_rule_exec_log_rule_time", table_name="rule_execution_log")
    op.drop_table("rule_execution_log")

    op.drop_index("ix_rule_version_created", table_name="rule_version")
    op.drop_index("ix_rule_version_rule_id", table_name="rule_version")
    op.drop_table("rule_version")

    op.drop_table("reconciliation_rule")
    op.drop_table("comparison_rule")
    op.drop_table("extraction_rule")
    op.drop_table("classification_rule")

    op.drop_index("ix_unified_rule_applicable_fund_codes", table_name="unified_rule")
    op.drop_index("ix_unified_rule_applicable_fund_types", table_name="unified_rule")
    op.drop_index("ix_unified_rule_status", table_name="unified_rule")
    op.drop_index("ix_unified_rule_code", table_name="unified_rule")
    op.drop_index("ix_unified_rule_category", table_name="unified_rule")
    op.drop_index("ix_unified_rule_kind_enabled", table_name="unified_rule")
    op.drop_table("unified_rule")

    op.drop_index("ix_rule_category_sort", table_name="rule_category")
    op.drop_index("ix_rule_category_parent", table_name="rule_category")
    op.drop_table("rule_category")
