"""create recon_audit_report_rule / recon_accounting_data_rule tables

Revision ID: c3d4e5f6a7b8
Revises: b2c3d4e5f6a7
Create Date: 2026-07-16 19:00:00

新建两张勾稽规则表，对应 Excel "勾稽规则表.xlsx" 的 "审计报告勾稽" / "账务数据勾稽" sheet：
- 表结构与 recon_current_rule 一致（Excel 列结构相同：勾稽公式/排除新基金/适用基金类型/排除基金类型/适用基金代码/排除基金代码/适用报告类型）
- 修复前这两个 sheet 无对应 DB 表，子标签页无法展示
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = 'c3d4e5f6a7b8'
down_revision: Union[str, None] = 'b2c3d4e5f6a7'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table('recon_audit_report_rule',
        sa.Column('id', postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column('rule_no', sa.String(length=20), nullable=False),
        sa.Column('formula', sa.Text(), nullable=False),
        sa.Column('skip_new_fund', sa.Boolean(), server_default=sa.text('false'), nullable=False),
        sa.Column('skip_cross', sa.Boolean(), server_default=sa.text('false'), nullable=False),
        sa.Column('applicable_fund_types', postgresql.JSONB(), nullable=True),
        sa.Column('excluded_fund_types', postgresql.JSONB(), nullable=True),
        sa.Column('applicable_fund_codes', postgresql.JSONB(), nullable=True),
        sa.Column('excluded_fund_codes', postgresql.JSONB(), nullable=True),
        sa.Column('applicable_report_types', postgresql.JSONB(), nullable=True),
        sa.Column('remark', sa.Text(), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_table('recon_accounting_data_rule',
        sa.Column('id', postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column('rule_no', sa.String(length=20), nullable=False),
        sa.Column('formula', sa.Text(), nullable=False),
        sa.Column('skip_new_fund', sa.Boolean(), server_default=sa.text('false'), nullable=False),
        sa.Column('skip_cross', sa.Boolean(), server_default=sa.text('false'), nullable=False),
        sa.Column('applicable_fund_types', postgresql.JSONB(), nullable=True),
        sa.Column('excluded_fund_types', postgresql.JSONB(), nullable=True),
        sa.Column('applicable_fund_codes', postgresql.JSONB(), nullable=True),
        sa.Column('excluded_fund_codes', postgresql.JSONB(), nullable=True),
        sa.Column('applicable_report_types', postgresql.JSONB(), nullable=True),
        sa.Column('remark', sa.Text(), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )


def downgrade() -> None:
    op.drop_table('recon_accounting_data_rule')
    op.drop_table('recon_audit_report_rule')
