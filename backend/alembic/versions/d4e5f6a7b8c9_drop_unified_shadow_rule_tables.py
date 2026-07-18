"""drop unified shadow rule subtables (extraction/reconciliation/comparison)

Revision ID: d4e5f6a7b8c9
Revises: c3d4e5f6a7b8
Create Date: 2026-07-16 22:30:00

硬切解耦：
1. 清空 audit_issue 对影子 unified 行的引用
2. 删除 unified_rule 中 extraction/reconciliation/comparison 行及相关 version/approval
3. DROP extraction_rule / reconciliation_rule / comparison_rule
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "d4e5f6a7b8c9"
down_revision: Union[str, None] = "c3d4e5f6a7b8"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_KIND_IN = "('extraction', 'reconciliation', 'comparison')"


def upgrade() -> None:
    op.execute(
        sa.text(
            f"""
            UPDATE audit_issue
            SET unified_rule_id = NULL, rule_version_id = NULL
            WHERE unified_rule_id IN (
                SELECT id FROM unified_rule WHERE rule_kind IN {_KIND_IN}
            )
            """
        )
    )
    op.execute(
        sa.text(
            f"""
            UPDATE unified_rule
            SET current_version_id = NULL
            WHERE rule_kind IN {_KIND_IN}
            """
        )
    )
    for stmt in (
        f"DELETE FROM rule_approval WHERE rule_id IN (SELECT id FROM unified_rule WHERE rule_kind IN {_KIND_IN})",
        f"DELETE FROM rule_execution_log WHERE rule_id IN (SELECT id FROM unified_rule WHERE rule_kind IN {_KIND_IN})",
        f"DELETE FROM rule_test_case WHERE rule_id IN (SELECT id FROM unified_rule WHERE rule_kind IN {_KIND_IN})",
        f"DELETE FROM rule_version WHERE rule_id IN (SELECT id FROM unified_rule WHERE rule_kind IN {_KIND_IN})",
    ):
        op.execute(sa.text(stmt))

    for table in ("extraction_rule", "reconciliation_rule", "comparison_rule"):
        op.execute(sa.text(f"DROP TABLE IF EXISTS {table}"))

    op.execute(sa.text(f"DELETE FROM unified_rule WHERE rule_kind IN {_KIND_IN}"))


def downgrade() -> None:
    op.create_table(
        "extraction_rule",
        sa.Column("rule_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("unified_rule.id"), primary_key=True),
        sa.Column("report_type", sa.String(20), nullable=False),
        sa.Column("table_name", sa.String(100), nullable=False),
        sa.Column("total_cols", sa.String(10), nullable=False),
        sa.Column("item_col", sa.String(5)),
        sa.Column("data_start_col", sa.String(5)),
        sa.Column("item_start_row", sa.Integer()),
        sa.Column("column_names", postgresql.JSONB()),
        sa.Column("split_col", sa.String(5)),
        sa.Column("split_keyword", sa.String(50)),
        sa.Column("share_count", sa.Integer()),
    )
    op.create_table(
        "comparison_rule",
        sa.Column("rule_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("unified_rule.id"), primary_key=True),
        sa.Column("left_ufa", sa.Text(), nullable=False),
        sa.Column("right_ufa", sa.Text(), nullable=False),
        sa.Column("operator", sa.String(10), nullable=False),
        sa.Column("tolerance_abs", sa.Numeric(18, 4)),
        sa.Column("tolerance_pct", sa.Numeric(5, 4)),
        sa.Column("mapping_direction", sa.String(20)),
    )
    op.create_table(
        "reconciliation_rule",
        sa.Column("rule_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("unified_rule.id"), primary_key=True),
        sa.Column("recon_scope", sa.String(10), nullable=False),
        sa.Column("formula", sa.Text(), nullable=False),
        sa.Column("raw_formula", sa.Text()),
        sa.Column("problem_type", sa.String(50)),
        sa.Column("rule_sheet", sa.String(50)),
        sa.Column("rule_no", sa.String(20)),
        sa.Column("remark", sa.Text()),
    )
