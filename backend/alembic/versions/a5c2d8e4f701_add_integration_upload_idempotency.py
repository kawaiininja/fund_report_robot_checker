"""add integration upload idempotency

周期性基金报告数字员工 × HuaAnWork 集成（Phase 1b）：数据库幂等上传身份。
表只存身份与哈希，不存文件内容或 API Key：
- (user_id, idempotency_key) 唯一：同 key 同 hash 重放已提交身份，
  同 key 异 hash 由应用层返回 409 IDEMPOTENCY_CONFLICT；
- report_id / task_id 各带唯一约束 + 指向 report / audit_session 的身份 FK；
- user_id 普通索引（唯一约束已覆盖查询前缀，索引用于按用户清理/审计）。

Revision ID: a5c2d8e4f701
Revises: f4a1c2e8b901
Create Date: 2026-12-14 00:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = "a5c2d8e4f701"
down_revision: Union[str, None] = "f4a1c2e8b901"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "integration_upload_idempotency",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("user_id", sa.UUID(), nullable=False),
        sa.Column("idempotency_key", sa.String(length=128), nullable=False),
        sa.Column("file_sha256", sa.String(length=64), nullable=False),
        sa.Column("report_id", sa.UUID(), nullable=False),
        sa.Column("task_id", sa.UUID(), nullable=False),
        sa.Column("dispatch_state", sa.String(length=16), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ),
        sa.ForeignKeyConstraint(["report_id"], ["report.id"], ),
        sa.ForeignKeyConstraint(["task_id"], ["audit_session.id"], ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "user_id", "idempotency_key", name="uq_integration_upload_user_key"
        ),
        sa.UniqueConstraint("report_id"),
        sa.UniqueConstraint("task_id"),
    )
    op.create_index(
        "ix_integration_upload_idempotency_user_id",
        "integration_upload_idempotency",
        ["user_id"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_integration_upload_idempotency_user_id",
        table_name="integration_upload_idempotency",
    )
    op.drop_table("integration_upload_idempotency")
