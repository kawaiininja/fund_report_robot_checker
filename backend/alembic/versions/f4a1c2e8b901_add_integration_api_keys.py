"""add integration api keys

周期性基金报告数字员工 × HuaAnWork 集成（Phase 1a）：外部调用方 API Key 持久化。
仅存 SHA-256 哈希；key_hash 唯一性只放在列上（create_table 的 UniqueConstraint），
user_id / key_prefix 各一个非唯一索引（ORM 上的 index=True 仅作模型元数据，迁移索引只来自下方 create_index）。

Revision ID: f4a1c2e8b901
Revises: 70ee48107e18
Create Date: 2026-12-13 00:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "f4a1c2e8b901"
down_revision: Union[str, None] = "70ee48107e18"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "integration_api_keys",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("user_id", sa.UUID(), nullable=False),
        sa.Column("name", sa.String(length=80), nullable=False),
        sa.Column("key_prefix", sa.String(length=16), nullable=False),
        sa.Column("key_hash", sa.String(length=64), nullable=False),
        sa.Column("scopes", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_used_ip", sa.String(length=64), nullable=True),
        sa.Column("created_by", sa.UUID(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"], ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("key_hash"),
    )
    op.create_index(
        "ix_integration_api_keys_user_id", "integration_api_keys", ["user_id"]
    )
    op.create_index(
        "ix_integration_api_keys_key_prefix", "integration_api_keys", ["key_prefix"]
    )


def downgrade() -> None:
    op.drop_index("ix_integration_api_keys_key_prefix", table_name="integration_api_keys")
    op.drop_index("ix_integration_api_keys_user_id", table_name="integration_api_keys")
    op.drop_table("integration_api_keys")
