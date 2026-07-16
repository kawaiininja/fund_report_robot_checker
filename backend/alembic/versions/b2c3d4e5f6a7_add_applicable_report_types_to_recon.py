"""add applicable_report_types to recon_current_rule / recon_cross_rule

Revision ID: b2c3d4e5f6a7
Revises: a1b2c3d4e5f6
Create Date: 2026-07-16 18:00:00

recon_current_rule / recon_cross_rule 表新增 applicable_report_types 列：
- 来源 Excel "勾稽规则表.xlsx" 的 "适用报告类型" 列（如 年报/中报/季报）
- ReconAuditDetail 已有此字段，本次补齐 ReconCurrentRule / ReconCrossRule
- 修正前该列数据在导入时被完全丢弃（280 行当期勾稽 + 922 行跨期勾稽）
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = 'b2c3d4e5f6a7'
down_revision: Union[str, None] = 'a1b2c3d4e5f6'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('recon_current_rule',
        sa.Column('applicable_report_types', postgresql.JSONB(), nullable=True)
    )
    op.add_column('recon_cross_rule',
        sa.Column('applicable_report_types', postgresql.JSONB(), nullable=True)
    )


def downgrade() -> None:
    op.drop_column('recon_cross_rule', 'applicable_report_types')
    op.drop_column('recon_current_rule', 'applicable_report_types')
