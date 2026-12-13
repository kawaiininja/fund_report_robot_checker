from logging.config import fileConfig

from sqlalchemy import engine_from_config
from sqlalchemy import pool

from alembic import context

from app.core.config import settings
from app.core.database import Base
from app.models.models import (  # noqa: F401 — ensure all models are imported
    User,
    Fund,
    Report,
    AuditIssue,
    Rule,
    AuditSession,
    RobotChatMessage,
    AuditLog,
    # 统一规则治理新模型
    RuleCategory,
    UnifiedRule,
    ClassificationRule,
    RuleVersion,
    RuleExecutionLog,
    RuleTestCase,
    RuleApproval,
    RulesetRevision,
    RuleWorkerHeartbeat,
    # 页面配置持久化
    PageModuleRegistry,
    ModuleViewState,
    ModuleFormDraft,
    ConfigChangeLog,
    Dictionary,
    # 独立规则业务表（Excel → DB 迁移）
    FundCategoryInfo,
    FundTableInfo,
    ExtElementRule,
    ExtNamingRule,
    ExtRule31,
    ReconAuditDetail,
    ReconCurrentRule,
    ReconCrossRule,
    ReconAuditReportRule,
    ReconAccountingDataRule,
    # Channel L 技能存储
    AuditSkill,
    AuditSkillVersion,
    AuditSkillRun,
    # 集成 API Key（Phase 1a）
    IntegrationApiKey,
)

config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

config.set_main_option("sqlalchemy.url", settings.DATABASE_URL)

target_metadata = Base.metadata


def run_migrations_offline() -> None:
    url = config.get_main_option("sqlalchemy.url")
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    connectable = engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )
    with connectable.connect() as connection:
        context.configure(
            connection=connection, target_metadata=target_metadata
        )
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
