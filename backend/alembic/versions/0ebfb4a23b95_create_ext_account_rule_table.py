"""create ext_account_rule table

Revision ID: 0ebfb4a23b95
Revises: d4e5f6a7b8c9
Create Date: 2026-07-18 17:27:34.260381

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


# revision identifiers, used by Alembic.
revision: str = '0ebfb4a23b95'
down_revision: Union[str, None] = 'd4e5f6a7b8c9'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table('ext_account_rule',
        sa.Column('id', postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column('file_keyword', sa.String(length=200), nullable=False),
        sa.Column('sheet_keyword', sa.String(length=200), server_default='', nullable=False),
        sa.Column('table_name', sa.String(length=100), server_default='', nullable=False),
        sa.Column('header_rows', sa.Integer(), server_default='1', nullable=False),
        sa.Column('project_col', sa.String(length=5), server_default='A', nullable=False),
        sa.Column('data_start_col', sa.String(length=5), server_default='B', nullable=False),
        sa.Column('col_count', sa.String(length=10), server_default='X', nullable=False),
        sa.Column('col_names', postgresql.JSONB(), nullable=True),
        sa.Column('share_handling', sa.String(length=20), server_default='无', nullable=False),
        sa.Column('fund_code_source', sa.String(length=20), server_default='文件名', nullable=False),
        sa.Column('fund_code_regex', sa.String(length=100), server_default=r'(\d{6})', nullable=False),
        sa.Column('annual_table', sa.String(length=100), server_default='', nullable=False),
        sa.Column('mid_table', sa.String(length=100), server_default='', nullable=False),
        sa.Column('quarter_table', sa.String(length=100), server_default='', nullable=False),
        sa.Column('extract_mode', sa.String(length=20), server_default='逐行', nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )


def downgrade() -> None:
    op.drop_table('ext_account_rule')
