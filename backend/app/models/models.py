"""ORM 模型 —— 与设计文档 §8 数据库核心表结构对应"""

import uuid
from datetime import date, datetime

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from ..core.database import Base


class User(Base):
    __tablename__ = "users"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    username: Mapped[str] = mapped_column(String(50), unique=True, nullable=False)
    display_name: Mapped[str] = mapped_column(String(50), nullable=False)
    role: Mapped[str] = mapped_column(
        String(20), nullable=False
    )  # auditor, fund_accountant, reviewer, rule_admin, admin
    password_hash: Mapped[str] = mapped_column(String, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    allowed_fund_codes: Mapped[list | None] = mapped_column(JSONB, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    # Relationships
    issues_handled = relationship("AuditIssue", back_populates="handler_user", foreign_keys="AuditIssue.handler")
    audit_sessions = relationship("AuditSession", back_populates="operator_user", foreign_keys="AuditSession.operator")
    audit_logs = relationship("AuditLog", back_populates="user")

    def __repr__(self):
        return f"<User {self.username}>"


class Fund(Base):
    __tablename__ = "fund"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    code: Mapped[str] = mapped_column(String(10), unique=True, nullable=False)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    type: Mapped[str | None] = mapped_column(String(30))
    stage: Mapped[str | None] = mapped_column(String(20), comment="产品阶段：已成立/已清盘/已终止")
    established_date: Mapped[date | None] = mapped_column(comment="产品成立日")
    last_operation_date: Mapped[date | None] = mapped_column(comment="最后运作日")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    updated_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), onupdate=func.now()
    )

    # Relationships
    reports = relationship("Report", back_populates="fund")

    def __repr__(self):
        return f"<Fund {self.code} {self.name}>"


class Report(Base):
    __tablename__ = "report"
    __table_args__ = (
        Index("ix_report_created_at", "created_at"),
        Index("ix_report_status", "status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    fund_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("fund.id"), nullable=False
    )
    report_type: Mapped[str] = mapped_column(String(20), nullable=False)
    period_end: Mapped[datetime] = mapped_column(Date, nullable=False)
    version: Mapped[str] = mapped_column(String(20), default="初稿")
    parent_version_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("report.id")
    )
    file_url: Mapped[str | None] = mapped_column(Text)
    # 大字段独立存储，避免 JSONB 全量加载（H-5 修复）
    raw_text: Mapped[str | None] = mapped_column(Text)
    content_html: Mapped[str | None] = mapped_column(Text)
    # 结构化元数据（不含 raw_text / content_html，体积可控）
    parsed_structure: Mapped[dict | None] = mapped_column(JSONB)
    status: Mapped[str] = mapped_column(String(20), default="待审核")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    # Relationships
    fund = relationship("Fund", back_populates="reports")
    issues = relationship("AuditIssue", back_populates="report")
    parent_version = relationship("Report", remote_side=[id], backref="child_versions")
    sessions = relationship("AuditSession", back_populates="report", order_by="AuditSession.started_at.desc()")

    def __repr__(self):
        return f"<Report {self.id} status={self.status}>"


class AuditIssue(Base):
    __tablename__ = "audit_issue"
    __table_args__ = (
        Index("ix_audit_issue_severity", "severity"),
        Index("ix_audit_issue_status", "status"),
        Index("ix_audit_issue_skill_run_id", "skill_run_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    report_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("report.id"), nullable=False
    )
    severity: Mapped[str] = mapped_column(String(10), nullable=False)
    section: Mapped[str | None] = mapped_column(String(100))
    section_title: Mapped[str | None] = mapped_column(Text)
    title: Mapped[str] = mapped_column(String(500), nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    rule_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("rule.id")
    )
    # ---- 统一规则治理：新执行链路写入统一规则 ID 与版本（兼容期与 rule_id 并存）----
    unified_rule_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("unified_rule.id")
    )
    rule_version_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("rule_version.id")
    )
    highlight_pos: Mapped[dict | None] = mapped_column(JSONB)
    diff_value: Mapped[str | None] = mapped_column(Text)
    ai_suggestion: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(20), default="待处理")
    handler: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id")
    )
    handled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # ---- 新增字段（吸收自 Kimi）----
    issue_source: Mapped[str | None] = mapped_column(String(32))  # rule / data_validator / ai_audit / channel_l / manual
    element_type: Mapped[str | None] = mapped_column(String(20))  # data / text / mixed
    task_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("audit_task.id")
    )
    # Channel L 溯源：产生该问题的技能运行；留存删除置 NULL（ondelete SET NULL），不级联删 issue
    skill_run_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("audit_skill_run.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    # Relationships
    report = relationship("Report", back_populates="issues")
    rule = relationship("Rule", back_populates="issues")
    handler_user = relationship("User", back_populates="issues_handled", foreign_keys=[handler])
    audit_task = relationship("AuditTask", back_populates="issues")

    def __repr__(self):
        return f"<AuditIssue {self.id} severity={self.severity}>"


class Rule(Base):
    __tablename__ = "rule"
    __table_args__ = (
        Index("ix_rule_category", "category"),
        Index("ix_rule_enabled", "enabled"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    parent_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("rule.id")
    )
    category: Mapped[str] = mapped_column(String(50), nullable=False)
    code: Mapped[str] = mapped_column(String(20), unique=True, nullable=False)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    expression: Mapped[str | None] = mapped_column(Text)
    severity: Mapped[str] = mapped_column(String(10), default="warning")
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    # Relationships
    children = relationship("Rule", backref="parent", remote_side=[id])
    issues = relationship("AuditIssue", back_populates="rule")

    def __repr__(self):
        return f"<Rule {self.code} {self.name}>"


class AuditSession(Base):
    __tablename__ = "audit_session"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    report_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("report.id"), nullable=False
    )
    operator: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id"), nullable=False
    )
    robot_verdict: Mapped[str | None] = mapped_column(Text)
    confidence: Mapped[float | None] = mapped_column(Numeric(5, 2))
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    pipeline_error: Mapped[str | None] = mapped_column(Text)
    pipeline_failed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    # Relationships
    report = relationship("Report", back_populates="sessions")
    operator_user = relationship("User", back_populates="audit_sessions", foreign_keys=[operator])

    def __repr__(self):
        return f"<AuditSession {self.id}>"


class RobotChatMessage(Base):
    __tablename__ = "robot_chat_message"
    __table_args__ = (
        Index("ix_robot_chat_session", "session_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    session_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id"), nullable=True, index=True
    )
    role: Mapped[str] = mapped_column(String(10), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    def __repr__(self):
        return f"<RobotChatMessage {self.id} role={self.role}>"


class AuditLog(Base):
    __tablename__ = "audit_logs"
    __table_args__ = (
        Index("ix_audit_logs_user", "user_id"),
        Index("ix_audit_logs_action", "action"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id"), nullable=False
    )
    action: Mapped[str] = mapped_column(String(50), nullable=False)
    target_type: Mapped[str] = mapped_column(String(20), nullable=False)
    target_id: Mapped[str] = mapped_column(String, nullable=False)
    old_value: Mapped[dict | None] = mapped_column(JSONB)
    new_value: Mapped[dict | None] = mapped_column(JSONB)
    ip_address: Mapped[str | None] = mapped_column(String(45))
    user_agent: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    # Relationships
    user = relationship("User", back_populates="audit_logs")

    def __repr__(self):
        return f"<AuditLog {self.id} action={self.action}>"


# ============================================================
# 以下为从 Kimi 吸收的新增模型
# ============================================================


class AuditTask(Base):
    """统一审核任务模型，兼容 Report 审核和 Word 文档审核"""
    __tablename__ = "audit_task"
    __table_args__ = (
        Index("ix_audit_task_status", "status"),
        Index("ix_audit_task_source", "source_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    task_type: Mapped[str] = mapped_column(String(20), default="report", nullable=False)  # report / word_doc
    source_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    doc_type: Mapped[str] = mapped_column(String(50), default="", nullable=False, index=True)
    doc_type_confidence: Mapped[str | None] = mapped_column(String(10))
    classified_by: Mapped[str] = mapped_column(String(20), default="system")
    title: Mapped[str] = mapped_column(String(200), default="", nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="待审核", nullable=False)
    file_url: Mapped[str | None] = mapped_column(Text)
    # 大字段独立存储，避免 JSONB 全量加载（H-5 修复）
    raw_text: Mapped[str | None] = mapped_column(Text)
    content_html: Mapped[str | None] = mapped_column(Text)
    # 结构化元数据（不含 raw_text / content_html，体积可控）
    parsed_structure: Mapped[dict | None] = mapped_column(JSONB)
    audit_summary: Mapped[dict | None] = mapped_column(JSONB)
    handler_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    # Relationships
    issues = relationship("AuditIssue", back_populates="audit_task")
    handler_user = relationship("User", foreign_keys=[handler_id])

    def __repr__(self):
        return f"<AuditTask {self.id} type={self.task_type} status={self.status}>"


class ExtractionProfile(Base):
    """文档提取规则配置模型，按文档类型定义数据提取规则与文字审核范围"""
    __tablename__ = "extraction_profile"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    doc_type: Mapped[str] = mapped_column(String(50), nullable=False, unique=True)
    version: Mapped[str] = mapped_column(String(20), default="v1")
    description: Mapped[str] = mapped_column(String(500), default="")
    data_rules: Mapped[dict | None] = mapped_column(JSONB)
    text_sections: Mapped[dict | None] = mapped_column(JSONB)
    classify_patterns: Mapped[dict | None] = mapped_column(JSONB)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    def __repr__(self):
        return f"<ExtractionProfile {self.doc_type} v{self.version}>"


class ScanLog(Base):
    """文件夹扫描日志模型"""
    __tablename__ = "scan_log"
    __table_args__ = (
        Index("ix_scan_log_status", "status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    file_path: Mapped[str] = mapped_column(Text, nullable=False)
    file_name: Mapped[str] = mapped_column(String(255), nullable=False)
    file_size: Mapped[int] = mapped_column(Integer, default=0)
    file_hash: Mapped[str] = mapped_column(String(64), default="")
    status: Mapped[str] = mapped_column(String(20), default="pending", nullable=False)
    sub_stage: Mapped[str | None] = mapped_column(String(30))
    doc_type: Mapped[str] = mapped_column(String(50), default="", index=True)
    confidence: Mapped[str | None] = mapped_column(String(10))
    error_message: Mapped[str | None] = mapped_column(Text)
    task_id: Mapped[str | None] = mapped_column(String(36))
    file_info_json: Mapped[dict | None] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    def __repr__(self):
        return f"<ScanLog {self.file_name} status={self.status}>"


class Document(Base):
    """文档管理模型"""
    __tablename__ = "document"
    __table_args__ = (
        Index("ix_document_doc_type", "doc_type"),
        Index("ix_document_status", "status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    fund_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("fund.id"), index=True
    )
    doc_type: Mapped[str] = mapped_column(String(30), nullable=False)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    file_url: Mapped[str | None] = mapped_column(Text)
    file_size: Mapped[int] = mapped_column(Integer, default=0)
    version: Mapped[str] = mapped_column(String(20), default="")
    period: Mapped[str] = mapped_column(String(20), default="")
    status: Mapped[str] = mapped_column(String(20), default="待归档")
    doc_type_confidence: Mapped[str | None] = mapped_column(String(10))
    classified_by: Mapped[str] = mapped_column(String(20), default="manual")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    # Relationships
    fund = relationship("Fund", foreign_keys=[fund_id])

    def __repr__(self):
        return f"<Document {self.title} type={self.doc_type}>"


class SystemConfig(Base):
    """系统配置键值对模型"""
    __tablename__ = "system_config"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    key: Mapped[str] = mapped_column(String(100), unique=True, nullable=False)
    value: Mapped[str] = mapped_column(Text, default="")
    description: Mapped[str] = mapped_column(String(255), default="")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    def __repr__(self):
        return f"<SystemConfig {self.key}>"


class Template(Base):
    """模板模型"""
    __tablename__ = "template"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    doc_type: Mapped[str] = mapped_column(String(50), nullable=False)
    scope: Mapped[str] = mapped_column(String(100), default="全部基金")
    file_url: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(20), default="启用")
    description: Mapped[str | None] = mapped_column(Text)
    version: Mapped[str] = mapped_column(String(20), default="1.0")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    def __repr__(self):
        return f"<Template {self.name}>"


class RuleConfig(Base):
    """规则动态配置模型"""
    __tablename__ = "rule_config"
    __table_args__ = (
        Index("ix_rule_config_rule_code", "rule_code"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    rule_code: Mapped[str] = mapped_column(String(50), unique=True, nullable=False)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    rule_type: Mapped[str] = mapped_column(String(20), default="dsl")  # dsl, python
    dsl_expression: Mapped[str | None] = mapped_column(Text)
    thresholds: Mapped[dict | None] = mapped_column(JSONB)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    severity: Mapped[str] = mapped_column(String(20), default="warning")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    def __repr__(self):
        return f"<RuleConfig {self.rule_code} {self.name}>"


class ExtractedBasicInfo(Base):
    __tablename__ = "extracted_basic_info"
    __table_args__ = (Index("ix_extracted_basic_info_report_id", "report_id"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    report_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("report.id"), nullable=False)
    file_path: Mapped[str] = mapped_column(Text, default="")
    file_name: Mapped[str] = mapped_column(String(255), default="")
    fund_code: Mapped[str] = mapped_column(String(20), default="")
    fund_name: Mapped[str] = mapped_column(String(200), default="")
    report_date: Mapped[str] = mapped_column(String(20), default="")
    fund_type: Mapped[str] = mapped_column(String(50), default="")
    share_class: Mapped[str] = mapped_column(String(50), default="")
    report_type: Mapped[str] = mapped_column(String(50), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ExtractedFinancialIndicator(Base):
    __tablename__ = "extracted_financial_indicators"
    __table_args__ = (Index("ix_extracted_financial_report_id", "report_id"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    report_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("report.id"), nullable=False)
    fund_code: Mapped[str] = mapped_column(String(20), default="")
    fund_name: Mapped[str] = mapped_column(String(200), default="")
    report_date: Mapped[str] = mapped_column(String(20), default="")
    share_class: Mapped[str] = mapped_column(String(50), default="")
    indicator_name: Mapped[str] = mapped_column(String(200), default="")
    amounts: Mapped[str] = mapped_column(Text, default="")
    percentages: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ExtractedNavPerformance(Base):
    __tablename__ = "extracted_nav_performance"
    __table_args__ = (Index("ix_extracted_nav_report_id", "report_id"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    report_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("report.id"), nullable=False)
    fund_code: Mapped[str] = mapped_column(String(20), default="")
    fund_name: Mapped[str] = mapped_column(String(200), default="")
    report_date: Mapped[str] = mapped_column(String(20), default="")
    share_class: Mapped[str] = mapped_column(String(50), default="")
    period: Mapped[str] = mapped_column(String(50), default="")
    nav_growth_rate: Mapped[str] = mapped_column(String(50), default="")
    nav_growth_rate_std: Mapped[str] = mapped_column(String(50), default="")
    benchmark_return: Mapped[str] = mapped_column(String(50), default="")
    benchmark_return_std: Mapped[str] = mapped_column(String(50), default="")
    difference_1: Mapped[str] = mapped_column(String(50), default="")
    difference_2: Mapped[str] = mapped_column(String(50), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ExtractedPortfolio(Base):
    __tablename__ = "extracted_portfolio"
    __table_args__ = (Index("ix_extracted_portfolio_report_id", "report_id"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    report_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("report.id"), nullable=False)
    fund_code: Mapped[str] = mapped_column(String(20), default="")
    fund_name: Mapped[str] = mapped_column(String(200), default="")
    report_date: Mapped[str] = mapped_column(String(20), default="")
    share_class: Mapped[str] = mapped_column(String(50), default="")
    item: Mapped[str] = mapped_column(String(200), default="")
    amount: Mapped[str] = mapped_column(String(100), default="")
    percentage: Mapped[str] = mapped_column(String(50), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ExtractedShareChange(Base):
    __tablename__ = "extracted_share_changes"
    __table_args__ = (Index("ix_extracted_share_report_id", "report_id"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    report_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("report.id"), nullable=False)
    fund_code: Mapped[str] = mapped_column(String(20), default="")
    fund_name: Mapped[str] = mapped_column(String(200), default="")
    report_date: Mapped[str] = mapped_column(String(20), default="")
    share_class: Mapped[str] = mapped_column(String(50), default="")
    begin_share: Mapped[str] = mapped_column(String(100), default="")
    end_share: Mapped[str] = mapped_column(String(100), default="")
    subscription_share: Mapped[str] = mapped_column(String(100), default="")
    redemption_share: Mapped[str] = mapped_column(String(100), default="")
    change_amount: Mapped[str] = mapped_column(String(100), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class UFAExtractionRun(Base):
    """Channel U 单次 UFA 提取运行元数据。"""
    __tablename__ = "ufa_extraction_run"
    __table_args__ = (
        Index("ix_ufa_extract_run_report_id", "report_id"),
        Index("ix_ufa_extract_run_query", "fund_code", "report_type", "period"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    report_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("report.id", ondelete="CASCADE"), nullable=False)
    fund_code: Mapped[str] = mapped_column(String(20), default="")
    report_type: Mapped[str] = mapped_column(String(50), default="")
    period: Mapped[str] = mapped_column(String(20), default="")
    source_file: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(20), default="success")
    summary: Mapped[dict | None] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    field_values = relationship("UFAFieldValue", back_populates="run", cascade="all, delete-orphan")
    reconciliation_runs = relationship("UFAReconciliationRun", back_populates="extract_run", cascade="all, delete-orphan")


class UFAFieldValue(Base):
    """Channel U 明细底稿值，保留来源表格坐标以便后续高亮回溯。"""
    __tablename__ = "ufa_field_value"
    __table_args__ = (
        Index("ix_ufa_field_val_run_addr", "run_id", "ufa_address"),
        Index("ix_ufa_field_val_report_id", "report_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    run_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("ufa_extraction_run.id", ondelete="CASCADE"), nullable=False)
    report_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("report.id", ondelete="CASCADE"), nullable=False)
    category: Mapped[str] = mapped_column(String(50), default="")
    ufa_address: Mapped[str] = mapped_column(String(255), default="")
    label: Mapped[str] = mapped_column(String(255), default="")
    raw_value: Mapped[str] = mapped_column(Text, default="")
    numeric_value: Mapped[float | None] = mapped_column(Numeric(20, 6))
    source_table_index: Mapped[int | None] = mapped_column(Integer)
    source_row: Mapped[int | None] = mapped_column(Integer)
    source_col: Mapped[int | None] = mapped_column(Integer)
    extra: Mapped[dict | None] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    run = relationship("UFAExtractionRun", back_populates="field_values")


class UFAReconciliationRun(Base):
    """Channel U 校验运行摘要。"""
    __tablename__ = "ufa_reconciliation_run"
    __table_args__ = (
        Index("ix_ufa_recon_run_extract_run_id", "extract_run_id"),
        Index("ix_ufa_recon_run_report_id", "report_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    extract_run_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("ufa_extraction_run.id", ondelete="CASCADE"), nullable=False)
    report_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("report.id", ondelete="CASCADE"), nullable=False)
    scope: Mapped[str] = mapped_column(String(20), default="current")
    status: Mapped[str] = mapped_column(String(20), default="success")
    rules_total: Mapped[int] = mapped_column(Integer, default=0)
    rules_passed: Mapped[int] = mapped_column(Integer, default=0)
    rules_failed: Mapped[int] = mapped_column(Integer, default=0)
    rules_skipped: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    extract_run = relationship("UFAExtractionRun", back_populates="reconciliation_runs")
    results = relationship("UFAReconciliationResult", back_populates="run", cascade="all, delete-orphan")


class UFAReconciliationResult(Base):
    """Channel U 单条校验结果。"""
    __tablename__ = "ufa_reconciliation_result"
    __table_args__ = (
        Index("ix_ufa_recon_result_run_id", "run_id"),
        Index("ix_ufa_recon_result_status", "status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    run_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("ufa_reconciliation_run.id", ondelete="CASCADE"), nullable=False)
    rule_code: Mapped[str] = mapped_column(String(50), default="")
    rule_name: Mapped[str] = mapped_column(String(255), default="")
    formula: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(30), default="pass")
    severity: Mapped[str] = mapped_column(String(20), default="warning")
    left_value: Mapped[str | None] = mapped_column(Text)
    right_value: Mapped[str | None] = mapped_column(Text)
    diff_value: Mapped[str | None] = mapped_column(Text)
    message: Mapped[str | None] = mapped_column(Text)
    source_table_index: Mapped[int | None] = mapped_column(Integer)
    extra: Mapped[dict | None] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    run = relationship("UFAReconciliationRun", back_populates="results")


# ============================================================
# 统一规则治理（策略 A）：统一表族
# 依据 docs/规则统一治理实施方案-策略A.md §2.2 - §2.5、§2.8.2、§6.3.1
# ============================================================


class RuleCategory(Base):
    """分类树节点 —— 前端 6 大一级分类及其子节点的持久化，支持动态扩展。"""
    __tablename__ = "rule_category"
    __table_args__ = (
        Index("ix_rule_category_parent", "parent_id"),
        Index("ix_rule_category_sort", "sort_order"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    parent_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("rule_category.id")
    )
    code: Mapped[str] = mapped_column(String(50), unique=True, nullable=False)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    icon: Mapped[str | None] = mapped_column(String(10))
    rule_kind: Mapped[str | None] = mapped_column(String(20), comment="该节点下规则的 rule_kind 约束")
    sort_order: Mapped[int] = mapped_column(Integer, default=0)

    children = relationship("RuleCategory", backref="parent", remote_side=[id])

    def __repr__(self):
        return f"<RuleCategory {self.code} {self.name}>"


class UnifiedRule(Base):
    """统一规则主表 —— 所有规则的公共元数据，按 rule_kind 区分四类。"""
    __tablename__ = "unified_rule"
    __table_args__ = (
        Index("ix_unified_rule_kind_enabled", "rule_kind", "enabled"),
        Index("ix_unified_rule_category", "category_id"),
        Index("ix_unified_rule_code", "code", unique=True),
        Index("ix_unified_rule_status", "status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    category_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("rule_category.id")
    )
    rule_kind: Mapped[str] = mapped_column(
        String(20), nullable=False, comment="classification/extraction/comparison/reconciliation"
    )
    code: Mapped[str] = mapped_column(String(50), nullable=False)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    severity: Mapped[str] = mapped_column(String(10), default="warning")
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    status: Mapped[str] = mapped_column(String(20), default="draft", comment="draft/active/deprecated/archived")
    source: Mapped[str] = mapped_column(String(20), default="db", comment="db/python/excel_import/manual")
    engine_type: Mapped[str] = mapped_column(String(20), default="dsl", comment="python_decorator/dsl/ufa_ast/regex")
    engine_ref: Mapped[str | None] = mapped_column(Text)
    import_batch_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    priority: Mapped[int] = mapped_column(Integer, default=0)
    effective_from: Mapped[date | None] = mapped_column(Date)
    effective_to: Mapped[date | None] = mapped_column(Date)
    applicable_fund_types: Mapped[dict | None] = mapped_column(JSONB)
    excluded_fund_types: Mapped[dict | None] = mapped_column(JSONB)
    applicable_fund_codes: Mapped[dict | None] = mapped_column(JSONB)
    excluded_fund_codes: Mapped[dict | None] = mapped_column(JSONB)
    applicable_report_types: Mapped[dict | None] = mapped_column(JSONB)
    skip_new_fund: Mapped[bool] = mapped_column(Boolean, default=False)
    source_fingerprint: Mapped[str | None] = mapped_column(String(128), comment="Excel行hash/函数签名/DSL内容hash，用于漂移检测")
    # 循环外键：rule_version.rule_id → unified_rule.id，unified_rule.current_version_id → rule_version.id
    # use_alter=True 让 create_all/drop_all 用 ALTER 处理循环；teardown 清表需先 SET NULL（见 conftest）
    current_version_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("rule_version.id", use_alter=True, name="fk_unified_rule_current_version")
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), onupdate=func.now())
    created_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"))
    updated_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"))

    category = relationship("RuleCategory")
    current_version = relationship("RuleVersion", foreign_keys=[current_version_id])

    def __repr__(self):
        return f"<UnifiedRule {self.code} {self.name} kind={self.rule_kind}>"


class ClassificationRule(Base):
    """分类规则子表（1:1）—— 关键词组合 → 标准值（基金类型/报告类型）。"""
    __tablename__ = "classification_rule"

    rule_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("unified_rule.id"), primary_key=True
    )
    classify_target: Mapped[str] = mapped_column(String(20), comment="fund_type/report_type")
    keywords: Mapped[dict | None] = mapped_column(JSONB, comment="关键词组合（全部命中判定）")
    output_value: Mapped[str] = mapped_column(String(100))
    priority: Mapped[int] = mapped_column(Integer, default=0)
    production_enabled: Mapped[bool] = mapped_column(Boolean, default=False, comment="阶段二默认false，需黄金回归通过才启用")

    rule = relationship("UnifiedRule")

    def __repr__(self):
        return f"<ClassificationRule {self.rule_id} target={self.classify_target}>"


# ExtractionRule / ComparisonRule / ReconciliationRule 影子子表已 DROP（迁移 d4e5f6a7b8c9）。
# 提取/勾稽真相源：ext_* / recon_* / recon_audit_detail；统一栈仅保留 classification_rule。


class RuleVersion(Base):
    """版本快照 —— 每次规则变更产生不可变快照，回滚以快照生成新递增版本。"""
    __tablename__ = "rule_version"
    __table_args__ = (
        Index("ix_rule_version_rule_id", "rule_id"),
        Index("ix_rule_version_created", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    rule_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("unified_rule.id"), nullable=False
    )
    version_no: Mapped[int] = mapped_column(Integer, nullable=False)
    snapshot: Mapped[dict | None] = mapped_column(JSONB, comment="规则完整快照含子表")
    change_summary: Mapped[str | None] = mapped_column(Text)
    changed_fields: Mapped[dict | None] = mapped_column(JSONB, comment="变更字段列表")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    created_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"))

    rule = relationship("UnifiedRule", foreign_keys=[rule_id])

    def __repr__(self):
        return f"<RuleVersion {self.rule_id} v{self.version_no}>"


class RuleExecutionLog(Base):
    """执行日志 —— 记录每次规则执行（test/dry_run/production）的结果与耗时。"""
    __tablename__ = "rule_execution_log"
    __table_args__ = (
        Index("ix_rule_exec_log_rule_time", "rule_id", "executed_at"),
        Index("ix_rule_exec_log_report", "report_id"),
        Index("ix_rule_exec_log_mode_status", "execution_mode", "status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    rule_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    rule_version_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    report_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("report.id"))
    task_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("audit_task.id"))
    issue_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("audit_issue.id"))
    request_id: Mapped[str | None] = mapped_column(String(100), comment="单次请求/批量执行链路追踪ID")
    execution_mode: Mapped[str] = mapped_column(String(20), comment="test/dry_run/production")
    status: Mapped[str] = mapped_column(String(20), comment="pass/fail/error/skipped")
    duration_ms: Mapped[int] = mapped_column(Integer, default=0)
    worker_id: Mapped[str | None] = mapped_column(String(100))
    result_detail: Mapped[dict | None] = mapped_column(JSONB)
    executed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    def __repr__(self):
        return f"<RuleExecutionLog {self.rule_id} mode={self.execution_mode} status={self.status}>"


class RuleTestCase(Base):
    """测试用例 —— 单规则测试的输入样例与预期结果。"""
    __tablename__ = "rule_test_case"
    __table_args__ = (
        Index("ix_rule_test_case_rule_id", "rule_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    rule_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("unified_rule.id"), nullable=False)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    input_data: Mapped[dict | None] = mapped_column(JSONB, comment="输入样例（脱敏）")
    expected_status: Mapped[str] = mapped_column(String(20), comment="pass/fail")
    expected_detail: Mapped[dict | None] = mapped_column(JSONB)
    last_run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_run_passed: Mapped[bool | None] = mapped_column(Boolean)

    def __repr__(self):
        return f"<RuleTestCase {self.rule_id} {self.name}>"


class RuleApproval(Base):
    """审批记录 —— 生产生效类操作（发布/启停/回滚/归档）的审批链。"""
    __tablename__ = "rule_approval"
    __table_args__ = (
        Index("ix_rule_approval_rule_id", "rule_id"),
        Index("ix_rule_approval_status", "status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    rule_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("unified_rule.id"), nullable=False)
    target_version_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("rule_version.id"))
    action: Mapped[str] = mapped_column(String(20), comment="publish/disable/enable/rollback/archive")
    status: Mapped[str] = mapped_column(String(20), default="pending", comment="pending/approved/rejected/cancelled")
    requested_by: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False)
    approved_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"))
    reason: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    def __repr__(self):
        return f"<RuleApproval {self.rule_id} action={self.action} status={self.status}>"


class RulesetRevision(Base):
    """全局修订号 —— 单行表，每次发布/回滚/批量导入后递增，用于多 worker 缓存刷新协议。"""
    __tablename__ = "ruleset_revision"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=False)
    revision: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    changed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    changed_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"))
    change_reason: Mapped[str | None] = mapped_column(Text)

    def __repr__(self):
        return f"<RulesetRevision id={self.id} rev={self.revision}>"


class RuleWorkerHeartbeat(Base):
    """worker 心跳 —— 多 worker 环境下各进程规则快照加载状态与一致性校验依据。"""
    __tablename__ = "rule_worker_heartbeat"
    __table_args__ = (
        Index("ix_rule_worker_heartbeat_at", "heartbeat_at"),
    )

    worker_id: Mapped[str] = mapped_column(String(100), primary_key=True)
    loaded_revision: Mapped[int] = mapped_column(Integer, default=0)
    rules_loaded: Mapped[bool] = mapped_column(Boolean, default=False)
    rules_source: Mapped[str | None] = mapped_column(String(20), comment="db/excel/legacy")
    parse_error_count: Mapped[int] = mapped_column(Integer, default=0)
    last_reload_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    heartbeat_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    error_summary: Mapped[str | None] = mapped_column(Text)

    def __repr__(self):
        return f"<RuleWorkerHeartbeat {self.worker_id} rev={self.loaded_revision} loaded={self.rules_loaded}>"


# ============================================================
# 规则引擎页面配置持久化
# 依据 docs/规则引擎页面配置持久化方案.md
# ============================================================


class PageModuleRegistry(Base):
    """页面模块注册表 —— 动态 Tab 注册，支持层级结构与 config_schema 驱动校验。"""
    __tablename__ = "page_module_registry"
    __table_args__ = (
        UniqueConstraint("page_key", "module_key", name="uq_page_module_registry_key"),
        Index("ix_pmr_page_key", "page_key"),
        Index("ix_pmr_parent_key", "parent_key"),
        Index("ix_pmr_sort", "sort_order"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    page_key: Mapped[str] = mapped_column(String(64), nullable=False, comment="页面标识如 rules_engine")
    module_key: Mapped[str] = mapped_column(String(64), nullable=False, comment="模块标识如 classification")
    parent_key: Mapped[str | None] = mapped_column(String(64), comment="父模块 key，NULL=顶层 Tab")
    display_name: Mapped[str] = mapped_column(String(128), nullable=False)
    icon: Mapped[str | None] = mapped_column(String(32))
    rule_kind: Mapped[str | None] = mapped_column(String(32), comment="关联业务规则类型")
    sort_order: Mapped[int] = mapped_column(Integer, default=0)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    config_schema: Mapped[dict | None] = mapped_column(JSONB, comment="JSON Schema 描述该模块需持久化的状态字段")
    schema_version: Mapped[int] = mapped_column(Integer, default=1, comment="跟踪 schema 演进版本")
    meta: Mapped[dict | None] = mapped_column(JSONB, comment="扩展元数据如默认每页条数")
    version: Mapped[int] = mapped_column(Integer, default=1, comment="乐观锁版本号")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    def __repr__(self):
        return f"<PageModuleRegistry {self.page_key}/{self.module_key}>"


class ModuleViewState(Base):
    """模块视图状态表 —— 按用户+模块维度持久化视图状态（激活 sheet、分页、筛选等）。"""
    __tablename__ = "module_view_state"
    __table_args__ = (
        UniqueConstraint("user_id", "page_key", "module_key", name="uq_mvs_user_page_module"),
        Index("ix_mvs_user_page", "user_id", "page_key"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id"), nullable=False
    )
    page_key: Mapped[str] = mapped_column(String(64), nullable=False)
    module_key: Mapped[str] = mapped_column(String(64), nullable=False)
    state_data: Mapped[dict] = mapped_column(JSONB, nullable=False, comment="序列化的视图状态 JSON")
    version: Mapped[int] = mapped_column(Integer, default=1, comment="乐观锁版本号")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    def __repr__(self):
        return f"<ModuleViewState user={self.user_id} {self.page_key}/{self.module_key} v{self.version}>"


class ModuleFormDraft(Base):
    """表单草稿表 —— 持久化未提交的表单草稿，支持跨会话恢复。"""
    __tablename__ = "module_form_draft"
    __table_args__ = (
        Index("uq_draft_new", "user_id", "page_key", "module_key", "draft_type", unique=True, postgresql_where=text("target_id IS NULL")),
        Index("uq_draft_edit", "user_id", "page_key", "module_key", "draft_type", "target_id", unique=True, postgresql_where=text("target_id IS NOT NULL")),
        Index("ix_mfd_user_page_module", "user_id", "page_key", "module_key"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id"), nullable=False
    )
    page_key: Mapped[str] = mapped_column(String(64), nullable=False)
    module_key: Mapped[str] = mapped_column(String(64), nullable=False)
    draft_type: Mapped[str] = mapped_column(String(32), nullable=False, comment="new_rule/edit_rule/import_config 等")
    target_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True, comment="编辑场景关联目标对象 ID，新增场景为 NULL"
    )
    draft_data: Mapped[dict] = mapped_column(JSONB, nullable=False, comment="序列化的表单数据 JSON")
    version: Mapped[int] = mapped_column(Integer, default=1, comment="乐观锁版本号")
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True, comment="过期时间，NULL=永不过期")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    def __repr__(self):
        return f"<ModuleFormDraft user={self.user_id} {self.module_key}/{self.draft_type}>"


class ConfigChangeLog(Base):
    """变更审计日志 —— 记录所有配置变更，用于审计与回溯。"""
    __tablename__ = "config_change_log"
    __table_args__ = (
        Index("ix_ccl_table_record", "table_name", "record_id"),
        Index("ix_ccl_created_at", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    table_name: Mapped[str] = mapped_column(String(64), nullable=False)
    record_id: Mapped[str] = mapped_column(String(36), nullable=False)
    action: Mapped[str] = mapped_column(String(16), nullable=False, comment="create/update/delete")
    change_type: Mapped[str] = mapped_column(String(16), default="explicit", comment="explicit(显式保存)/autosave(自动保存)")
    changed_fields: Mapped[dict | None] = mapped_column(JSONB, comment="仅记录变化字段 diff")
    old_value: Mapped[dict | None] = mapped_column(JSONB)
    new_value: Mapped[dict | None] = mapped_column(JSONB)
    operator_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id"), nullable=False
    )
    reason: Mapped[str | None] = mapped_column(String(256))
    version_before: Mapped[int | None] = mapped_column(Integer)
    revision_before: Mapped[int | None] = mapped_column(Integer)
    revision_after: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    def __repr__(self):
        return f"<ConfigChangeLog {self.table_name}/{self.record_id} action={self.action}>"


class TextAuditRule(Base):
    """通道 C（文字 AI 审核）规则条目 —— 维度规则 / 章节必备要求 / 禁用词。"""
    __tablename__ = "text_audit_rule"
    __table_args__ = (
        UniqueConstraint("rule_type", "code", "report_type", name="uq_text_audit_rule_type_code_report"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    rule_type: Mapped[str] = mapped_column(
        String(30), nullable=False, comment="dimension/section_requirement/banned_word"
    )
    code: Mapped[str] = mapped_column(String(50), nullable=False)
    name: Mapped[str] = mapped_column(String(200), nullable=False, comment="显示名")
    content: Mapped[str] = mapped_column(Text, nullable=False, comment="规则文本")
    default_severity: Mapped[str] = mapped_column(
        String(10), nullable=False, default="warning", server_default="warning", comment="danger/warning/info"
    )
    report_type: Mapped[str] = mapped_column(
        String(20), nullable=False, default="", server_default="", comment="''=全局默认，不用 NULL"
    )
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, server_default=text("true"))
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    version: Mapped[int] = mapped_column(Integer, default=1, server_default="1", comment="乐观锁版本号")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    def __repr__(self):
        return f"<TextAuditRule {self.rule_type}/{self.code}>"


class TextAuditPromptSegment(Base):
    """通道 C prompt 片段 —— 角色指令 / 交叉检查指令 / 维度附加说明。"""
    __tablename__ = "text_audit_prompt_segment"
    __table_args__ = (
        UniqueConstraint("segment_key", "dimension_code", "report_type", name="uq_text_audit_segment_key_dim_report"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    segment_key: Mapped[str] = mapped_column(
        String(50), nullable=False, comment="role_instruction/cross_check_instruction/dimension_extra"
    )
    dimension_code: Mapped[str] = mapped_column(
        String(50), nullable=False, default="", server_default="", comment="仅 dimension_extra 用；其他片段存 ''"
    )
    template_text: Mapped[str] = mapped_column(Text, nullable=False)
    report_type: Mapped[str] = mapped_column(
        String(20), nullable=False, default="", server_default="", comment="''=全局默认，不用 NULL"
    )
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, server_default=text("true"))
    version: Mapped[int] = mapped_column(Integer, default=1, server_default="1", comment="乐观锁版本号")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    def __repr__(self):
        return f"<TextAuditPromptSegment {self.segment_key}/{self.dimension_code}>"


class TextAuditConfig(Base):
    """通道 C 执行参数 KV。"""
    __tablename__ = "text_audit_config"
    __table_args__ = (
        UniqueConstraint("key", "report_type", name="uq_text_audit_config_key_report"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    key: Mapped[str] = mapped_column(String(50), nullable=False)
    value: Mapped[str] = mapped_column(Text, nullable=False)
    report_type: Mapped[str] = mapped_column(
        String(20), nullable=False, default="", server_default="", comment="''=全局默认，不用 NULL"
    )
    description: Mapped[str | None] = mapped_column(String(500))
    version: Mapped[int] = mapped_column(Integer, default=1, server_default="1", comment="乐观锁版本号")
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    def __repr__(self):
        return f"<TextAuditConfig {self.key}={self.value}>"


class Dictionary(Base):
    """字典表 —— 维护角色、数据权限范围等下拉选项的元数据。

    dict_type 取值：
      - 'role'         角色（code 须与 ROLE_HIERARCHY 中的 key 对齐）
      - 'data_scope'   数据权限范围
    """
    __tablename__ = "dictionary"
    __table_args__ = (
        UniqueConstraint("dict_type", "code", name="uq_dictionary_type_code"),
        Index("ix_dictionary_type_sort", "dict_type", "sort_order"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    dict_type: Mapped[str] = mapped_column(String(32), nullable=False, comment="字典类型：role/data_scope")
    code: Mapped[str] = mapped_column(String(64), nullable=False, comment="字典编码（存储值）")
    label: Mapped[str] = mapped_column(String(64), nullable=False, comment="字典标签（显示文本）")
    sort_order: Mapped[int] = mapped_column(Integer, default=0)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    def __repr__(self):
        return f"<Dictionary {self.dict_type}/{self.code}>"


# ============================================================================
# 独立规则业务表（迁移自 Excel，对应设计文档 §2）
# ============================================================================


class FundCategoryInfo(Base):
    """基金类别信息 — 来源 Excel sheet '基金类别信息'。"""
    __tablename__ = "fund_category_info"
    __table_args__ = (
        Index("ix_fund_cat_info_code", "fund_code"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    fund_code: Mapped[str] = mapped_column(String(10), nullable=False)
    fund_name: Mapped[str] = mapped_column(String(100), nullable=False)
    fund_type: Mapped[str | None] = mapped_column(String(50), comment="基金类型：混合型/债券型/货币型等")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    def __repr__(self):
        return f"<FundCategoryInfo {self.fund_code} {self.fund_name}>"


class FundTableInfo(Base):
    """基金表格信息 — 来源 Excel sheet '基金表格信息'。"""
    __tablename__ = "fund_table_info"
    __table_args__ = (
        Index("ix_fund_tbl_info_code", "fund_code"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    fund_code: Mapped[str] = mapped_column(String(10), nullable=False)
    report_type: Mapped[str] = mapped_column(String(10), nullable=False, comment="年报/中报/季报")
    collected_sheet_names: Mapped[str | None] = mapped_column(Text, comment="采集到的sheet名称，逗号分隔")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    def __repr__(self):
        return f"<FundTableInfo {self.fund_code} {self.report_type}>"


class ExtElementRule(Base):
    """表格要素提取规则 — 来源 Excel sheet '表格要素提取规则'。"""
    __tablename__ = "ext_element_rule"
    __table_args__ = (
        Index("ix_ext_elem_rule_type", "report_type"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    report_type: Mapped[str] = mapped_column(String(10), nullable=False, comment="年报/中报/季报/审计报告")
    table_name: Mapped[str] = mapped_column(String(100), nullable=False)
    total_cols: Mapped[str | None] = mapped_column(String(10), comment="总列数，X=动态")
    item_col: Mapped[str | None] = mapped_column(String(5), comment="项目所在列 A/B/C")
    data_start_col: Mapped[str | None] = mapped_column(String(5))
    item_start_row: Mapped[int | None] = mapped_column(Integer)
    column_names: Mapped[dict | None] = mapped_column(JSONB, comment="列名数组")
    split_col: Mapped[str | None] = mapped_column(String(5))
    split_keyword: Mapped[str | None] = mapped_column(String(50))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    def __repr__(self):
        return f"<ExtElementRule {self.report_type} {self.table_name}>"


class ExtNamingRule(Base):
    """表格命名规则（关键词）— 来源 Excel sheet '表格命名规则（关键词）'。"""
    __tablename__ = "ext_naming_rule"
    __table_args__ = (
        Index("ix_ext_naming_rule_type", "report_type"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    report_type: Mapped[str] = mapped_column(String(10), nullable=False)
    keywords: Mapped[dict | None] = mapped_column(JSONB, comment="关键词数组，原 & 分隔")
    table_names: Mapped[dict | None] = mapped_column(JSONB, comment="匹配表名数组 1~6")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    def __repr__(self):
        return f"<ExtNamingRule {self.report_type}>"


class ExtRule31(Base):
    """3.1 主要会计数据和财务指标提取规则 — 来源 Excel sheet 同名。"""
    __tablename__ = "ext_rule_31"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    share_count: Mapped[int] = mapped_column(Integer, nullable=False, comment="2.1 基金基本情况列数")
    column_names: Mapped[dict | None] = mapped_column(JSONB, comment="列名数组 1~21")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    def __repr__(self):
        return f"<ExtRule31 share_count={self.share_count}>"


class ExtAccountRule(Base):
    """账务数据提取规则 — 来源 Excel《账务数据提取规则表.xlsx》单 sheet。"""
    __tablename__ = "ext_account_rule"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    file_keyword: Mapped[str] = mapped_column(String(200), nullable=False, comment="文件名关键词，;分隔 AND")
    sheet_keyword: Mapped[str] = mapped_column(String(200), default="", server_default="")
    table_name: Mapped[str] = mapped_column(String(100), default="", server_default="")
    header_rows: Mapped[int] = mapped_column(Integer, default=1, server_default="1")
    project_col: Mapped[str] = mapped_column(String(5), default="A", server_default="A")
    data_start_col: Mapped[str] = mapped_column(String(5), default="B", server_default="B")
    col_count: Mapped[str] = mapped_column(String(10), default="X", server_default="X", comment="列数，X=动态")
    col_names: Mapped[dict | None] = mapped_column(JSONB, comment="列名数组 1~8")
    share_handling: Mapped[str] = mapped_column(String(20), default="无", server_default="无")
    fund_code_source: Mapped[str] = mapped_column(String(20), default="文件名", server_default="文件名")
    fund_code_regex: Mapped[str] = mapped_column(String(100), default=r"(\d{6})", server_default=r"(\d{6})")
    annual_table: Mapped[str] = mapped_column(String(100), default="", server_default="")
    mid_table: Mapped[str] = mapped_column(String(100), default="", server_default="")
    quarter_table: Mapped[str] = mapped_column(String(100), default="", server_default="")
    extract_mode: Mapped[str] = mapped_column(String(20), default="逐行", server_default="逐行", comment="逐行/汇总/汇总/N")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    def __repr__(self):
        return f"<ExtAccountRule {self.file_keyword} -> {self.table_name}>"


class ReconAuditDetail(Base):
    """钩稽规则审计明细 — 来源 Excel sheet '审计明细'（标准化公式，权威源）。"""
    __tablename__ = "recon_audit_detail"
    __table_args__ = (
        Index("ix_recon_audit_sheet", "rule_sheet"),
        UniqueConstraint("rule_sheet", "rule_no", name="uq_recon_audit_detail_sheet_no"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    rule_sheet: Mapped[str] = mapped_column(String(20), nullable=False, comment="当期勾稽/跨期勾稽")
    rule_no: Mapped[str] = mapped_column(String(20), nullable=False)
    standardized_formula: Mapped[str] = mapped_column(Text, nullable=False)
    raw_formula: Mapped[str | None] = mapped_column(Text)
    problem_type: Mapped[str | None] = mapped_column(String(50))
    severity: Mapped[str | None] = mapped_column(String(20))
    applicable_fund_types: Mapped[dict | None] = mapped_column(JSONB)
    excluded_fund_types: Mapped[dict | None] = mapped_column(JSONB)
    applicable_report_types: Mapped[dict | None] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    def __repr__(self):
        return f"<ReconAuditDetail {self.rule_sheet}:{self.rule_no}>"


class ReconCurrentRule(Base):
    """当期勾稽规则 — 来源 Excel sheet '当期勾稽'（原始规则 + 元数据）。"""
    __tablename__ = "recon_current_rule"
    __table_args__ = (
        UniqueConstraint("rule_no", name="uq_recon_current_rule_no"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    rule_no: Mapped[str] = mapped_column(String(20), nullable=False)
    formula: Mapped[str] = mapped_column(Text, nullable=False)
    skip_new_fund: Mapped[bool] = mapped_column(Boolean, default=False)
    skip_cross: Mapped[bool] = mapped_column(Boolean, default=False)
    applicable_fund_types: Mapped[dict | None] = mapped_column(JSONB)
    excluded_fund_types: Mapped[dict | None] = mapped_column(JSONB)
    applicable_fund_codes: Mapped[dict | None] = mapped_column(JSONB)
    excluded_fund_codes: Mapped[dict | None] = mapped_column(JSONB)
    applicable_report_types: Mapped[dict | None] = mapped_column(JSONB)
    remark: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    def __repr__(self):
        return f"<ReconCurrentRule {self.rule_no}>"


class ReconCrossRule(Base):
    """跨期勾稽规则 — 来源 Excel sheet '跨期勾稽'。"""
    __tablename__ = "recon_cross_rule"
    __table_args__ = (
        UniqueConstraint("rule_no", name="uq_recon_cross_rule_no"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    rule_no: Mapped[str] = mapped_column(String(20), nullable=False)
    formula: Mapped[str] = mapped_column(Text, nullable=False)
    skip_new_fund: Mapped[bool] = mapped_column(Boolean, default=False)
    skip_cross: Mapped[bool] = mapped_column(Boolean, default=False)
    applicable_fund_types: Mapped[dict | None] = mapped_column(JSONB)
    excluded_fund_types: Mapped[dict | None] = mapped_column(JSONB)
    applicable_fund_codes: Mapped[dict | None] = mapped_column(JSONB)
    excluded_fund_codes: Mapped[dict | None] = mapped_column(JSONB)
    applicable_report_types: Mapped[dict | None] = mapped_column(JSONB)
    remark: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    def __repr__(self):
        return f"<ReconCrossRule {self.rule_no}>"


class ReconAuditReportRule(Base):
    """审计报告勾稽规则 — 来源 Excel sheet '审计报告勾稽'。"""
    __tablename__ = "recon_audit_report_rule"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    rule_no: Mapped[str] = mapped_column(String(20), nullable=False)
    formula: Mapped[str] = mapped_column(Text, nullable=False)
    skip_new_fund: Mapped[bool] = mapped_column(Boolean, default=False)
    skip_cross: Mapped[bool] = mapped_column(Boolean, default=False)
    applicable_fund_types: Mapped[dict | None] = mapped_column(JSONB)
    excluded_fund_types: Mapped[dict | None] = mapped_column(JSONB)
    applicable_fund_codes: Mapped[dict | None] = mapped_column(JSONB)
    excluded_fund_codes: Mapped[dict | None] = mapped_column(JSONB)
    applicable_report_types: Mapped[dict | None] = mapped_column(JSONB)
    remark: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    def __repr__(self):
        return f"<ReconAuditReportRule {self.rule_no}>"


class ReconAccountingDataRule(Base):
    """账务数据勾稽规则 — 来源 Excel sheet '账务数据勾稽'。"""
    __tablename__ = "recon_accounting_data_rule"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    rule_no: Mapped[str] = mapped_column(String(20), nullable=False)
    formula: Mapped[str] = mapped_column(Text, nullable=False)
    skip_new_fund: Mapped[bool] = mapped_column(Boolean, default=False)
    skip_cross: Mapped[bool] = mapped_column(Boolean, default=False)
    applicable_fund_types: Mapped[dict | None] = mapped_column(JSONB)
    excluded_fund_types: Mapped[dict | None] = mapped_column(JSONB)
    applicable_fund_codes: Mapped[dict | None] = mapped_column(JSONB)
    excluded_fund_codes: Mapped[dict | None] = mapped_column(JSONB)
    applicable_report_types: Mapped[dict | None] = mapped_column(JSONB)
    remark: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    def __repr__(self):
        return f"<ReconAccountingDataRule {self.rule_no}>"


# ---------------------------------------------------------------------------
# Channel L 按需机器人技能：版本化技能存储 + 运行台账
# ---------------------------------------------------------------------------


class AuditSkill(Base):
    """审计技能主表 —— 一个可治理技能，跨版本身份稳定。"""
    __tablename__ = "audit_skill"
    __table_args__ = (
        CheckConstraint("mode IN ('filter', 'discover')", name="ck_audit_skill_mode"),
        CheckConstraint("status IN ('draft', 'published', 'archived')", name="ck_audit_skill_status"),
        # slug 格式 ^[a-z0-9-]+$ 由迁移 ck_audit_skill_slug_format 在 PG 强制（SQLite 无正则运算符）
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    slug: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    mode: Mapped[str] = mapped_column(String(16), nullable=False, comment="filter/discover，技能级固定")
    status: Mapped[str] = mapped_column(String(16), default="draft", comment="draft/published/archived")
    # 循环外键：audit_skill_version.skill_id → audit_skill.id；
    # use_alter=True 让 create_all/drop_all 用 ALTER 处理循环；teardown 清表需先 SET NULL（见 conftest 对 unified_rule 的处理）
    published_version_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("audit_skill_version.id", use_alter=True, name="fk_audit_skill_published_version")
    )
    created_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"))
    updated_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), onupdate=func.now())

    published_version = relationship("AuditSkillVersion", foreign_keys=[published_version_id])

    def __repr__(self):
        return f"<AuditSkill {self.slug} mode={self.mode} status={self.status}>"


class AuditSkillVersion(Base):
    """技能版本快照 —— 不可变；发布/回滚以版本为单位。"""
    __tablename__ = "audit_skill_version"
    __table_args__ = (
        UniqueConstraint("skill_id", "version", name="uq_audit_skill_version_skill_version"),
        CheckConstraint(
            "state IN ('draft', 'try', 'published', 'superseded', 'rolled_back')",
            name="ck_audit_skill_version_state",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    skill_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("audit_skill.id"), nullable=False
    )
    version: Mapped[int] = mapped_column(Integer, nullable=False)  # 每技能从 1 单调递增
    state: Mapped[str] = mapped_column(String(16), default="draft", comment="draft/try/published/superseded/rolled_back")
    title: Mapped[str] = mapped_column(String(128), nullable=False)
    system_prompt: Mapped[str] = mapped_column(Text, nullable=False)  # 可执行 system prompt（真相源）
    user_prompt_template: Mapped[str] = mapped_column(Text, nullable=False)  # 含占位符模板
    config: Mapped[dict] = mapped_column(JSONB, nullable=False)  # scope/llm/filter/discover 键
    changelog: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    skill = relationship("AuditSkill", foreign_keys=[skill_id])

    def __repr__(self):
        return f"<AuditSkillVersion {self.skill_id} v{self.version} state={self.state}>"


class AuditSkillRun(Base):
    """技能运行台账 —— 一次执行记录；skill_version_id 快照指针指向不可变版本。"""
    __tablename__ = "audit_skill_run"
    __table_args__ = (
        Index("ix_audit_skill_run_report_status", "report_id", "status"),
        Index("ix_audit_skill_run_created_at", text("created_at DESC")),
        Index("ix_audit_skill_run_skill_version", "skill_version_id"),
        Index("ix_audit_skill_run_skill_id", "skill_id"),
        CheckConstraint("trigger IN ('robot', 'api', 'pipeline')", name="ck_audit_skill_run_trigger"),
        CheckConstraint(
            "status IN ('queued', 'running', 'succeeded', 'partial', 'failed', 'cancelled')",
            name="ck_audit_skill_run_status",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )  # 对外 run_id
    skill_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("audit_skill.id"), nullable=False
    )
    skill_version_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("audit_skill_version.id"), nullable=False
    )
    report_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("report.id"), nullable=False
    )
    session_id: Mapped[str | None] = mapped_column(String)  # 机器人会话
    trigger: Mapped[str] = mapped_column(String(32), nullable=False, comment="robot/api/pipeline")
    status: Mapped[str] = mapped_column(String(16), default="queued", comment="queued/running/succeeded/partial/failed/cancelled")
    progress: Mapped[dict] = mapped_column(JSONB, nullable=False)  # {done, total, message}
    result_summary: Mapped[dict] = mapped_column(JSONB, nullable=False)  # filter 统计 / 新 issue ids / 错误摘要
    error_message: Mapped[str | None] = mapped_column(Text)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    worker_id: Mapped[str | None] = mapped_column(String(128))  # 当前执行 worker
    lease_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))  # worker 租约过期时间
    attempt_count: Mapped[int] = mapped_column(Integer, default=0)
    last_heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    def __repr__(self):
        return f"<AuditSkillRun {self.id} status={self.status}>"


# ============================================================
# 周期性基金报告数字员工 × HuaAnWork 集成（Phase 1a）
# ============================================================


class IntegrationApiKey(Base):
    """外部集成 API Key —— 仅存 SHA-256 哈希，明文只在创建响应中出现一次。"""
    __tablename__ = "integration_api_keys"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id"), nullable=False, index=True
    )
    name: Mapped[str] = mapped_column(String(80), nullable=False)
    key_prefix: Mapped[str] = mapped_column(String(16), nullable=False, index=True)
    key_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    scopes: Mapped[list[str]] = mapped_column(JSONB, nullable=False)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_used_ip: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    user = relationship("User", foreign_keys=[user_id])

    def __repr__(self):
        return f"<IntegrationApiKey {self.name} prefix={self.key_prefix}>"


# ============================================================
# 周期性基金报告数字员工 × HuaAnWork 集成（Phase 1b）
# ============================================================


class IntegrationUploadIdempotency(Base):
    """集成上传幂等身份 —— 只存身份与哈希，不存文件内容或 API Key。

    "正在执行" 由本表行上的 PG `FOR UPDATE NOWAIT` 行锁表示；
    `dispatch_state` 只有 pending/done 两态（不恢复持久化 scheduled）。
    """
    __tablename__ = "integration_upload_idempotency"
    __table_args__ = (
        UniqueConstraint("user_id", "idempotency_key", name="uq_integration_upload_user_key"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id"), nullable=False, index=True
    )
    idempotency_key: Mapped[str] = mapped_column(String(128), nullable=False)
    file_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    report_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("report.id"), nullable=False, unique=True
    )
    task_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("audit_session.id"), nullable=False, unique=True
    )
    dispatch_state: Mapped[str] = mapped_column(String(16), nullable=False, default="pending")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )

    def __repr__(self):
        return f"<IntegrationUploadIdempotency key={self.idempotency_key} state={self.dispatch_state}>"

