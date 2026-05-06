"""initial tables

Revision ID: 001_initial
Revises: None
Create Date: 2026-05-04

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB, UUID

# revision identifiers, used by Alembic.
revision: str = "001_initial"
down_revision: Union[str, None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "users",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column("username", sa.String(50), unique=True, nullable=False),
        sa.Column("display_name", sa.String(50), nullable=False),
        sa.Column("role", sa.String(20), nullable=False),
        sa.Column("password_hash", sa.String, nullable=False),
        sa.Column("is_active", sa.Boolean, nullable=False, server_default="true"),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
    )

    op.create_table(
        "fund",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column("code", sa.String(10), unique=True, nullable=False),
        sa.Column("name", sa.String(100), nullable=False),
        sa.Column("type", sa.String(20)),
        sa.Column("manager", sa.String(50)),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
    )

    op.create_table(
        "rule",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column("parent_id", UUID(as_uuid=True), sa.ForeignKey("rule.id")),
        sa.Column("category", sa.String(50), nullable=False),
        sa.Column("code", sa.String(20), unique=True, nullable=False),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("description", sa.Text),
        sa.Column("expression", sa.Text),
        sa.Column("enabled", sa.Boolean, nullable=False, server_default="true"),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
    )

    op.create_table(
        "report",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column("fund_id", UUID(as_uuid=True), sa.ForeignKey("fund.id"), nullable=False),
        sa.Column("report_type", sa.String(20), nullable=False),
        sa.Column("period_end", sa.Date, nullable=False),
        sa.Column("version", sa.String(20), server_default="初稿"),
        sa.Column("parent_version_id", UUID(as_uuid=True), sa.ForeignKey("report.id")),
        sa.Column("file_url", sa.Text),
        sa.Column("parsed_structure", JSONB),
        sa.Column("status", sa.String(20), server_default="待审核"),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
    )

    op.create_table(
        "audit_issue",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column("report_id", UUID(as_uuid=True), sa.ForeignKey("report.id"), nullable=False),
        sa.Column("severity", sa.String(10), nullable=False),
        sa.Column("section", sa.String(100)),
        sa.Column("title", sa.String(200), nullable=False),
        sa.Column("description", sa.Text),
        sa.Column("rule_id", UUID(as_uuid=True), sa.ForeignKey("rule.id")),
        sa.Column("highlight_pos", JSONB),
        sa.Column("status", sa.String(20), server_default="待处理"),
        sa.Column("handler", UUID(as_uuid=True), sa.ForeignKey("users.id")),
        sa.Column("handled_at", sa.DateTime(timezone=True)),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
    )

    op.create_table(
        "audit_session",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column("report_id", UUID(as_uuid=True), sa.ForeignKey("report.id"), nullable=False),
        sa.Column("operator", UUID(as_uuid=True), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("robot_verdict", sa.Text),
        sa.Column("confidence", sa.Numeric(5, 2)),
        sa.Column("started_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.Column("completed_at", sa.DateTime(timezone=True)),
    )

    op.create_table(
        "robot_chat_message",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column("session_id", UUID(as_uuid=True), nullable=False),
        sa.Column("role", sa.String(10), nullable=False),
        sa.Column("content", sa.Text, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
    )

    op.create_table(
        "audit_logs",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column("user_id", UUID(as_uuid=True), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("action", sa.String(50), nullable=False),
        sa.Column("target_type", sa.String(20), nullable=False),
        sa.Column("target_id", sa.String, nullable=False),
        sa.Column("old_value", JSONB),
        sa.Column("new_value", JSONB),
        sa.Column("ip_address", sa.String(45)),
        sa.Column("user_agent", sa.Text),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
    )

    # Indexes for common queries
    op.create_index("ix_audit_issue_report_id", "audit_issue", ["report_id"])
    op.create_index("ix_audit_issue_status", "audit_issue", ["status"])
    op.create_index("ix_report_fund_id", "report", ["fund_id"])
    op.create_index("ix_report_status", "report", ["status"])
    op.create_index("ix_robot_chat_session_id", "robot_chat_message", ["session_id"])
    op.create_index("ix_audit_logs_user_id", "audit_logs", ["user_id"])
    op.create_index("ix_audit_session_report_id", "audit_session", ["report_id"])


def downgrade() -> None:
    op.drop_table("audit_logs")
    op.drop_table("robot_chat_message")
    op.drop_table("audit_session")
    op.drop_table("audit_issue")
    op.drop_table("report")
    op.drop_table("rule")
    op.drop_table("fund")
    op.drop_table("users")
