"""create_audit_skill_tables

Channel L 按需机器人技能：版本化技能存储（audit_skill / audit_skill_version）
+ 运行台账（audit_skill_run）；audit_issue 增加 skill_run_id 溯源列并放宽
issue_source 至 String(32)（新增 channel_l 来源）。

注意：
- audit_skill.published_version_id → audit_skill_version.id 与
  audit_skill_version.skill_id → audit_skill.id 构成循环外键，先建表时不带该 FK，
  最后用 op.create_foreign_key 补建（同 011_create_unified_rule_tables 模式）。
- slug 格式 CHECK（^[a-z0-9-]+$）为 PG 正则，仅在此迁移声明；模型层不声明
  （SQLite 无 `~` 运算符，测试库 create_all 会失败）。
- audit_issue.skill_run_id 历史行保持 NULL（无回填）；留存删除经 FK
  ondelete='SET NULL' 置空，绝不级联删除 issue。
- 自动生成内容已裁剪：仅保留本任务相关变更，剔除无关漂移（注释/索引/默认值）。

Revision ID: 50af2d57a908
Revises: 5a6350543c11
Create Date: 2026-08-01 15:14:15.244939

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = '50af2d57a908'
down_revision: Union[str, None] = '5a6350543c11'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # 1. audit_skill —— 技能主表（暂不带 published_version_id FK，循环外键最后补建）
    op.create_table('audit_skill',
        sa.Column('id', sa.UUID(), nullable=False),
        sa.Column('slug', sa.String(length=64), nullable=False),
        sa.Column('name', sa.String(length=128), nullable=False),
        sa.Column('description', sa.Text(), nullable=False),
        sa.Column('mode', sa.String(length=16), nullable=False, comment='filter/discover，技能级固定'),
        sa.Column('status', sa.String(length=16), server_default='draft', nullable=False, comment='draft/published/archived'),
        sa.Column('published_version_id', sa.UUID(), nullable=True),
        sa.Column('created_by', sa.UUID(), nullable=True),
        sa.Column('updated_by', sa.UUID(), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("mode IN ('filter', 'discover')", name='ck_audit_skill_mode'),
        sa.CheckConstraint("status IN ('draft', 'published', 'archived')", name='ck_audit_skill_status'),
        sa.ForeignKeyConstraint(['created_by'], ['users.id'], ),
        sa.ForeignKeyConstraint(['updated_by'], ['users.id'], ),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('slug')
    )
    # slug 机器可读格式校验（PG 正则；SQLite 无 `~` 运算符，模型层不声明）
    op.create_check_constraint(
        'ck_audit_skill_slug_format', 'audit_skill', "slug ~ '^[a-z0-9-]+$'"
    )

    # 2. audit_skill_version —— 不可变版本快照
    op.create_table('audit_skill_version',
        sa.Column('id', sa.UUID(), nullable=False),
        sa.Column('skill_id', sa.UUID(), nullable=False),
        sa.Column('version', sa.Integer(), nullable=False),
        sa.Column('state', sa.String(length=16), server_default='draft', nullable=False, comment='draft/try/published/superseded/rolled_back'),
        sa.Column('title', sa.String(length=128), nullable=False),
        sa.Column('system_prompt', sa.Text(), nullable=False),
        sa.Column('user_prompt_template', sa.Text(), nullable=False),
        sa.Column('config', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column('changelog', sa.Text(), nullable=True),
        sa.Column('created_by', sa.UUID(), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('published_at', sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("state IN ('draft', 'try', 'published', 'superseded', 'rolled_back')", name='ck_audit_skill_version_state'),
        sa.ForeignKeyConstraint(['created_by'], ['users.id'], ),
        sa.ForeignKeyConstraint(['skill_id'], ['audit_skill.id'], ),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('skill_id', 'version', name='uq_audit_skill_version_skill_version')
    )

    # 3. audit_skill_run —— 运行台账
    op.create_table('audit_skill_run',
        sa.Column('id', sa.UUID(), nullable=False),
        sa.Column('skill_id', sa.UUID(), nullable=False),
        sa.Column('skill_version_id', sa.UUID(), nullable=False),
        sa.Column('report_id', sa.UUID(), nullable=False),
        sa.Column('session_id', sa.String(), nullable=True),
        sa.Column('trigger', sa.String(length=32), nullable=False, comment='robot/api/pipeline'),
        sa.Column('status', sa.String(length=16), server_default='queued', nullable=False, comment='queued/running/succeeded/partial/failed/cancelled'),
        sa.Column('progress', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column('result_summary', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column('error_message', sa.Text(), nullable=True),
        sa.Column('started_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('finished_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('created_by', sa.UUID(), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('worker_id', sa.String(length=128), nullable=True),
        sa.Column('lease_until', sa.DateTime(timezone=True), nullable=True),
        sa.Column('attempt_count', sa.Integer(), server_default='0', nullable=False),
        sa.Column('last_heartbeat_at', sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("status IN ('queued', 'running', 'succeeded', 'partial', 'failed', 'cancelled')", name='ck_audit_skill_run_status'),
        sa.CheckConstraint("trigger IN ('robot', 'api', 'pipeline')", name='ck_audit_skill_run_trigger'),
        sa.ForeignKeyConstraint(['created_by'], ['users.id'], ),
        sa.ForeignKeyConstraint(['report_id'], ['report.id'], ),
        sa.ForeignKeyConstraint(['skill_id'], ['audit_skill.id'], ),
        sa.ForeignKeyConstraint(['skill_version_id'], ['audit_skill_version.id'], ),
        sa.PrimaryKeyConstraint('id')
    )
    op.create_index('ix_audit_skill_run_created_at', 'audit_skill_run', [sa.text('created_at DESC')], unique=False)
    op.create_index('ix_audit_skill_run_report_status', 'audit_skill_run', ['report_id', 'status'], unique=False)
    op.create_index('ix_audit_skill_run_skill_version', 'audit_skill_run', ['skill_version_id'], unique=False)
    op.create_index('ix_audit_skill_run_skill_id', 'audit_skill_run', ['skill_id'], unique=False)

    # 4. 补建循环外键：audit_skill.published_version_id → audit_skill_version.id
    op.create_foreign_key(
        'fk_audit_skill_published_version',
        'audit_skill',
        'audit_skill_version',
        ['published_version_id'],
        ['id'],
    )

    # 5. audit_issue：issue_source 放宽至 32（新增 channel_l 来源）
    op.alter_column('audit_issue', 'issue_source', type_=sa.String(32),
                    comment='rule / data_validator / ai_audit / channel_l / manual')

    # 6. audit_issue：skill_run_id 溯源列（历史行保持 NULL，无回填；
    #    留存删除经 FK SET NULL 置空，不级联删 issue）
    op.add_column('audit_issue', sa.Column('skill_run_id', sa.UUID(), nullable=True))
    op.create_foreign_key('fk_audit_issue_skill_run_id', 'audit_issue', 'audit_skill_run',
                          ['skill_run_id'], ['id'], ondelete='SET NULL')
    op.create_index('ix_audit_issue_skill_run_id', 'audit_issue', ['skill_run_id'])


def downgrade() -> None:
    op.drop_constraint('fk_audit_issue_skill_run_id', 'audit_issue', type_='foreignkey')
    op.drop_index('ix_audit_issue_skill_run_id', table_name='audit_issue')
    op.drop_column('audit_issue', 'skill_run_id')
    op.alter_column('audit_issue', 'issue_source', type_=sa.String(20), comment=None)
    # comment=None 不会生成 SQL，须显式清除 upgrade 写入的列注释（PG 语法，与本迁移 PG-only 一致）
    op.execute("COMMENT ON COLUMN audit_issue.issue_source IS NULL")
    op.drop_constraint('fk_audit_skill_published_version', 'audit_skill', type_='foreignkey')
    op.drop_index('ix_audit_skill_run_skill_id', table_name='audit_skill_run')
    op.drop_index('ix_audit_skill_run_skill_version', table_name='audit_skill_run')
    op.drop_index('ix_audit_skill_run_report_status', table_name='audit_skill_run')
    op.drop_index('ix_audit_skill_run_created_at', table_name='audit_skill_run')
    op.drop_table('audit_skill_run')
    op.drop_table('audit_skill_version')
    op.drop_table('audit_skill')
