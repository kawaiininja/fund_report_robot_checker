"""text_audit_config_tables

通道 C（文字 AI 审核）规则可配置化 —— 新增 text_audit_rule / text_audit_prompt_segment /
text_audit_config 三张专用配置表，config_change_log 增加 revision_before/revision_after 列，
并写入 Appendix A 默认数据（全部 report_type=''）。

Revision ID: 5a6350543c11
Revises: d33e83d0f00e
Create Date: 2026-07-31 10:55:08.967698

"""
from typing import Sequence, Union
import uuid

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '5a6350543c11'
down_revision: Union[str, None] = 'd33e83d0f00e'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table('text_audit_rule',
        sa.Column('id', sa.UUID(), nullable=False),
        sa.Column('rule_type', sa.String(length=30), nullable=False, comment='dimension/section_requirement/banned_word'),
        sa.Column('code', sa.String(length=50), nullable=False),
        sa.Column('name', sa.String(length=200), nullable=False, comment='显示名'),
        sa.Column('content', sa.Text(), nullable=False, comment='规则文本'),
        sa.Column('default_severity', sa.String(length=10), server_default='warning', nullable=False, comment='danger/warning/info'),
        sa.Column('report_type', sa.String(length=20), server_default='', nullable=False, comment="''=全局默认，不用 NULL"),
        sa.Column('enabled', sa.Boolean(), server_default=sa.text('true'), nullable=False),
        sa.Column('sort_order', sa.Integer(), server_default='0', nullable=False),
        sa.Column('version', sa.Integer(), server_default='1', nullable=False, comment='乐观锁版本号'),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('rule_type', 'code', 'report_type', name='uq_text_audit_rule_type_code_report')
    )
    op.create_table('text_audit_prompt_segment',
        sa.Column('id', sa.UUID(), nullable=False),
        sa.Column('segment_key', sa.String(length=50), nullable=False, comment='role_instruction/cross_check_instruction/dimension_extra'),
        sa.Column('dimension_code', sa.String(length=50), server_default='', nullable=False, comment="仅 dimension_extra 用；其他片段存 ''"),
        sa.Column('template_text', sa.Text(), nullable=False),
        sa.Column('report_type', sa.String(length=20), server_default='', nullable=False, comment="''=全局默认，不用 NULL"),
        sa.Column('enabled', sa.Boolean(), server_default=sa.text('true'), nullable=False),
        sa.Column('version', sa.Integer(), server_default='1', nullable=False, comment='乐观锁版本号'),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('segment_key', 'dimension_code', 'report_type', name='uq_text_audit_segment_key_dim_report')
    )
    op.create_table('text_audit_config',
        sa.Column('id', sa.UUID(), nullable=False),
        sa.Column('key', sa.String(length=50), nullable=False),
        sa.Column('value', sa.Text(), nullable=False),
        sa.Column('report_type', sa.String(length=20), server_default='', nullable=False, comment="''=全局默认，不用 NULL"),
        sa.Column('description', sa.String(length=500), nullable=True),
        sa.Column('version', sa.Integer(), server_default='1', nullable=False, comment='乐观锁版本号'),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('key', 'report_type', name='uq_text_audit_config_key_report')
    )
    op.add_column('config_change_log', sa.Column('revision_before', sa.Integer(), nullable=True))
    op.add_column('config_change_log', sa.Column('revision_after', sa.Integer(), nullable=True))

    # ---- Appendix A 默认数据（全部 report_type=''） ----
    rule_table = sa.table(
        'text_audit_rule',
        sa.column('id', sa.UUID),
        sa.column('rule_type', sa.String),
        sa.column('code', sa.String),
        sa.column('name', sa.String),
        sa.column('content', sa.Text),
        sa.column('default_severity', sa.String),
        sa.column('report_type', sa.String),
        sa.column('enabled', sa.Boolean),
        sa.column('sort_order', sa.Integer),
        sa.column('version', sa.Integer),
    )

    def rule_row(rule_type, code, name, content, severity, sort_order):
        return {
            'id': uuid.uuid4(),
            'rule_type': rule_type,
            'code': code,
            'name': name,
            'content': content,
            'default_severity': severity,
            'report_type': '',
            'enabled': True,
            'sort_order': sort_order,
            'version': 1,
        }

    op.bulk_insert(rule_table, [
        # dimension 5 行
        rule_row('dimension', 'disclosure_completeness', '法定披露完整性', '检查是否遗漏法律法规要求的必须披露事项', 'danger', 1),
        rule_row('dimension', 'text_compliance', '文字表述合规性', '检查是否使用了禁用词、绝对化表述或不当用语', 'warning', 2),
        rule_row('dimension', 'risk_disclosure', '风险提示充分性', '检查风险提示是否覆盖要求的风险类别', 'warning', 3),
        rule_row('dimension', 'format_norm', '格式规范性', '检查标题层级、编号连续性、标点使用等格式问题', 'info', 4),
        rule_row('dimension', 'semantic_consistency', '语义一致性', '检查不同章节对同一事项的描述是否存在矛盾', 'warning', 5),
        # section_requirement 7 行
        rule_row('section_requirement', 'sec1', '重要提示章节', '必须包含基金经理承诺、投资有风险提示', 'warning', 1),
        rule_row('section_requirement', 'sec2', '基金简介章节', '必须完整披露基金基本信息', 'warning', 2),
        rule_row('section_requirement', 'sec3', '主要财务指标/净值表现章节', '数据必须有文字说明', 'warning', 3),
        rule_row('section_requirement', 'sec4', '管理人报告章节', '必须包含公平交易专项说明', 'warning', 4),
        rule_row('section_requirement', 'sec5', '投资组合报告章节', '必须披露前十大重仓股、行业分布', 'warning', 5),
        rule_row('section_requirement', 'sec6', '开放式基金份额变动章节', '必须说明份额变动原因', 'warning', 6),
        rule_row('section_requirement', 'sec7', '其他重要信息', '披露影响投资者决策的其他重要事项及其说明', 'warning', 7),
        # banned_word 2 行
        rule_row('banned_word', '保证', '保证', '绝对化收益承诺用语，基金宣传推介与定期报告中禁止使用', 'warning', 1),
        rule_row('banned_word', '稳赚', '稳赚', '绝对化收益承诺用语，暗示保本保收益，禁止使用', 'warning', 2),
    ])

    segment_table = sa.table(
        'text_audit_prompt_segment',
        sa.column('id', sa.UUID),
        sa.column('segment_key', sa.String),
        sa.column('dimension_code', sa.String),
        sa.column('template_text', sa.Text),
        sa.column('report_type', sa.String),
        sa.column('enabled', sa.Boolean),
        sa.column('version', sa.Integer),
    )
    op.bulk_insert(segment_table, [
        {
            'id': uuid.uuid4(),
            'segment_key': 'role_instruction',
            'dimension_code': '',
            'template_text': '你是一名基金定期报告文字审核专家。请对以下章节文本进行审核，检查以下维度的问题：',
            'report_type': '',
            'enabled': True,
            'version': 1,
        },
        {
            'id': uuid.uuid4(),
            'segment_key': 'cross_check_instruction',
            'dimension_code': '',
            'template_text': '你是基金定期报告审核专家。请检查以下不同章节之间是否存在表述矛盾或不一致。',
            'report_type': '',
            'enabled': True,
            'version': 1,
        },
    ])

    config_table = sa.table(
        'text_audit_config',
        sa.column('id', sa.UUID),
        sa.column('key', sa.String),
        sa.column('value', sa.Text),
        sa.column('report_type', sa.String),
        sa.column('description', sa.String),
        sa.column('version', sa.Integer),
    )

    def config_row(key, value, description):
        return {
            'id': uuid.uuid4(),
            'key': key,
            'value': value,
            'report_type': '',
            'description': description,
            'version': 1,
        }

    op.bulk_insert(config_table, [
        config_row('confidence_downgrade_threshold', '0.6', '置信度低于该阈值时严重度降一级'),
        config_row('section_max_chars', '6000', '单章节送审最大字符数'),
        config_row('section_timeout_sec', '120', '单章节审核超时时间（秒）'),
        config_row('llm_call_timeout_sec', '60', '单次 LLM 调用超时时间（秒）'),
        config_row('section_max_retries', '1', '单章节审核最大重试次数'),
        config_row('cross_check_max_sections', '10', '交叉一致性检查最大章节数'),
        config_row('cross_check_excerpt_chars', '500', '交叉检查每章节摘录字符数'),
    ])


def downgrade() -> None:
    op.drop_column('config_change_log', 'revision_after')
    op.drop_column('config_change_log', 'revision_before')
    op.drop_table('text_audit_config')
    op.drop_table('text_audit_prompt_segment')
    op.drop_table('text_audit_rule')
