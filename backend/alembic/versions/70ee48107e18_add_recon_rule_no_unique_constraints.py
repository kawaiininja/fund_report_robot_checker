"""add recon rule_no unique constraints

Revision ID: 70ee48107e18
Revises: 50af2d57a908
Create Date: 2026-08-06 22:28:37.943774

当期/跨期独立表 rule_no 唯一、audit_detail (rule_sheet, rule_no) 唯一 ——
把"双写关联键唯一"从应用层自觉变成 DB 强制。
"""
from typing import Sequence, Union

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "70ee48107e18"
down_revision: Union[str, None] = "50af2d57a908"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_unique_constraint(
        "uq_recon_audit_detail_sheet_no",
        "recon_audit_detail",
        ["rule_sheet", "rule_no"],
    )
    op.create_unique_constraint(
        "uq_recon_current_rule_no",
        "recon_current_rule",
        ["rule_no"],
    )
    op.create_unique_constraint(
        "uq_recon_cross_rule_no",
        "recon_cross_rule",
        ["rule_no"],
    )


def downgrade() -> None:
    op.drop_constraint("uq_recon_cross_rule_no", "recon_cross_rule", type_="unique")
    op.drop_constraint("uq_recon_current_rule_no", "recon_current_rule", type_="unique")
    op.drop_constraint(
        "uq_recon_audit_detail_sheet_no", "recon_audit_detail", type_="unique"
    )
