"""add audit_session pipeline failure fields

周期性基金报告数字员工 × HuaAnWork 集成（Phase 1b BE-3 / I7）：
为 audit_session 增设可空失败终态列（pipeline_error / pipeline_failed_at），
确保 Redis TTL 过期或 Redis 故障后，失败终态仍保持单调且不倒退为 running/pending。

Revision ID: c7e3b9a1d402
Revises: a5c2d8e4f701
Create Date: 2026-12-15 00:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = "c7e3b9a1d402"
down_revision: Union[str, None] = "a5c2d8e4f701"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("audit_session", sa.Column("pipeline_error", sa.Text(), nullable=True))
    op.add_column(
        "audit_session",
        sa.Column("pipeline_failed_at", sa.DateTime(timezone=True), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("audit_session", "pipeline_failed_at")
    op.drop_column("audit_session", "pipeline_error")
