"""alter unified_rule engine_ref to Text

Revision ID: 012_alter_engine_ref
Revises: 011_create_unified_rule_tables
Create Date: 2026-06-29 11:00:00.000000

UFA 勾稽公式可超过 200 字符，engine_ref 从 varchar(200) 改为 Text。
"""
from alembic import op
import sqlalchemy as sa


revision = "012_alter_engine_ref"
down_revision = "011_create_unified_rule_tables"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.alter_column(
        "unified_rule", "engine_ref",
        existing_type=sa.String(length=200),
        type_=sa.Text(),
        existing_nullable=True,
    )


def downgrade() -> None:
    op.alter_column(
        "unified_rule", "engine_ref",
        existing_type=sa.Text(),
        type_=sa.String(length=200),
        existing_nullable=True,
    )
