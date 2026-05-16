"""add rule config

Revision ID: 006_add_rule_config
Revises: 005_split_raw_text_content_html
Create Date: 2026-05-16 10:00:00.000000

"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision = '006_add_rule_config'
down_revision = '005_split_raw_text_content_html'
branch_labels = None
depends_on = None

def upgrade() -> None:
    op.create_table('rule_config',
    sa.Column('id', postgresql.UUID(as_uuid=True), nullable=False),
    sa.Column('rule_code', sa.String(length=50), nullable=False),
    sa.Column('name', sa.String(length=200), nullable=False),
    sa.Column('description', sa.Text(), nullable=True),
    sa.Column('rule_type', sa.String(length=20), nullable=False),
    sa.Column('dsl_expression', sa.Text(), nullable=True),
    sa.Column('thresholds', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    sa.Column('enabled', sa.Boolean(), nullable=False),
    sa.Column('severity', sa.String(length=20), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index('ix_rule_config_rule_code', 'rule_config', ['rule_code'], unique=True)

def downgrade() -> None:
    op.drop_index('ix_rule_config_rule_code', table_name='rule_config')
    op.drop_table('rule_config')
