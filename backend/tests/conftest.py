"""
测试公共 fixtures
- SQLite 内存数据库（单实例，共享连接）
- 每个测试用事务回滚隔离
- 自动 mock 认证用户（admin 角色）
"""

import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, text
from sqlalchemy.orm import sessionmaker, Session

from app.core.database import Base, get_db
from app.core.security import get_current_user
from app.models.models import (
    User, Fund, Report, AuditIssue, Rule, AuditSession, IntegrationApiKey,
)
from app.main import app

from sqlalchemy.pool import StaticPool

# 让 SQLite 能处理 JSONB 和 UUID 类型
from sqlalchemy.dialects import sqlite
from sqlalchemy.types import TypeDecorator, CHAR
import uuid as _uuid_mod

sqlite.base.SQLiteTypeCompiler.visit_JSONB = sqlite.base.SQLiteTypeCompiler.visit_JSON

# Ensure backend/src/fund_extractor is first on sys.path (before any legacy copies)
from app.services.ufa.fund_extractor_bridge import ensure_fund_extractor_path
ensure_fund_extractor_path()


class UUIDForSQLite(TypeDecorator):
    """跨数据库 UUID 适配器：SQLite 存为 CHAR(36) 字符串"""
    impl = CHAR(36)
    cache_ok = True

    def process_bind_param(self, value, dialect):
        if value is not None:
            if isinstance(value, _uuid_mod.UUID):
                return str(value)
            return str(value)
        return value

    def process_result_value(self, value, dialect):
        if value is not None:
            if not isinstance(value, _uuid_mod.UUID):
                return _uuid_mod.UUID(value)
        return value


def _patch_uuid_columns():
    """将所有模型表中的 PostgreSQL UUID 列替换为 SQLite 兼容的 CHAR(36) 类型"""
    from sqlalchemy.dialects.postgresql import UUID as PG_UUID
    for table in Base.metadata.tables.values():
        for column in table.columns:
            if isinstance(column.type, PG_UUID):
                column.type = UUIDForSQLite()


_patch_uuid_columns()

# 单一测试引擎（StaticPool 确保所有连接共享同一个内存数据库）
_test_engine = create_engine(
    "sqlite://",
    connect_args={"check_same_thread": False},
    poolclass=StaticPool,
)


@event.listens_for(_test_engine, "connect")
def _set_pragma(dbapi_conn, _):
    cursor = dbapi_conn.cursor()
    cursor.execute("PRAGMA foreign_keys=ON")
    cursor.close()


# 模块加载时建表（只建一次）
Base.metadata.create_all(bind=_test_engine)

_TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=_test_engine)


# ---- Mock 用户 ----

def _make_test_user(role: str = "admin"):
    return SimpleNamespace(
        id=uuid.uuid4(),
        username="testuser",
        display_name="测试用户",
        role=role,
        is_active=True,
    )


# ---- Fixtures ----

@pytest.fixture(autouse=True)
def _clean_tables():
    """每个测试后清空所有表数据（保留表结构）"""
    yield
    with _test_engine.connect() as conn:
        # 先 SET NULL 循环外键引用（unified_rule.current_version_id ↔ rule_version.rule_id、
        # audit_skill.published_version_id ↔ audit_skill_version.skill_id），
        # 避免 SQLite PRAGMA foreign_keys=ON 下 DELETE 互引用数据失败
        conn.execute(text("UPDATE unified_rule SET current_version_id = NULL"))
        conn.execute(text("UPDATE audit_skill SET published_version_id = NULL"))
        for table in reversed(Base.metadata.sorted_tables):
            conn.execute(table.delete())
        conn.commit()


@pytest.fixture(autouse=True)
def _reset_report_execution_state():
    """报告级租约/单飞注册表是进程内状态，必须逐用例隔离，避免跨用例假 REPORT_BUSY。"""
    import asyncio
    from app.services import integration_idempotency

    integration_idempotency._PIPELINE_SLOT_SEMAPHORE = asyncio.Semaphore(3)
    integration_idempotency._IN_FLIGHT_IDEMPOTENT_REPORTS.clear()
    integration_idempotency._REPORT_LEASES.clear()
    yield
    integration_idempotency._PIPELINE_SLOT_SEMAPHORE = asyncio.Semaphore(3)
    integration_idempotency._IN_FLIGHT_IDEMPOTENT_REPORTS.clear()
    integration_idempotency._REPORT_LEASES.clear()


@pytest.fixture()
def db():
    """数据库会话"""
    session = _TestingSessionLocal()
    try:
        yield session
    finally:
        session.close()


@pytest.fixture()
def client(db: Session):
    """带有依赖覆盖的 TestClient（admin 角色，用户已入库）"""
    # 种入真实用户记录，确保 FK 约束满足
    real_user = seed_user(db, username="admin_test", role="admin")

    def _override_get_db():
        try:
            yield db
        finally:
            pass

    mock_user = SimpleNamespace(
        id=real_user.id,
        username=real_user.username,
        display_name=real_user.display_name,
        role=real_user.role,
        is_active=True,
        allowed_fund_codes=getattr(real_user, "allowed_fund_codes", None),
    )
    app.dependency_overrides[get_db] = _override_get_db
    app.dependency_overrides[get_current_user] = lambda: mock_user
    with TestClient(app, raise_server_exceptions=True) as c:
        yield c
    app.dependency_overrides.clear()


@pytest.fixture()
def reviewer_client(db: Session):
    """以 reviewer 角色访问的 TestClient（用户已入库）"""
    real_user = seed_user(db, username="reviewer_test", role="reviewer")

    def _override_get_db():
        try:
            yield db
        finally:
            pass

    mock_user = SimpleNamespace(
        id=real_user.id,
        username=real_user.username,
        display_name=real_user.display_name,
        role=real_user.role,
        is_active=True,
        allowed_fund_codes=getattr(real_user, "allowed_fund_codes", None),
    )
    app.dependency_overrides[get_db] = _override_get_db
    app.dependency_overrides[get_current_user] = lambda: mock_user
    with TestClient(app, raise_server_exceptions=True) as c:
        yield c
    app.dependency_overrides.clear()


@pytest.fixture()
def auditor_client(db: Session):
    """以 auditor 角色访问的 TestClient（用户已入库）"""
    real_user = seed_user(db, username="auditor_test", role="auditor")

    def _override_get_db():
        try:
            yield db
        finally:
            pass

    mock_user = SimpleNamespace(
        id=real_user.id,
        username=real_user.username,
        display_name=real_user.display_name,
        role=real_user.role,
        is_active=True,
        allowed_fund_codes=getattr(real_user, "allowed_fund_codes", None),
    )
    app.dependency_overrides[get_db] = _override_get_db
    app.dependency_overrides[get_current_user] = lambda: mock_user
    with TestClient(app, raise_server_exceptions=True) as c:
        yield c
    app.dependency_overrides.clear()


@pytest.fixture()
def rule_admin_client(db: Session):
    """以 rule_admin 角色访问的 TestClient（用户已入库）"""
    real_user = seed_user(db, username="rule_admin_test", role="rule_admin")

    def _override_get_db():
        try:
            yield db
        finally:
            pass

    mock_user = SimpleNamespace(
        id=real_user.id,
        username=real_user.username,
        display_name=real_user.display_name,
        role=real_user.role,
        is_active=True,
        allowed_fund_codes=getattr(real_user, "allowed_fund_codes", None),
    )
    app.dependency_overrides[get_db] = _override_get_db
    app.dependency_overrides[get_current_user] = lambda: mock_user
    with TestClient(app, raise_server_exceptions=True) as c:
        yield c
    app.dependency_overrides.clear()


@pytest.fixture()
def unauthenticated_client(db: Session):
    """不带认证的 TestClient（仅覆盖 DB）"""
    def _override_get_db():
        try:
            yield db
        finally:
            pass

    app.dependency_overrides[get_db] = _override_get_db
    app.dependency_overrides.pop(get_current_user, None)
    with TestClient(app, raise_server_exceptions=True) as c:
        yield c
    app.dependency_overrides.clear()


# ---- 集成网关测试客户端（真实 get_integration_user / get_current_user 链路）----


@dataclass
class IntegrationTestClient:
    client: TestClient
    db: Session
    user: User
    api_key: IntegrationApiKey
    raw_key: str

    def request(self, method: str, url: str, **kwargs):
        headers = dict(kwargs.pop("headers", {}))
        headers.setdefault("Authorization", f"Bearer {self.raw_key}")
        return self.client.request(method, url, headers=headers, **kwargs)

    def get(self, url: str, **kwargs):
        return self.request("GET", url, **kwargs)

    def post(self, url: str, **kwargs):
        return self.request("POST", url, **kwargs)


@pytest.fixture
def api_key_client(db, unauthenticated_client, monkeypatch):
    from app.services.api_key_service import ALL_SCOPES, generate_api_key, limiter

    # 只屏蔽鉴权自己的限流副作用；不得全局替换 get_redis，避免掩盖任务/幂等降级路径。
    monkeypatch.setattr(limiter, "hit", lambda *args, **kwargs: None)
    user = seed_user(db, username="integration-admin", role="admin", allowed_fund_codes=None)
    raw_key, prefix, digest = generate_api_key()
    api_key = IntegrationApiKey(
        user_id=user.id, name="集成测试", key_prefix=prefix, key_hash=digest,
        scopes=sorted(ALL_SCOPES), created_by=user.id,
    )
    db.add(api_key)
    db.commit()
    db.refresh(api_key)
    return IntegrationTestClient(unauthenticated_client, db, user, api_key, raw_key)


@pytest.fixture
def read_only_key(db, api_key_client):
    from app.services.api_key_service import generate_api_key

    raw_key, prefix, digest = generate_api_key()
    ro_key = IntegrationApiKey(
        user_id=api_key_client.user.id,
        name="只读集成测试",
        key_prefix=prefix,
        key_hash=digest,
        scopes=["reports:read"],
        created_by=api_key_client.user.id,
    )
    db.add(ro_key)
    db.commit()
    return raw_key


# ---- Seed Helpers ----

def seed_user(
    db: Session,
    username: str = "auditor1",
    role: str = "auditor",
    allowed_fund_codes=None,
) -> User:
    from app.core.security import get_password_hash
    user = User(
        id=uuid.uuid4(),
        username=username,
        display_name=f"用户_{username}",
        role=role,
        password_hash=get_password_hash("Test1234!"),
        is_active=True,
        allowed_fund_codes=allowed_fund_codes,
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


def seed_fund(db: Session, code: str = "040008", name: str = "华安策略优选混合") -> Fund:
    fund = Fund(
        id=uuid.uuid4(),
        code=code,
        name=name,
        type="混合型",
    )
    db.add(fund)
    db.commit()
    db.refresh(fund)
    return fund


def seed_report(
    db: Session,
    fund: Fund,
    status: str = "待审核",
    report_type: str = "季报",
) -> Report:
    from datetime import date
    report = Report(
        id=uuid.uuid4(),
        fund_id=fund.id,
        report_type=report_type,
        period_end=date(2026, 3, 31),
        status=status,
    )
    db.add(report)
    db.commit()
    db.refresh(report)
    return report


def seed_issue(
    db: Session,
    report: Report,
    severity: str = "warning",
    status: str = "待处理",
    title: str = "测试问题",
    issue_source: str | None = None,
    element_type: str | None = None,
    rule_id=None,
    description: str = "测试描述",
    diff_value: str | None = None,
    ai_suggestion: str | None = None,
    unified_rule_id=None,
    rule_version_id=None,
) -> AuditIssue:
    issue = AuditIssue(
        id=uuid.uuid4(),
        report_id=report.id,
        severity=severity,
        section="§1",
        section_title="测试章节",
        title=title,
        description=description,
        diff_value=diff_value,
        ai_suggestion=ai_suggestion,
        status=status,
        issue_source=issue_source,
        element_type=element_type,
        rule_id=rule_id,
        unified_rule_id=unified_rule_id,
        rule_version_id=rule_version_id,
    )
    db.add(issue)
    db.commit()
    db.refresh(issue)
    return issue


def seed_rule(
    db: Session,
    code: str = "R-TEST01",
    name: str = "测试规则",
    category: str = "净值校验",
) -> Rule:
    rule = Rule(
        id=uuid.uuid4(),
        category=category,
        code=code,
        name=name,
        enabled=True,
    )
    db.add(rule)
    db.commit()
    db.refresh(rule)
    return rule


def seed_audit_session(
    db: Session,
    report: Report,
    operator: User,
    completed_at: datetime | None = None,
    started_at: datetime | None = None,
) -> AuditSession:
    session = AuditSession(
        id=uuid.uuid4(),
        report_id=report.id,
        operator=operator.id,
        started_at=started_at or datetime.now(timezone.utc),
        completed_at=completed_at,
    )
    db.add(session)
    db.commit()
    db.refresh(session)
    return session
