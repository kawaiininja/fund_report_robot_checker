"""create standalone rule tables

Revision ID: 2e340aac0ff5
Revises: 014_add_dictionary_table
Create Date: 2026-07-16 16:29:23.620464

创建 8 张独立规则业务表，将基金信息/数据提取/钩稽公式模块的 Excel 数据迁移至 DB。
对应设计文档：docs/superpowers/specs/2026-07-16-excel-to-db-migration-design.md
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = '2e340aac0ff5'
down_revision: Union[str, None] = '014_add_dictionary_table'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # --- 基金信息模块（2 张表）---

    op.create_table('fund_category_info',
        sa.Column('id', sa.UUID(), nullable=False),
        sa.Column('fund_code', sa.String(length=10), nullable=False),
        sa.Column('fund_name', sa.String(length=100), nullable=False),
        sa.Column('establish_date', sa.String(length=10), nullable=True, comment='YYYY-MM-DD'),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.PrimaryKeyConstraint('id')
    )
    op.create_index('ix_fund_cat_info_code', 'fund_category_info', ['fund_code'], unique=False)

    op.create_table('fund_table_info',
        sa.Column('id', sa.UUID(), nullable=False),
        sa.Column('fund_code', sa.String(length=10), nullable=False),
        sa.Column('report_type', sa.String(length=10), nullable=False, comment='年报/中报/季报'),
        sa.Column('collected_sheet_names', sa.Text(), nullable=True, comment='采集到的sheet名称，逗号分隔'),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.PrimaryKeyConstraint('id')
    )
    op.create_index('ix_fund_tbl_info_code', 'fund_table_info', ['fund_code'], unique=False)

    # --- 数据提取模块（3 张表）---

    op.create_table('ext_element_rule',
        sa.Column('id', sa.UUID(), nullable=False),
        sa.Column('report_type', sa.String(length=10), nullable=False, comment='年报/中报/季报/审计报告'),
        sa.Column('table_name', sa.String(length=100), nullable=False),
        sa.Column('total_cols', sa.String(length=10), nullable=True, comment='总列数，X=动态'),
        sa.Column('item_col', sa.String(length=5), nullable=True, comment='项目所在列 A/B/C'),
        sa.Column('data_start_col', sa.String(length=5), nullable=True),
        sa.Column('item_start_row', sa.Integer(), nullable=True),
        sa.Column('column_names', postgresql.JSONB(astext_type=sa.Text()), nullable=True, comment='列名数组'),
        sa.Column('split_col', sa.String(length=5), nullable=True),
        sa.Column('split_keyword', sa.String(length=50), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.PrimaryKeyConstraint('id')
    )
    op.create_index('ix_ext_elem_rule_type', 'ext_element_rule', ['report_type'], unique=False)

    op.create_table('ext_naming_rule',
        sa.Column('id', sa.UUID(), nullable=False),
        sa.Column('report_type', sa.String(length=10), nullable=False),
        sa.Column('keywords', postgresql.JSONB(astext_type=sa.Text()), nullable=True, comment='关键词数组，原 & 分隔'),
        sa.Column('table_names', postgresql.JSONB(astext_type=sa.Text()), nullable=True, comment='匹配表名数组 1~6'),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.PrimaryKeyConstraint('id')
    )
    op.create_index('ix_ext_naming_rule_type', 'ext_naming_rule', ['report_type'], unique=False)

    op.create_table('ext_rule_31',
        sa.Column('id', sa.UUID(), nullable=False),
        sa.Column('share_count', sa.Integer(), nullable=False, comment='2.1 基金基本情况列数'),
        sa.Column('column_names', postgresql.JSONB(astext_type=sa.Text()), nullable=True, comment='列名数组 1~21'),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.PrimaryKeyConstraint('id')
    )

    # --- 钩稽公式模块（3 张表）---

    op.create_table('recon_audit_detail',
        sa.Column('id', sa.UUID(), nullable=False),
        sa.Column('rule_sheet', sa.String(length=20), nullable=False, comment='当期勾稽/跨期勾稽'),
        sa.Column('rule_no', sa.String(length=20), nullable=False),
        sa.Column('standardized_formula', sa.Text(), nullable=False),
        sa.Column('raw_formula', sa.Text(), nullable=True),
        sa.Column('problem_type', sa.String(length=50), nullable=True),
        sa.Column('severity', sa.String(length=20), nullable=True),
        sa.Column('applicable_fund_types', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column('excluded_fund_types', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column('applicable_report_types', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.PrimaryKeyConstraint('id')
    )
    op.create_index('ix_recon_audit_sheet', 'recon_audit_detail', ['rule_sheet'], unique=False)

    op.create_table('recon_current_rule',
        sa.Column('id', sa.UUID(), nullable=False),
        sa.Column('rule_no', sa.String(length=20), nullable=False),
        sa.Column('formula', sa.Text(), nullable=False),
        sa.Column('skip_new_fund', sa.Boolean(), nullable=False, server_default=sa.text('false')),
        sa.Column('skip_cross', sa.Boolean(), nullable=False, server_default=sa.text('false')),
        sa.Column('applicable_fund_types', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column('excluded_fund_types', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column('applicable_fund_codes', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column('excluded_fund_codes', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column('remark', sa.Text(), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.PrimaryKeyConstraint('id')
    )

    op.create_table('recon_cross_rule',
        sa.Column('id', sa.UUID(), nullable=False),
        sa.Column('rule_no', sa.String(length=20), nullable=False),
        sa.Column('formula', sa.Text(), nullable=False),
        sa.Column('skip_new_fund', sa.Boolean(), nullable=False, server_default=sa.text('false')),
        sa.Column('skip_cross', sa.Boolean(), nullable=False, server_default=sa.text('false')),
        sa.Column('applicable_fund_types', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column('excluded_fund_types', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column('applicable_fund_codes', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column('excluded_fund_codes', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column('remark', sa.Text(), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.PrimaryKeyConstraint('id')
    )


def downgrade() -> None:
    op.drop_table('recon_cross_rule')
    op.drop_table('recon_current_rule')
    op.drop_index('ix_recon_audit_sheet', table_name='recon_audit_detail')
    op.drop_table('recon_audit_detail')
    op.drop_table('ext_rule_31')
    op.drop_index('ix_ext_naming_rule_type', table_name='ext_naming_rule')
    op.drop_table('ext_naming_rule')
    op.drop_index('ix_ext_elem_rule_type', table_name='ext_element_rule')
    op.drop_table('ext_element_rule')
    op.drop_index('ix_fund_tbl_info_code', table_name='fund_table_info')
    op.drop_table('fund_table_info')
    op.drop_index('ix_fund_cat_info_code', table_name='fund_category_info')
    op.drop_table('fund_category_info')
