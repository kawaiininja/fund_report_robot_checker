"""add page config tables

规则引擎页面配置持久化方案 — 4 张表：
- page_module_registry: 页面模块注册表（动态 Tab）
- module_view_state: 模块视图状态（按用户+模块维度）
- module_form_draft: 表单草稿（跨会话恢复）
- config_change_log: 变更审计日志

依据 docs/规则引擎页面配置持久化方案.md

Revision ID: 013_add_page_config_tables
Revises: 012_alter_engine_ref
Create Date: 2026-07-04 14:00:00.000000
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql
import uuid


revision = "013_add_page_config_tables"
down_revision = "012_alter_engine_ref"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # 1. page_module_registry —— 页面模块注册表
    op.create_table(
        "page_module_registry",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("page_key", sa.String(length=64), nullable=False),
        sa.Column("module_key", sa.String(length=64), nullable=False),
        sa.Column("parent_key", sa.String(length=64), nullable=True),
        sa.Column("display_name", sa.String(length=128), nullable=False),
        sa.Column("icon", sa.String(length=32), nullable=True),
        sa.Column("rule_kind", sa.String(length=32), nullable=True),
        sa.Column("sort_order", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("config_schema", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("schema_version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("meta", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("page_key", "module_key", name="uq_page_module_registry_key"),
    )
    op.create_index("ix_pmr_page_key", "page_module_registry", ["page_key"])
    op.create_index("ix_pmr_parent_key", "page_module_registry", ["parent_key"])
    op.create_index("ix_pmr_sort", "page_module_registry", ["sort_order"])

    # 2. module_view_state —— 模块视图状态表
    op.create_table(
        "module_view_state",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("page_key", sa.String(length=64), nullable=False),
        sa.Column("module_key", sa.String(length=64), nullable=False),
        sa.Column("state_data", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("user_id", "page_key", "module_key", name="uq_mvs_user_page_module"),
    )
    op.create_index("ix_mvs_user_page", "module_view_state", ["user_id", "page_key"])

    # 3. module_form_draft —— 表单草稿表
    op.create_table(
        "module_form_draft",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("page_key", sa.String(length=64), nullable=False),
        sa.Column("module_key", sa.String(length=64), nullable=False),
        sa.Column("draft_type", sa.String(length=32), nullable=False),
        sa.Column("target_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("draft_data", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_mfd_user_page_module", "module_form_draft", ["user_id", "page_key", "module_key"])

    # [修订1] 部分唯一索引：NULL target_id 与非 NULL target_id 各自独立约束
    op.create_index(
        "uq_draft_new",
        "module_form_draft",
        ["user_id", "page_key", "module_key", "draft_type"],
        unique=True,
        postgresql_where=sa.text("target_id IS NULL"),
    )
    op.create_index(
        "uq_draft_edit",
        "module_form_draft",
        ["user_id", "page_key", "module_key", "draft_type", "target_id"],
        unique=True,
        postgresql_where=sa.text("target_id IS NOT NULL"),
    )

    # 4. config_change_log —— 变更审计日志
    op.create_table(
        "config_change_log",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("table_name", sa.String(length=64), nullable=False),
        sa.Column("record_id", sa.String(length=36), nullable=False),
        sa.Column("action", sa.String(length=16), nullable=False),
        sa.Column("change_type", sa.String(length=16), nullable=False, server_default="explicit"),
        sa.Column("changed_fields", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("old_value", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("new_value", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("operator_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("reason", sa.String(length=256), nullable=True),
        sa.Column("version_before", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["operator_id"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_ccl_table_record", "config_change_log", ["table_name", "record_id"])
    op.create_index("ix_ccl_created_at", "config_change_log", ["created_at"])

    # 5. 种子数据：规则引擎页面 4 个默认模块
    page_module_registry = sa.table(
        "page_module_registry",
        sa.column("id", postgresql.UUID(as_uuid=True)),
        sa.column("page_key", sa.String(length=64)),
        sa.column("module_key", sa.String(length=64)),
        sa.column("display_name", sa.String(length=128)),
        sa.column("icon", sa.String(length=32)),
        sa.column("rule_kind", sa.String(length=32)),
        sa.column("sort_order", sa.Integer()),
        sa.column("config_schema", postgresql.JSONB(astext_type=sa.Text())),
        sa.column("meta", postgresql.JSONB(astext_type=sa.Text())),
    )
    op.bulk_insert(
        page_module_registry,
        [
            {
                "id": uuid.uuid4(),
                "page_key": "rules_engine",
                "module_key": "classification",
                "display_name": "报告分类",
                "icon": "🏷️",
                "rule_kind": "classification",
                "sort_order": 1,
                "config_schema": {
                    "type": "object",
                    "properties": {
                        "activeSubCategory": {"type": "string"},
                        "filters": {"type": "object"},
                        "page": {"type": "integer", "minimum": 1},
                        "pageSize": {"type": "integer", "minimum": 1, "maximum": 200},
                        "selectAll": {"type": "boolean"},
                    },
                },
                "meta": {"defaultPageSize": 50},
            },
            {
                "id": uuid.uuid4(),
                "page_key": "rules_engine",
                "module_key": "fundInfo",
                "display_name": "基金信息",
                "icon": "📊",
                "rule_kind": None,
                "sort_order": 2,
                "config_schema": {
                    "type": "object",
                    "properties": {
                        "activeSheet": {"type": "string"},
                        "page": {"type": "integer", "minimum": 1},
                        "pageSize": {"type": "integer", "minimum": 1, "maximum": 200},
                        "search": {"type": "string"},
                    },
                },
                "meta": {"defaultPageSize": 20},
            },
            {
                "id": uuid.uuid4(),
                "page_key": "rules_engine",
                "module_key": "extraction",
                "display_name": "数据提取",
                "icon": "📝",
                "rule_kind": "extraction",
                "sort_order": 3,
                "config_schema": {
                    "type": "object",
                    "properties": {
                        "activeSheet": {"type": "string"},
                        "page": {"type": "integer", "minimum": 1},
                        "pageSize": {"type": "integer", "minimum": 1, "maximum": 200},
                        "search": {"type": "string"},
                    },
                },
                "meta": {"defaultPageSize": 50},
            },
            {
                "id": uuid.uuid4(),
                "page_key": "rules_engine",
                "module_key": "reconciliation",
                "display_name": "钩稽公式",
                "icon": "🔗",
                "rule_kind": "reconciliation",
                "sort_order": 4,
                "config_schema": {
                    "type": "object",
                    "properties": {
                        "activeSheet": {"type": "string"},
                        "page": {"type": "integer", "minimum": 1},
                        "pageSize": {"type": "integer", "minimum": 1, "maximum": 200},
                        "search": {"type": "string"},
                    },
                },
                "meta": {"defaultPageSize": 50},
            },
        ],
    )


def downgrade() -> None:
    op.drop_index("ix_ccl_created_at", table_name="config_change_log")
    op.drop_index("ix_ccl_table_record", table_name="config_change_log")
    op.drop_table("config_change_log")

    op.drop_index("uq_draft_edit", table_name="module_form_draft")
    op.drop_index("uq_draft_new", table_name="module_form_draft")
    op.drop_index("ix_mfd_user_page_module", table_name="module_form_draft")
    op.drop_table("module_form_draft")

    op.drop_index("ix_mvs_user_page", table_name="module_view_state")
    op.drop_table("module_view_state")

    op.drop_index("ix_pmr_sort", table_name="page_module_registry")
    op.drop_index("ix_pmr_parent_key", table_name="page_module_registry")
    op.drop_index("ix_pmr_page_key", table_name="page_module_registry")
    op.drop_table("page_module_registry")
