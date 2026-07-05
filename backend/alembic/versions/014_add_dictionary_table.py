"""add dictionary table

字典维护功能 — 新增 dictionary 表用于管理角色、数据权限范围等下拉选项元数据。

Revision ID: 014_add_dictionary_table
Revises: 013_add_page_config_tables
Create Date: 2026-07-05 19:00:00.000000
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = "014_add_dictionary_table"
down_revision = "013_add_page_config_tables"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "dictionary",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("dict_type", sa.String(32), nullable=False, comment="字典类型：role/data_scope"),
        sa.Column("code", sa.String(64), nullable=False, comment="字典编码（存储值）"),
        sa.Column("label", sa.String(64), nullable=False, comment="字典标签（显示文本）"),
        sa.Column("sort_order", sa.Integer, server_default="0"),
        sa.Column("is_active", sa.Boolean, server_default=sa.text("true")),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("dict_type", "code", name="uq_dictionary_type_code"),
    )
    op.create_index("ix_dictionary_type_sort", "dictionary", ["dict_type", "sort_order"])

    # 种子数据：角色
    op.execute(
        """
        INSERT INTO dictionary (id, dict_type, code, label, sort_order, is_active) VALUES
        (gen_random_uuid(), 'role', 'admin',           '管理员',     1, true),
        (gen_random_uuid(), 'role', 'rule_admin',      '规则管理员', 2, true),
        (gen_random_uuid(), 'role', 'reviewer',        '复核员',     3, true),
        (gen_random_uuid(), 'role', 'auditor',         '审核员',     4, true),
        (gen_random_uuid(), 'role', 'fund_accountant', '基金会计',   5, true)
        """
    )

    # 种子数据：数据权限范围
    op.execute(
        """
        INSERT INTO dictionary (id, dict_type, code, label, sort_order, is_active) VALUES
        (gen_random_uuid(), 'data_scope', 'all',       '全部基金', 1, true),
        (gen_random_uuid(), 'data_scope', 'designated', '指定基金', 2, true),
        (gen_random_uuid(), 'data_scope', 'none',      '无权限',   3, true)
        """
    )


def downgrade() -> None:
    op.drop_index("ix_dictionary_type_sort", table_name="dictionary")
    op.drop_table("dictionary")
