"""remove fund.manager and add fund.updated_at

Revision ID: 008_fund_drop_manager_add_updated_at
Revises: 007_extraction_tables
Create Date: 2026-05-23 10:00:00.000000
"""
from alembic import op
import sqlalchemy as sa

revision = "008_fund_upd"
down_revision = "007_extraction_tables"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_column("fund", "manager")
    op.add_column(
        "fund",
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("fund", "updated_at")
    op.add_column(
        "fund",
        sa.Column("manager", sa.String(50), nullable=True),
    )
