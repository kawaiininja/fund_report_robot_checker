"""add new tables from kimi fusion

Revision ID: 004_kimi_fusion
Revises: 667ff6746e6d
Create Date: 2026-05-11

新增表:
  - audit_task (统一审核任务)
  - extraction_profile (提取规则配置)
  - scan_log (扫描日志)
  - document (文档管理)
  - system_config (系统配置)
  - template (模板)

修改表:
  - audit_issue 新增 issue_source, element_type, task_id 字段
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB, UUID

# revision identifiers, used by Alembic.
revision: str = "004_kimi_fusion"
down_revision: Union[str, None] = "667ff6746e6d"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # ---- audit_task (必须先建表，因为 audit_issue.task_id 引用它) ----
    op.create_table(
        "audit_task",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column("task_type", sa.String(20), nullable=False, server_default="report"),
        sa.Column("source_id", UUID(as_uuid=True), nullable=False),
        sa.Column("doc_type", sa.String(50), nullable=False, server_default=""),
        sa.Column("doc_type_confidence", sa.String(10), nullable=True),
        sa.Column("classified_by", sa.String(20), server_default="system"),
        sa.Column("title", sa.String(200), nullable=False, server_default=""),
        sa.Column("status", sa.String(20), nullable=False, server_default="待审核"),
        sa.Column("file_url", sa.Text, nullable=True),
        sa.Column("parsed_structure", JSONB, nullable=True),
        sa.Column("audit_summary", JSONB, nullable=True),
        sa.Column("handler_id", UUID(as_uuid=True), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
    )
    op.create_index("ix_audit_task_status", "audit_task", ["status"])
    op.create_index("ix_audit_task_source", "audit_task", ["source_id"])

    # ---- audit_issue 新增字段 ----
    op.add_column("audit_issue", sa.Column("issue_source", sa.String(20), nullable=True))
    op.add_column("audit_issue", sa.Column("element_type", sa.String(20), nullable=True))
    op.add_column("audit_issue", sa.Column("task_id", UUID(as_uuid=True), sa.ForeignKey("audit_task.id"), nullable=True))

    # ---- extraction_profile ----
    op.create_table(
        "extraction_profile",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column("doc_type", sa.String(50), nullable=False, unique=True),
        sa.Column("version", sa.String(20), server_default="v1"),
        sa.Column("description", sa.String(500), server_default=""),
        sa.Column("data_rules", JSONB, nullable=True),
        sa.Column("text_sections", JSONB, nullable=True),
        sa.Column("classify_patterns", JSONB, nullable=True),
        sa.Column("enabled", sa.Boolean, server_default=sa.text("true")),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
    )

    # ---- scan_log ----
    op.create_table(
        "scan_log",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column("file_path", sa.Text, nullable=False),
        sa.Column("file_name", sa.String(255), nullable=False),
        sa.Column("file_size", sa.Integer, server_default="0"),
        sa.Column("file_hash", sa.String(64), server_default=""),
        sa.Column("status", sa.String(20), nullable=False, server_default="pending"),
        sa.Column("doc_type", sa.String(50), server_default=""),
        sa.Column("confidence", sa.String(10), nullable=True),
        sa.Column("error_message", sa.Text, nullable=True),
        sa.Column("task_id", sa.String(36), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
    )
    op.create_index("ix_scan_log_status", "scan_log", ["status"])

    # ---- document ----
    op.create_table(
        "document",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column("fund_id", UUID(as_uuid=True), sa.ForeignKey("fund.id"), nullable=True),
        sa.Column("doc_type", sa.String(30), nullable=False),
        sa.Column("title", sa.String(200), nullable=False),
        sa.Column("file_url", sa.Text, nullable=True),
        sa.Column("file_size", sa.Integer, server_default="0"),
        sa.Column("version", sa.String(20), server_default=""),
        sa.Column("period", sa.String(20), server_default=""),
        sa.Column("status", sa.String(20), server_default="待归档"),
        sa.Column("doc_type_confidence", sa.String(10), nullable=True),
        sa.Column("classified_by", sa.String(20), server_default="manual"),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
    )
    op.create_index("ix_document_doc_type", "document", ["doc_type"])
    op.create_index("ix_document_status", "document", ["status"])
    op.create_index("ix_document_fund_id", "document", ["fund_id"])

    # ---- system_config ----
    op.create_table(
        "system_config",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column("key", sa.String(100), nullable=False, unique=True),
        sa.Column("value", sa.Text, server_default=""),
        sa.Column("description", sa.String(255), server_default=""),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
    )

    # ---- template ----
    op.create_table(
        "template",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("doc_type", sa.String(50), nullable=False),
        sa.Column("scope", sa.String(100), server_default="全部基金"),
        sa.Column("file_url", sa.Text, nullable=True),
        sa.Column("status", sa.String(20), server_default="启用"),
        sa.Column("description", sa.Text, nullable=True),
        sa.Column("version", sa.String(20), server_default="1.0"),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
    )


def downgrade() -> None:
    # 删除新增字段
    op.drop_column("audit_issue", "task_id")
    op.drop_column("audit_issue", "element_type")
    op.drop_column("audit_issue", "issue_source")

    # 删除新增表（反序）
    op.drop_table("template")
    op.drop_table("system_config")
    op.drop_table("document")
    op.drop_table("scan_log")
    op.drop_table("extraction_profile")
    op.drop_table("audit_task")
