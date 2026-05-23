"""add extracted data tables

Revision ID: 007_extraction_tables
Revises: 006_add_rule_config
Create Date: 2026-05-20 10:00:00.000000
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "007_extraction_tables"
down_revision = "006_add_rule_config"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "extracted_basic_info",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("report_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("file_path", sa.Text(), nullable=False, server_default=""),
        sa.Column("file_name", sa.String(length=255), nullable=False, server_default=""),
        sa.Column("fund_code", sa.String(length=20), nullable=False, server_default=""),
        sa.Column("fund_name", sa.String(length=200), nullable=False, server_default=""),
        sa.Column("report_date", sa.String(length=20), nullable=False, server_default=""),
        sa.Column("fund_type", sa.String(length=50), nullable=False, server_default=""),
        sa.Column("share_class", sa.String(length=50), nullable=False, server_default=""),
        sa.Column("report_type", sa.String(length=50), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["report_id"], ["report.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_extracted_basic_info_report_id", "extracted_basic_info", ["report_id"])

    op.create_table(
        "extracted_financial_indicators",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("report_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("fund_code", sa.String(length=20), nullable=False, server_default=""),
        sa.Column("fund_name", sa.String(length=200), nullable=False, server_default=""),
        sa.Column("report_date", sa.String(length=20), nullable=False, server_default=""),
        sa.Column("share_class", sa.String(length=50), nullable=False, server_default=""),
        sa.Column("indicator_name", sa.String(length=200), nullable=False, server_default=""),
        sa.Column("amounts", sa.Text(), nullable=False, server_default=""),
        sa.Column("percentages", sa.Text(), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["report_id"], ["report.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_extracted_financial_report_id", "extracted_financial_indicators", ["report_id"])

    op.create_table(
        "extracted_nav_performance",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("report_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("fund_code", sa.String(length=20), nullable=False, server_default=""),
        sa.Column("fund_name", sa.String(length=200), nullable=False, server_default=""),
        sa.Column("report_date", sa.String(length=20), nullable=False, server_default=""),
        sa.Column("share_class", sa.String(length=50), nullable=False, server_default=""),
        sa.Column("period", sa.String(length=50), nullable=False, server_default=""),
        sa.Column("nav_growth_rate", sa.String(length=50), nullable=False, server_default=""),
        sa.Column("nav_growth_rate_std", sa.String(length=50), nullable=False, server_default=""),
        sa.Column("benchmark_return", sa.String(length=50), nullable=False, server_default=""),
        sa.Column("benchmark_return_std", sa.String(length=50), nullable=False, server_default=""),
        sa.Column("difference_1", sa.String(length=50), nullable=False, server_default=""),
        sa.Column("difference_2", sa.String(length=50), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["report_id"], ["report.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_extracted_nav_report_id", "extracted_nav_performance", ["report_id"])

    op.create_table(
        "extracted_portfolio",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("report_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("fund_code", sa.String(length=20), nullable=False, server_default=""),
        sa.Column("fund_name", sa.String(length=200), nullable=False, server_default=""),
        sa.Column("report_date", sa.String(length=20), nullable=False, server_default=""),
        sa.Column("share_class", sa.String(length=50), nullable=False, server_default=""),
        sa.Column("item", sa.String(length=200), nullable=False, server_default=""),
        sa.Column("amount", sa.String(length=100), nullable=False, server_default=""),
        sa.Column("percentage", sa.String(length=50), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["report_id"], ["report.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_extracted_portfolio_report_id", "extracted_portfolio", ["report_id"])

    op.create_table(
        "extracted_share_changes",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("report_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("fund_code", sa.String(length=20), nullable=False, server_default=""),
        sa.Column("fund_name", sa.String(length=200), nullable=False, server_default=""),
        sa.Column("report_date", sa.String(length=20), nullable=False, server_default=""),
        sa.Column("share_class", sa.String(length=50), nullable=False, server_default=""),
        sa.Column("begin_share", sa.String(length=100), nullable=False, server_default=""),
        sa.Column("end_share", sa.String(length=100), nullable=False, server_default=""),
        sa.Column("subscription_share", sa.String(length=100), nullable=False, server_default=""),
        sa.Column("redemption_share", sa.String(length=100), nullable=False, server_default=""),
        sa.Column("change_amount", sa.String(length=100), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["report_id"], ["report.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_extracted_share_report_id", "extracted_share_changes", ["report_id"])


def downgrade() -> None:
    op.drop_index("ix_extracted_share_report_id", table_name="extracted_share_changes")
    op.drop_table("extracted_share_changes")
    op.drop_index("ix_extracted_portfolio_report_id", table_name="extracted_portfolio")
    op.drop_table("extracted_portfolio")
    op.drop_index("ix_extracted_nav_report_id", table_name="extracted_nav_performance")
    op.drop_table("extracted_nav_performance")
    op.drop_index("ix_extracted_financial_report_id", table_name="extracted_financial_indicators")
    op.drop_table("extracted_financial_indicators")
    op.drop_index("ix_extracted_basic_info_report_id", table_name="extracted_basic_info")
    op.drop_table("extracted_basic_info")
