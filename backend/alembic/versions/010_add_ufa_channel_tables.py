"""add UFA channel tables

Revision ID: 010_add_ufa_channel_tables
Revises: 37e5f3527884
Create Date: 2026-06-28 08:30:00.000000
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = "010_add_ufa_channel_tables"
down_revision = "37e5f3527884"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "ufa_extraction_run",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("report_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("fund_code", sa.String(length=20), nullable=False, server_default=""),
        sa.Column("report_type", sa.String(length=50), nullable=False, server_default=""),
        sa.Column("period", sa.String(length=20), nullable=False, server_default=""),
        sa.Column("source_file", sa.Text(), nullable=False, server_default=""),
        sa.Column("status", sa.String(length=20), nullable=False, server_default="success"),
        sa.Column("summary", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["report_id"], ["report.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_ufa_extract_run_report_id", "ufa_extraction_run", ["report_id"])
    op.create_index("ix_ufa_extract_run_query", "ufa_extraction_run", ["fund_code", "report_type", "period"])

    op.create_table(
        "ufa_field_value",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("run_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("report_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("category", sa.String(length=50), nullable=False, server_default=""),
        sa.Column("ufa_address", sa.String(length=255), nullable=False, server_default=""),
        sa.Column("label", sa.String(length=255), nullable=False, server_default=""),
        sa.Column("raw_value", sa.Text(), nullable=False, server_default=""),
        sa.Column("numeric_value", sa.Numeric(20, 6), nullable=True),
        sa.Column("source_table_index", sa.Integer(), nullable=True),
        sa.Column("source_row", sa.Integer(), nullable=True),
        sa.Column("source_col", sa.Integer(), nullable=True),
        sa.Column("extra", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["report_id"], ["report.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["run_id"], ["ufa_extraction_run.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_ufa_field_val_run_addr", "ufa_field_value", ["run_id", "ufa_address"])
    op.create_index("ix_ufa_field_val_report_id", "ufa_field_value", ["report_id"])

    op.create_table(
        "ufa_reconciliation_run",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("extract_run_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("report_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("scope", sa.String(length=20), nullable=False, server_default="current"),
        sa.Column("status", sa.String(length=20), nullable=False, server_default="success"),
        sa.Column("rules_total", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("rules_passed", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("rules_failed", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("rules_skipped", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["extract_run_id"], ["ufa_extraction_run.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["report_id"], ["report.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_ufa_recon_run_extract_run_id", "ufa_reconciliation_run", ["extract_run_id"])
    op.create_index("ix_ufa_recon_run_report_id", "ufa_reconciliation_run", ["report_id"])

    op.create_table(
        "ufa_reconciliation_result",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("run_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("rule_code", sa.String(length=50), nullable=False, server_default=""),
        sa.Column("rule_name", sa.String(length=255), nullable=False, server_default=""),
        sa.Column("formula", sa.Text(), nullable=False, server_default=""),
        sa.Column("status", sa.String(length=30), nullable=False, server_default="pass"),
        sa.Column("severity", sa.String(length=20), nullable=False, server_default="warning"),
        sa.Column("left_value", sa.Text(), nullable=True),
        sa.Column("right_value", sa.Text(), nullable=True),
        sa.Column("diff_value", sa.Text(), nullable=True),
        sa.Column("message", sa.Text(), nullable=True),
        sa.Column("source_table_index", sa.Integer(), nullable=True),
        sa.Column("extra", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["run_id"], ["ufa_reconciliation_run.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_ufa_recon_result_run_id", "ufa_reconciliation_result", ["run_id"])
    op.create_index("ix_ufa_recon_result_status", "ufa_reconciliation_result", ["status"])


def downgrade() -> None:
    op.drop_index("ix_ufa_recon_result_status", table_name="ufa_reconciliation_result")
    op.drop_index("ix_ufa_recon_result_run_id", table_name="ufa_reconciliation_result")
    op.drop_table("ufa_reconciliation_result")
    op.drop_index("ix_ufa_recon_run_report_id", table_name="ufa_reconciliation_run")
    op.drop_index("ix_ufa_recon_run_extract_run_id", table_name="ufa_reconciliation_run")
    op.drop_table("ufa_reconciliation_run")
    op.drop_index("ix_ufa_field_val_report_id", table_name="ufa_field_value")
    op.drop_index("ix_ufa_field_val_run_addr", table_name="ufa_field_value")
    op.drop_table("ufa_field_value")
    op.drop_index("ix_ufa_extract_run_query", table_name="ufa_extraction_run")
    op.drop_index("ix_ufa_extract_run_report_id", table_name="ufa_extraction_run")
    op.drop_table("ufa_extraction_run")
