"""user_fund_scope_and_robot_owner

Revision ID: d33e83d0f00e
Revises: 0ebfb4a23b95
Create Date: 2026-07-20 22:12:35.249232

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'd33e83d0f00e'
down_revision: Union[str, None] = '0ebfb4a23b95'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("users", sa.Column("allowed_fund_codes", sa.JSON(), nullable=True))
    op.add_column(
        "robot_chat_message",
        sa.Column("user_id", sa.UUID(), nullable=True),
    )
    op.create_index(
        "ix_robot_chat_message_user_id", "robot_chat_message", ["user_id"]
    )
    op.create_foreign_key(
        "fk_robot_chat_message_user_id",
        "robot_chat_message",
        "users",
        ["user_id"],
        ["id"],
    )
    # 存量 auditor：一次性赋予当前全部基金，避免演示环境立刻 403；之后由管理员收紧
    conn = op.get_bind()
    codes = [r[0] for r in conn.execute(sa.text("SELECT code FROM fund")).fetchall()]
    import json
    payload = json.dumps(codes)
    conn.execute(
        sa.text(
            "UPDATE users SET allowed_fund_codes = CAST(:payload AS json) "
            "WHERE role IN ('auditor', 'fund_accountant') AND allowed_fund_codes IS NULL"
        ),
        {"payload": payload},
    )


def downgrade() -> None:
    op.drop_constraint("fk_robot_chat_message_user_id", "robot_chat_message", type_="foreignkey")
    op.drop_index("ix_robot_chat_message_user_id", table_name="robot_chat_message")
    op.drop_column("robot_chat_message", "user_id")
    op.drop_column("users", "allowed_fund_codes")
