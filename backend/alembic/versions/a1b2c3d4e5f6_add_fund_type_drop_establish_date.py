"""add fund_type, drop establish_date

Revision ID: a1b2c3d4e5f6
Revises: 2e340aac0ff5
Create Date: 2026-07-16 17:00:00

fund_category_info 表字段修正：
- 新增 fund_type 列（来源 Excel "基金类型"列，如混合型/债券型等）
- 删除 establish_date 列（Excel "基金类别信息" sheet 无此列，原 297 条全为 NULL）
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = 'a1b2c3d4e5f6'
down_revision: Union[str, None] = '2e340aac0ff5'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('fund_category_info',
        sa.Column('fund_type', sa.String(length=50), nullable=True, comment='基金类型：混合型/债券型/货币型等')
    )
    op.drop_column('fund_category_info', 'establish_date')


def downgrade() -> None:
    op.add_column('fund_category_info',
        sa.Column('establish_date', sa.String(length=10), nullable=True, comment='YYYY-MM-DD')
    )
    op.drop_column('fund_category_info', 'fund_type')
