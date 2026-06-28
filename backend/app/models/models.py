"""ORM 模型 —— 与设计文档 §8 数据库核心表结构对应"""

import uuid
from datetime import date, datetime

from sqlalchemy import (
    Boolean,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    func,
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
    highlight_pos: Mapped[dict | None] = mapped_column(JSONB)
    diff_value: Mapped[str | None] = mapped_column(Text)
    ai_suggestion: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(20), default="待处理")
    handler: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id")
    )
    handled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # ---- 新增字段（吸收自 Kimi）----
    issue_source: Mapped[str | None] = mapped_column(String(20))  # rule / data_validator / ai_audit / manual
    element_type: Mapped[str | None] = mapped_column(String(20))  # data / text / mixed
    task_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("audit_task.id")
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
