"""add scan_log file_info_json and sub_stage columns

Revision ID: 009
Revises: 667ff6746e6d
Create Date: 2026-05-23
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

revision = "009"
down_revision = "008_fund_upd"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("scan_log", sa.Column("file_info_json", JSONB, nullable=True))
    op.add_column("scan_log", sa.Column("sub_stage", sa.String(30), nullable=True))


def downgrade() -> None:
    op.drop_column("scan_log", "sub_stage")
    op.drop_column("scan_log", "file_info_json")
