# Delivery Checklist Remediation Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 按 `deliverables/code-review-checklist-2026-07-20.md` 清零阻断项并收敛严重项，使交付结论可从「不通过」提升为「有条件通过（附整改证明）」。

**Architecture:** 分两波交付。Wave A（本计划 Task 1–5）落地对象级数据权限、审核问题幂等落库、失败回滚可观测、预览去 JWT-in-URL。Wave B（Task 6–8）锁定后端依赖、补第三方 NOTICE、同步文档与 checklist 销号。P2（TraceId / 熔断 / Prometheus 告警 / Session 异步化）独立成后续计划，避免一次改造过大。

**Tech Stack:** Python 3.12、FastAPI、SQLAlchemy 2、Alembic、pytest、Vue 3、Vitest、JWT (python-jose)。

## Global Constraints

- 权威评审文档：`deliverables/code-review-checklist-2026-07-20.md`（以该文销号栏为准）；乐观稿 `deliverables/code_review_report.md` 不得覆盖 checklist 结论。
- 仓库根：`/Users/amonmiao/Desktop/数字员工`；后端命令均在 `backend/` 下执行。
- 测试库：`backend/tests/conftest.py` 使用 SQLite in-memory（**不依赖**本机 PostgreSQL）。
- 数据权限语义（本计划锁定，禁止临时改口径）：
  - `admin` / `rule_admin` / `reviewer` → 不受基金限制（全量可见）。
  - `auditor` / `fund_accountant` → 仅可见 `User.allowed_fund_codes` 中的基金；`NULL` 与 `[]` 均视为**无可见基金**（deny-by-default）。
  - 迁移对存量非特权用户一次性 backfill「当前 `fund` 表全部 code」，保证演示环境不立刻全空；之后由管理员收紧。
- 审核落库：`force_rerun=True` → 整表替换该报告 issues；`force_rerun=False` → **差异合并**（保留已处理状态，新增/更新/标记已消除），禁止静默累加重复行。
- 提交风格：`feat(security): ...` / `fix(audit): ...` / `chore(deps): ...` / `docs(deliverables): ...`；未要求则不主动 push。
- 不修改 `backend/.env`；不引入 GPL/AGPL 新依赖。
- 每 Task 结束必须跑该 Task 指定的 pytest（或 vitest）子集，期望全绿。

## Scope Split（为何不是一份超级计划）

| 波次 | 覆盖 checklist | 本计划？ |
|------|----------------|----------|
| Wave A | 阻断 IDOR；严重：幂等、回滚吞异常、JWT-in-URL | ✅ Task 1–5 |
| Wave B | 严重：依赖锁定、交付包/License、文档漂移、问题销号 | ✅ Task 6–8 |
| Wave C | 严重/一般：同步 Session、LLM 连接池、TraceId、熔断、监控告警 | ❌ 另开 `YYYY-MM-DD-delivery-observability-async.md` |

## File Map

| 文件 | 职责 |
|------|------|
| `backend/app/core/data_access.py` | 基金可见性判断、`require_report_access`、列表过滤 |
| `backend/app/models/models.py` | `User.allowed_fund_codes`；`RobotChatMessage.user_id` |
| `backend/alembic/versions/*_data_access_and_robot_owner.py` | DDL + backfill |
| `backend/app/routers/reports.py` | 列表过滤 + 单资源门禁 |
| `backend/app/routers/issues.py` | issue 按 report.fund 门禁 |
| `backend/app/routers/robot.py` | 写消息带 user_id；history 按 user 过滤 |
| `backend/app/services/result_aggregator.py` | 新增 `persist_pipeline_issues`（按 report_id） |
| `backend/app/services/audit_pipeline.py` | Stage 4 改走 persist；回滚打日志 |
| `backend/app/routers/issue_library.py` / `templates.py` | 预览改 Bearer，去掉 `?t=` 主路径 |
| `frontend/src/api/issueLibrary.ts` / `reportTemplate.ts` | blob URL 预览，不再拼 access_token |
| `backend/requirements-lock.txt` | 可复现安装锁 |
| `NOTICE` | 第三方协议清单 |
| `deliverables/code-review-checklist-2026-07-20.md` | 销号栏更新 |
| `deliverables/code_review_report.md` | 文首作废声明 |

## 依赖顺序

```
Task 1 → Task 2 → Task 3
Task 1 → Task 4（可与 Task 2/3 并行，但建议 Task 2 后）
Task 5（可与 Task 4 并行）
Task 6 → Task 7 → Task 8
```

---

### Task 1: 数据权限核心 + 迁移 + 单测

**Files:**
- Create: `backend/app/core/data_access.py`
- Modify: `backend/app/models/models.py`（`User` 增加 `allowed_fund_codes`；`RobotChatMessage` 增加 `user_id`）
- Create: `backend/alembic/versions/<rev>_user_fund_scope_and_robot_owner.py`（用 `alembic revision` 生成后填内容）
- Modify: `backend/app/seed.py`（种子用户写入合理 allowlist）
- Modify: `backend/tests/conftest.py`（`seed_user` 支持 `allowed_fund_codes`；`mock_user` 透传该字段）
- Create: `backend/tests/test_data_access.py`

**Interfaces:**
- Produces:
  - `UNRESTRICTED_ROLES: frozenset[str]`
  - `def is_unrestricted(user: User) -> bool`
  - `def allowed_fund_codes_for(user: User) -> list[str] | None`  # `None` = unrestricted
  - `def filter_reports_query(query, user: User)`  # SQLAlchemy Query 追加 join/filter
  - `def require_report_access(db: Session, user: User, report_id: str | uuid.UUID) -> Report`  # 403/404
  - `def require_fund_code_access(user: User, fund_code: str) -> None`
- Consumes: `User.role`, `User.allowed_fund_codes`, `Report.fund_id` → `Fund.code`

- [ ] **Step 1: Write the failing tests**

创建 `backend/tests/test_data_access.py`：

```python
import uuid
from datetime import date

import pytest
from fastapi import HTTPException

from app.core.data_access import (
    allowed_fund_codes_for,
    is_unrestricted,
    require_report_access,
)
from app.models.models import Fund, Report, User
from tests.conftest import seed_user


def _seed_fund_report(db, code="000072"):
    fund = Fund(id=uuid.uuid4(), code=code, name=f"基金{code}")
    db.add(fund)
    db.flush()
    report = Report(
        id=uuid.uuid4(),
        fund_id=fund.id,
        report_type="年报",
        period_end=date(2025, 12, 31),
        status="待审核",
    )
    db.add(report)
    db.commit()
    return fund, report


def test_admin_is_unrestricted(db):
    admin = seed_user(db, username="da_admin", role="admin", allowed_fund_codes=[])
    assert is_unrestricted(admin) is True
    assert allowed_fund_codes_for(admin) is None


def test_auditor_empty_allowlist_denies(db):
    auditor = seed_user(db, username="da_aud0", role="auditor", allowed_fund_codes=[])
    assert is_unrestricted(auditor) is False
    assert allowed_fund_codes_for(auditor) == []
    _, report = _seed_fund_report(db, "000072")
    with pytest.raises(HTTPException) as ei:
        require_report_access(db, auditor, report.id)
    assert ei.value.status_code == 403


def test_auditor_allowlist_permits_matching_fund(db):
    auditor = seed_user(
        db, username="da_aud1", role="auditor", allowed_fund_codes=["000072"]
    )
    _, report = _seed_fund_report(db, "000072")
    got = require_report_access(db, auditor, report.id)
    assert got.id == report.id


def test_auditor_allowlist_rejects_other_fund(db):
    auditor = seed_user(
        db, username="da_aud2", role="auditor", allowed_fund_codes=["000001"]
    )
    _, report = _seed_fund_report(db, "000072")
    with pytest.raises(HTTPException) as ei:
        require_report_access(db, auditor, report.id)
    assert ei.value.status_code == 403


def test_missing_report_is_404_not_403(db):
    auditor = seed_user(
        db, username="da_aud3", role="auditor", allowed_fund_codes=["000072"]
    )
    with pytest.raises(HTTPException) as ei:
        require_report_access(db, auditor, uuid.uuid4())
    assert ei.value.status_code == 404
```

- [ ] **Step 2: Run tests — expect FAIL**

Run: `cd backend && pytest tests/test_data_access.py -v`
Expected: FAIL（`ModuleNotFoundError: app.core.data_access` 或 import 失败）

- [ ] **Step 3: Implement model fields**

在 `User`（`models.py`）`is_active` 后增加：

```python
allowed_fund_codes: Mapped[list | None] = mapped_column(JSONB, nullable=True)
```

在 `RobotChatMessage` 增加：

```python
user_id: Mapped[uuid.UUID | None] = mapped_column(
    UUID(as_uuid=True), ForeignKey("users.id"), nullable=True, index=True
)
```

- [ ] **Step 4: Implement `data_access.py`**

```python
"""对象级数据权限：按基金代码限制 auditor / fund_accountant 可见范围。"""

from __future__ import annotations

import uuid
from typing import TYPE_CHECKING

from fastapi import HTTPException, status
from sqlalchemy.orm import Session, joinedload

from ..models.models import Fund, Report, User

if TYPE_CHECKING:
    from sqlalchemy.orm import Query

UNRESTRICTED_ROLES = frozenset({"admin", "rule_admin", "reviewer"})


def is_unrestricted(user: User) -> bool:
    return (user.role or "") in UNRESTRICTED_ROLES


def allowed_fund_codes_for(user: User) -> list[str] | None:
    """None = unrestricted；list（可空）= 显式白名单。"""
    if is_unrestricted(user):
        return None
    codes = getattr(user, "allowed_fund_codes", None)
    if codes is None:
        return []
    return [str(c) for c in codes]


def filter_reports_query(query: "Query", user: User):
    codes = allowed_fund_codes_for(user)
    if codes is None:
        return query
    if not codes:
        return query.filter(False)
    return query.join(Fund, Report.fund_id == Fund.id).filter(Fund.code.in_(codes))


def require_report_access(
    db: Session, user: User, report_id: str | uuid.UUID
) -> Report:
    try:
        rid = report_id if isinstance(report_id, uuid.UUID) else uuid.UUID(str(report_id))
    except ValueError:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "REPORT_NOT_FOUND", "message": "报告不存在"},
        )
    report = (
        db.query(Report)
        .options(joinedload(Report.fund))
        .filter(Report.id == rid)
        .first()
    )
    if report is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "REPORT_NOT_FOUND", "message": "报告不存在"},
        )
    codes = allowed_fund_codes_for(user)
    if codes is None:
        return report
    fund_code = report.fund.code if report.fund else None
    if not fund_code or fund_code not in codes:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"code": "FORBIDDEN_FUND", "message": "无权访问该基金报告"},
        )
    return report


def require_fund_code_access(user: User, fund_code: str) -> None:
    codes = allowed_fund_codes_for(user)
    if codes is None:
        return
    if fund_code not in codes:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"code": "FORBIDDEN_FUND", "message": "无权访问该基金"},
        )
```

- [ ] **Step 5: Alembic migration**

Run: `cd backend && alembic revision -m "user_fund_scope_and_robot_owner"`

在生成的 `upgrade()` 中写入（表名/列名与模型一致）：

```python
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
```

注意：SQLite 测试不跑 Alembic；ORM 列存在即可。PostgreSQL 开发库需 `alembic upgrade head`。

- [ ] **Step 6: Update `seed_user` / seed**

`conftest.seed_user` 增加参数 `allowed_fund_codes=None`，构造 `User(..., allowed_fund_codes=allowed_fund_codes)`。  
`mock_user` SimpleNamespace 增加 `allowed_fund_codes=getattr(real_user, "allowed_fund_codes", None)`。  
`seed.py` 中非特权用户显式写入当前种子基金 code 列表。

- [ ] **Step 7: Run tests — expect PASS**

Run: `cd backend && pytest tests/test_data_access.py -v`
Expected: 全部 PASS

- [ ] **Step 8: Commit**

```bash
git add backend/app/core/data_access.py backend/app/models/models.py \
  backend/alembic/versions/*user_fund_scope* backend/tests/test_data_access.py \
  backend/tests/conftest.py backend/app/seed.py
git commit -m "$(cat <<'EOF'
feat(security): add fund-scoped data access for auditors

EOF
)"
```

---

### Task 2: 报告 / Issue API 挂载对象级门禁

**Files:**
- Modify: `backend/app/routers/reports.py`
- Modify: `backend/app/routers/issues.py`（按 issue → report → fund 校验）
- Create: `backend/tests/test_report_data_access_api.py`

**Interfaces:**
- Consumes: `filter_reports_query`, `require_report_access`
- Produces: 受限用户跨基金 `GET /api/reports/{id}` → 403；列表不含不可见基金

- [ ] **Step 1: Write the failing API test**

```python
import uuid
from datetime import date

from app.core.security import get_current_user
from app.main import app
from app.models.models import Fund, Report
from fastapi.testclient import TestClient
from tests.conftest import seed_user


def test_auditor_cannot_get_foreign_report(db):
    fund_ok = Fund(id=uuid.uuid4(), code="100001", name="可见")
    fund_no = Fund(id=uuid.uuid4(), code="100002", name="不可见")
    db.add_all([fund_ok, fund_no])
    db.flush()
    r_no = Report(
        id=uuid.uuid4(),
        fund_id=fund_no.id,
        report_type="年报",
        period_end=date(2025, 12, 31),
        status="待审核",
    )
    db.add(r_no)
    user = seed_user(
        db, username="api_aud", role="auditor", allowed_fund_codes=["100001"]
    )
    db.commit()

    def _db():
        yield db

    mock = type("U", (), {
        "id": user.id,
        "username": user.username,
        "display_name": user.display_name,
        "role": user.role,
        "is_active": True,
        "allowed_fund_codes": user.allowed_fund_codes,
    })()
    app.dependency_overrides.clear()
    from app.core.database import get_db
    app.dependency_overrides[get_db] = _db
    app.dependency_overrides[get_current_user] = lambda: mock
    with TestClient(app) as c:
        res = c.get(f"/api/reports/{r_no.id}")
    app.dependency_overrides.clear()
    assert res.status_code == 403
```

- [ ] **Step 2: Run — expect FAIL**（当前多为 200）

Run: `cd backend && pytest tests/test_report_data_access_api.py -v`

- [ ] **Step 3: Wire `reports.py`**

在文件顶部 import：

```python
from ..core.data_access import filter_reports_query, require_report_access
```

`list_reports`：在构造 `query = db.query(Report)...` 之后包一层：

```python
query = filter_reports_query(query, current_user)
```

对 `get_report` / `get_report_content` / `get_report_issues` / `get_report_ufa_summary` / `download_report_file` / `extracted-data` / `audit` / `extract` / `submit-review`：在取 report 后改为：

```python
r = require_report_access(db, current_user, report_id)
```

（删除仅 `db.query(Report).filter(...).first()` + 404 的重复逻辑，统一走 helper。）

导出类接口若按全表扫报告，同样套 `filter_reports_query`。

- [ ] **Step 4: Wire `issues.py`**

对按 `issue_id` 读写的端点：load issue → `require_report_access(db, current_user, issue.report_id)`。

- [ ] **Step 5: Run — expect PASS**

Run: `cd backend && pytest tests/test_report_data_access_api.py tests/test_data_access.py -v`

- [ ] **Step 6: Commit**

```bash
git add backend/app/routers/reports.py backend/app/routers/issues.py \
  backend/tests/test_report_data_access_api.py
git commit -m "$(cat <<'EOF'
feat(security): enforce fund scope on report and issue APIs

EOF
)"
```

---

### Task 3: Robot 会话归属（防聊天 IDOR）

**Files:**
- Modify: `backend/app/routers/robot.py`
- Create: `backend/tests/test_robot_history_authz.py`

**Interfaces:**
- Consumes: `RobotChatMessage.user_id`（Task 1）
- Produces: `GET /robot/history/{session_id}` 仅返回 `user_id == current_user.id` 的消息；写消息时写入 `user_id`

- [ ] **Step 1: Write failing test**

```python
import uuid
from types import SimpleNamespace

from app.core.database import get_db
from app.core.security import get_current_user
from app.main import app
from app.models.models import RobotChatMessage
from fastapi.testclient import TestClient
from tests.conftest import seed_user


def test_history_hides_other_users_session(db):
    owner = seed_user(db, username="rob_owner", role="auditor", allowed_fund_codes=["000072"])
    other = seed_user(db, username="rob_other", role="auditor", allowed_fund_codes=["000072"])
    sid = uuid.uuid4()
    db.add(RobotChatMessage(
        id=uuid.uuid4(), session_id=sid, role="user",
        content="secret", user_id=owner.id,
    ))
    db.commit()

    def _db():
        yield db

    mock = SimpleNamespace(
        id=other.id, username=other.username, display_name=other.display_name,
        role=other.role, is_active=True, allowed_fund_codes=other.allowed_fund_codes,
    )
    app.dependency_overrides[get_db] = _db
    app.dependency_overrides[get_current_user] = lambda: mock
    with TestClient(app) as c:
        res = c.get(f"/api/robot/history/{sid}")
    app.dependency_overrides.clear()
    assert res.status_code == 200
    assert res.json().get("messages") == [] or res.json().get("items") == []
```

（断言字段名与 `robot.py` 实际响应键一致：当前为 `"messages"` 则用 messages；若为空列表键不同，按实现改断言。）

- [ ] **Step 2: Run — expect FAIL**（能读到 secret）

- [ ] **Step 3: Patch `robot.py`**

保存消息处增加 `user_id=current_user.id`。  
`GET /robot/history/{session_id}`：

```python
rows = (
    db.query(RobotChatMessage)
    .filter(
        RobotChatMessage.session_id == session_id,
        RobotChatMessage.user_id == current_user.id,
    )
    .order_by(RobotChatMessage.created_at.asc())
    .all()
)
```

历史 `user_id IS NULL` 的旧消息对谁都不可见（可接受；或仅 admin 可见——本计划选不可见）。

- [ ] **Step 4: Run — expect PASS**

Run: `cd backend && pytest tests/test_robot_history_authz.py -v`

- [ ] **Step 5: Commit**

```bash
git add backend/app/routers/robot.py backend/tests/test_robot_history_authz.py
git commit -m "$(cat <<'EOF'
feat(security): bind robot chat history to current user

EOF
)"
```

---

### Task 4: 审核问题幂等落库 + 回滚可观测

**Files:**
- Modify: `backend/app/services/result_aggregator.py`（新增 `persist_pipeline_issues`）
- Modify: `backend/app/services/audit_pipeline.py`（Stage 4 调用；`_rollback_report_status` 打日志）
- Create: `backend/tests/test_persist_pipeline_issues.py`
- Modify: `AGENTS.md`（端到端数据流中「差异合并」描述与实现对齐）

**Interfaces:**
- Produces:

```python
def persist_pipeline_issues(
    db: Session,
    report_id: str | uuid.UUID,
    issues: list[dict],
    *,
    mode: Literal["diff", "replace"] = "diff",
) -> int:
    """返回写入/保留的 issue 条数（diff 模式下含更新后仍存在的条数）。"""
```

- `issues` 字典键：`severity`, `section`, `section_title`, `title`, `description`, `rule_id`, `highlight_pos`, `diff_value`, `ai_suggestion`, `issue_source`, `element_type`
- 合并键：`(section or "", title, severity, description or "")`（与现有 `merge_issues_to_task` 一致）
- `mode="replace"`：先 `delete` 该 `report_id` 全部 `AuditIssue`，再 insert
- `mode="diff"`：命中则更新可变字段且**不重置** `status`/`handler`；未命中 insert `待处理`；旧有 `待处理` 且不在新集合 → `已消除`

- [ ] **Step 1: Write failing unit tests**

```python
import uuid
from datetime import date

from app.models.models import AuditIssue, Fund, Report
from app.services.result_aggregator import persist_pipeline_issues


def _report(db):
    fund = Fund(id=uuid.uuid4(), code="200001", name="t")
    db.add(fund)
    db.flush()
    r = Report(
        id=uuid.uuid4(), fund_id=fund.id, report_type="年报",
        period_end=date(2025, 12, 31), status="待复核",
    )
    db.add(r)
    db.commit()
    return r


def test_diff_mode_does_not_duplicate(db):
    r = _report(db)
    payload = [{
        "severity": "warning", "section": "s1", "title": "t1",
        "description": "d1", "issue_source": "rule", "element_type": "data",
    }]
    n1 = persist_pipeline_issues(db, r.id, payload, mode="diff")
    n2 = persist_pipeline_issues(db, r.id, payload, mode="diff")
    assert n1 == 1 and n2 == 1
    assert db.query(AuditIssue).filter(AuditIssue.report_id == r.id).count() == 1


def test_diff_mode_preserves_handled_status(db):
    r = _report(db)
    payload = [{
        "severity": "warning", "section": "s1", "title": "t1",
        "description": "d1", "issue_source": "rule", "element_type": "data",
    }]
    persist_pipeline_issues(db, r.id, payload, mode="diff")
    issue = db.query(AuditIssue).filter(AuditIssue.report_id == r.id).one()
    issue.status = "已处理"
    db.commit()
    persist_pipeline_issues(db, r.id, payload, mode="diff")
    issue2 = db.query(AuditIssue).filter(AuditIssue.report_id == r.id).one()
    assert issue2.status == "已处理"


def test_replace_mode_clears_all(db):
    r = _report(db)
    persist_pipeline_issues(db, r.id, [{
        "severity": "warning", "section": "s1", "title": "old",
        "description": "d", "issue_source": "rule", "element_type": "data",
    }], mode="diff")
    persist_pipeline_issues(db, r.id, [{
        "severity": "danger", "section": "s2", "title": "new",
        "description": "d2", "issue_source": "rule", "element_type": "data",
    }], mode="replace")
    rows = db.query(AuditIssue).filter(AuditIssue.report_id == r.id).all()
    assert len(rows) == 1 and rows[0].title == "new"
```

- [ ] **Step 2: Run — expect FAIL**（函数不存在）

Run: `cd backend && pytest tests/test_persist_pipeline_issues.py -v`

- [ ] **Step 3: Implement `persist_pipeline_issues`**

在 `result_aggregator.py` 追加实现（保持现有 `merge_issues_to_task` 不动，供 AuditTask 路径使用）。实现须：

- `mode="replace"` 时 `db.query(AuditIssue).filter(AuditIssue.report_id == rid).delete()`
- `mode="diff"` 按键合并；**禁止**把已处理状态改回 `待处理`
- 函数内 `flush`，**不** `commit`（由 pipeline 统一 commit）

- [ ] **Step 4: Wire `audit_pipeline.py`**

1. `_rollback_report_status` 的 `except Exception:` 改为：

```python
        except Exception:
            logger.exception(
                "[Pipeline] 回滚报告状态失败 report_id=%s", report_id
            )
```

2. 删除「仅 `force_rerun` 时 delete」与 Stage 4 手写 `db.add(AuditIssue(...))` 循环，改为构建 `issue_dicts` 后：

```python
from ..services.result_aggregator import persist_pipeline_issues

mode = "replace" if force_rerun else "diff"
saved_count = persist_pipeline_issues(db, report_id, issue_dicts, mode=mode)
```

`issue_dicts` 须包含 Stage 4 当前写入的全部字段（含 LLM review 后的 `ai_suggestion`）。

- [ ] **Step 5: Align AGENTS.md**

将「`merge_issues_to_task` 差异合并」表述改为：`persist_pipeline_issues`（`diff`/`replace`），并注明 `force_rerun` 映射。

- [ ] **Step 6: Run — expect PASS**

Run: `cd backend && pytest tests/test_persist_pipeline_issues.py -v`

- [ ] **Step 7: Commit**

```bash
git add backend/app/services/result_aggregator.py backend/app/services/audit_pipeline.py \
  backend/tests/test_persist_pipeline_issues.py AGENTS.md
git commit -m "$(cat <<'EOF'
fix(audit): persist issues with diff/replace modes and log rollback failures

EOF
)"
```

---

### Task 5: 预览接口去掉 access JWT query 参数

**Files:**
- Modify: `backend/app/routers/issue_library.py`（预览改 `Depends(require_role(...))` + Bearer）
- Modify: `backend/app/routers/templates.py`（同上）
- Modify: `frontend/src/api/issueLibrary.ts`
- Modify: `frontend/src/api/reportTemplate.ts`
- 若有调用 `getIssuePreviewUrl` / `getReportTemplatePreviewUrl` 的 Vue，改为 async blob URL
- Create: `frontend/src/api/__tests__/previewUrl.spec.ts`（或扩展现有 api 测试）

**Interfaces:**
- Produces: 预览 URL **不再**包含 `access_token`；使用 `Authorization` 拉取后 `URL.createObjectURL`

- [ ] **Step 1: Write failing frontend unit test**

```typescript
import { describe, it, expect, vi, beforeEach } from 'vitest'

vi.stubGlobal('localStorage', {
  getItem: vi.fn(() => 'SECRET_JWT'),
  setItem: vi.fn(),
  removeItem: vi.fn(),
})

describe('issue preview url', () => {
  beforeEach(() => {
    vi.resetModules()
  })

  it('does not embed access token in query string', async () => {
    // 实现后模块应导出 buildPreviewObjectUrl 或 getIssuePreviewBlobUrl
    const mod = await import('../issueLibrary')
    expect(String(mod.getIssuePreviewUrl ?? '')).not.toContain('SECRET')
    // 若旧函数删除，则仅测新函数名存在且文档约定无 query token
    expect(typeof mod.getIssuePreviewBlobUrl).toBe('function')
  })
})
```

（实现时以最终导出名为准；测试必须断言最终预览路径字符串不含 `SECRET_JWT`。）

- [ ] **Step 2: Backend — preview 使用 header 鉴权**

删除 `_get_user_from_query_or_header` 作为预览主依赖；改为：

```python
@router.get("/{filename}/preview")
def preview_issue(
    filename: str,
    current_user: User = Depends(require_role("admin", "rule_admin", "auditor", "reviewer")),
):
    ...
```

`templates.py` 同步修改。可保留对 `?t=` 的 **deprecated** 兼容一版，但须在响应头加 `Warning: 299 - "query token deprecated"`，且本 Task 前端不再传 `t`。checklist 要求主路径清零 JWT-in-URL → **前端必须改完**。

- [ ] **Step 3: Frontend blob helper**

```typescript
export async function getIssuePreviewBlobUrl(filename: string): Promise<string> {
  const token = localStorage.getItem('access_token') || ''
  const res = await fetch(
    `/api/issue-library/${encodeURIComponent(filename)}/preview`,
    { headers: { Authorization: `Bearer ${token}` } },
  )
  if (!res.ok) throw new Error('预览失败')
  const blob = await res.blob()
  return URL.createObjectURL(blob)
}
```

`reportTemplate.ts` 对称实现。更新所有 iframe/`window.open` 调用点：先 `await getIssuePreviewBlobUrl`，再赋 `src`；组件 `onBeforeUnmount` 调 `URL.revokeObjectURL`。

删除或标记 deprecated：`getIssuePreviewUrl`（若保留，使其 throw，避免误用）。

- [ ] **Step 4: Run tests**

Run:
```bash
cd backend && pytest tests/ -k "issue_library or template" -q
cd frontend && npx vitest run src/api/__tests__/previewUrl.spec.ts
```

Expected: PASS（若后端无既有用例，至少前端单测绿）

- [ ] **Step 5: Commit**

```bash
git add backend/app/routers/issue_library.py backend/app/routers/templates.py \
  frontend/src/api/issueLibrary.ts frontend/src/api/reportTemplate.ts \
  frontend/src/api/__tests__/previewUrl.spec.ts \
  frontend/src/views  # 仅实际改动的调用方
git commit -m "$(cat <<'EOF'
fix(security): stop putting access JWT in preview query strings

EOF
)"
```

---

### Task 6: 后端依赖锁定

**Files:**
- Create: `backend/requirements-lock.txt`
- Modify: `backend/requirements.txt`（文件头注释指向 lock）
- Modify: `README.md` 与 `AGENTS.md` Quick Reference（安装改为可复现说明）
- Modify: `.github/workflows/ci.yml`（CI 使用 lock 安装）

**Interfaces:**
- Produces: 在干净 venv 中 `pip install -r requirements-lock.txt` 可复现

- [ ] **Step 1: Generate lock from current environment**

```bash
cd backend
python -m venv /tmp/audit-lock-venv
/tmp/audit-lock-venv/bin/pip install -U pip
/tmp/audit-lock-venv/bin/pip install -r requirements.txt
/tmp/audit-lock-venv/bin/pip freeze > requirements-lock.txt
```

在 `requirements-lock.txt` 顶部加注释：

```
# Locked from requirements.txt on 2026-07-20. Install: pip install -r requirements-lock.txt
```

- [ ] **Step 2: Point CI at lock**

`.github/workflows/ci.yml` backend job：

```yaml
- run: pip install -r requirements-lock.txt
```

（保留 `requirements.txt` 作为下限约束源。）

- [ ] **Step 3: Docs one-liners**

AGENTS / README：开发首次安装推荐 `pip install -r requirements-lock.txt`。

- [ ] **Step 4: Sanity**

Run: `cd backend && pytest tests/test_data_access.py tests/test_persist_pipeline_issues.py -q`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add backend/requirements-lock.txt backend/requirements.txt \
  README.md AGENTS.md .github/workflows/ci.yml
git commit -m "$(cat <<'EOF'
chore(deps): add backend requirements-lock.txt and use it in CI

EOF
)"
```

---

### Task 7: NOTICE + 交付物声明

**Files:**
- Create: `NOTICE`
- Modify: `deliverables/code_review_report.md`（文首作废）
- Modify: `deliverables/code-review-checklist-2026-07-20.md`（销号栏）
- Create: `deliverables/README.md`（交付物索引）

- [ ] **Step 1: Write NOTICE**

根目录 `NOTICE`（可手写主要直接依赖，不必自动扫全树）：

```text
定期报告数字员工 — Third-Party Notices

This product includes software from third parties under OSI-approved licenses.
Primary direct dependencies (see backend/requirements-lock.txt and frontend/package-lock.json):

- FastAPI, Starlette, Uvicorn — MIT
- SQLAlchemy, Alembic — MIT
- Pydantic — MIT
- python-jose — MIT
- passlib / bcrypt — BSD / Apache-2.0
- httpx — BSD-3-Clause
- Redis-py — MIT
- Vue, Vite, Pinia, Axios, Vitest — MIT
- ECharts — Apache-2.0
- DOMPurify — Apache-2.0 / MPL-2.0

No known GPL/AGPL runtime dependencies are intentionally included in the application deliverable.
Full transitive license review should be re-run on each release using the locked dependency files.
```

- [ ] **Step 2: Deprecate optimistic report**

在 `deliverables/code_review_report.md` **最顶部**插入：

```markdown
> **作废声明（2026-07-20）**：本文结论（45/48 通过、阻断=0）与代码事实及
> [`code-review-checklist-2026-07-20.md`](./code-review-checklist-2026-07-20.md) **不一致**，
> **不得作为交付验收依据**。请以 checklist 文档为准。
```

- [ ] **Step 3: deliverables/README.md**

```markdown
# deliverables/

| 文件 | 用途 | 是否验收依据 |
|------|------|--------------|
| code-review-checklist-2026-07-20.md | 48 项填表 + 销号 | **是** |
| code-review-2026-07-16.md | 结构性深查 | 参考 |
| code_review_report.md | 乐观稿（已作废） | **否** |
| implementation_plan.md | 评审过程计划 | 参考 |
```

- [ ] **Step 4: Update checklist 销号（仅已完成项）**

Wave A+B 合并完成后，将对应行改为「已修复」并填复验命令；未做的 Wave C 保持「待修」。

- [ ] **Step 5: Commit**

```bash
git add NOTICE deliverables/
git commit -m "$(cat <<'EOF'
docs(deliverables): add NOTICE, index, and deprecate optimistic review report

EOF
)"
```

---

### Task 8: 回归门禁 + checklist 复验记录

**Files:**
- Modify: `deliverables/code-review-checklist-2026-07-20.md`（§八销号 + §五结论改为「有条件通过」**仅当** Task 1–7 全绿）

- [ ] **Step 1: Run backend regression subset**

```bash
cd backend && pytest \
  tests/test_data_access.py \
  tests/test_report_data_access_api.py \
  tests/test_robot_history_authz.py \
  tests/test_persist_pipeline_issues.py \
  tests/test_file_safety.py \
  -v
```

Expected: PASS

- [ ] **Step 2: Run frontend preview test + build**

```bash
cd frontend && npx vitest run src/api/__tests__/previewUrl.spec.ts && npm run build
```

Expected: PASS

- [ ] **Step 3: Manual IDOR smoke（文档化到 checklist）**

1. 建 auditor，`allowed_fund_codes=["000072"]`
2. 另建基金 `999999` 报告
3. 登录 auditor：`GET /api/reports/{foreign_id}` → 403
4. 二次触发审核（`force_rerun=false`）：issue 行数不翻倍；已处理状态保留

- [ ] **Step 4: Update checklist verdict**

仅当 Step 1–3 通过：将「五、评审结论」改为 **有条件通过**；阻断 IDOR 销号；注明 Wave C 仍为遗留严重项（书面确认）。

- [ ] **Step 5: Commit**

```bash
git add deliverables/code-review-checklist-2026-07-20.md
git commit -m "$(cat <<'EOF'
docs(deliverables): mark Wave A/B checklist items verified

EOF
)"
```

---

## Self-Review

1. **Spec coverage（对照 checklist）**
   - 阻断 IDOR → Task 1–3
   - 幂等 / 差异合并 → Task 4
   - 回滚吞异常 → Task 4
   - JWT-in-URL → Task 5
   - 依赖锁定 → Task 6
   - 交付包 / License / 乐观报告冲突 → Task 7
   - 销号与有条件通过 → Task 8
   - **未纳入**：Session/事件循环、LLM 连接池、TraceId、熔断、监控告警、TLS 终结器（属 Wave C / 运维）

2. **Placeholder scan:** 无 TBD；迁移文件名用 `alembic revision` 实生成；robot 响应键在测试中按实现对齐。

3. **Type consistency:** `allowed_fund_codes_for` → `None | list[str]`；`persist_pipeline_issues(..., mode: Literal["diff","replace"])`；`require_report_access` → `Report`。

---

## Execution Handoff

Plan complete and saved to `docs/superpowers/plans/2026-07-20-delivery-checklist-remediation.md`.

**Two execution options:**

1. **Subagent-Driven (recommended)** — 每 Task 新开子代理，Task 间人工/父代理复查  
2. **Inline Execution** — 本会话按 `executing-plans` 连续执行并设检查点  

**Which approach?**
