# Delivery Observability & Async Hardening (Wave C) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 清零 `deliverables/code-review-checklist-2026-07-20.md` Wave C 六项遗留严重项中的可代码化部分，使交付结论可从「有条件通过」提升为「完全通过（运维 TLS 书面确认除外）」。

**Architecture:** 六项拆成独立可测模块：LLM 连接复用 → 进程内熔断 → HTTP TraceId → 轻量 metrics → pipeline 线程内独立 Session → 生产 compose/文档硬化（TLS 前置说明 + Redis 密码 + CI `pip-audit`）。不做完整 AsyncSession 迁移（那是 ocean）；只消除「同一 Session 进 `asyncio.to_thread`」的明确线程安全违规。

**Tech Stack:** Python 3.12、FastAPI、httpx、Starlette middleware、pytest、docker-compose、pip-audit（CI）。

## Global Constraints

- 仓库根：`/Users/amonmiao/Desktop/数字员工`；后端命令在 `backend/`。
- 基线分支：从当前 `main` 开 `feature/delivery-wave-c-observability`。
- **不做**：全量改 AsyncSession / 引入 Celery / 引入完整 OpenTelemetry 栈 / 自签证书进仓库。
- LLM 客户端：进程内共享 `httpx.AsyncClient`；`aclose()` 在 app lifespan shutdown。
- 熔断：仅针对 LLM 出站依赖，进程内滑动窗口；失败阈值与半开时间做成常量（可后续外置 env）。
- TraceId：中间件生成或透传 `X-Request-ID`；日志用 `contextvars` 注入；响应回写同名头。
- Metrics：`GET /api/metrics` 暴露 Prometheus text 格式的**少量**计数（HTTP 请求、LLM 调用、熔断状态）；不接 Grafana。
- Pipeline Session：凡 `asyncio.to_thread(..., db, ...)` 改为线程内 `SessionLocal()`；外层 pipeline Session 不入线程。
- TLS：代码侧提供 `docs/deploy-tls.md` + prod compose 注释/可选 `REDIS_PASSWORD`；真实证书由运维配置反代（书面确认项可保留）。
- SCA：CI 增加 `pip-audit -r requirements-lock.txt`（允许继续步骤失败时记入报告；默认 fail 高危）。
- 提交风格：`feat(obs):` / `fix(llm):` / `chore(ci):` / `docs(deploy):`。
- 测试：SQLite in-memory；不依赖本机 Postgres。
- 权威销号文档：`deliverables/code-review-checklist-2026-07-20.md`。

## File Map

| 文件 | 职责 |
|------|------|
| `backend/app/core/llm_client.py` | 共享 AsyncClient + aclose |
| `backend/app/core/circuit_breaker.py` | 进程内熔断器 |
| `backend/app/core/request_context.py` | contextvars request_id |
| `backend/app/core/trace_middleware.py` | X-Request-ID 中间件 |
| `backend/app/core/metrics.py` | 计数器 + `/api/metrics` 渲染 |
| `backend/app/main.py` | 挂载中间件、metrics 路由、lifespan 关闭 client |
| `backend/app/services/audit_pipeline.py` | 线程内独立 Session |
| `docker-compose.prod.yml` | Redis 密码、TLS 注释 |
| `docs/deploy-tls.md` | TLS 终结运维说明 |
| `.github/workflows/ci.yml` | pip-audit |
| `deliverables/code-review-checklist-2026-07-20.md` | Wave C 销号 |

## 依赖顺序

```
Task 1 (LLM pool) → Task 2 (circuit breaker wraps LLM)
Task 3 (TraceId) 可与 1 并行
Task 4 (metrics) 依赖 2、3 的钩子点（可后挂）
Task 5 (pipeline Session) 独立
Task 6 (TLS docs + Redis + SCA) 独立
Task 7 (checklist 销号) 最后
```

推荐执行序：1 → 2 → 3 → 4 → 5 → 6 → 7

---

### Task 1: LLMClient 共享 AsyncClient 连接池

**Files:**
- Modify: `backend/app/core/llm_client.py`
- Modify: `backend/app/main.py`（lifespan shutdown 调用 `await close_llm_clients()`）
- Create: `backend/tests/test_llm_client_pool.py`

**Interfaces:**
- Produces:
  - `LLMClient` 内部 `_client: httpx.AsyncClient | None`，懒创建，复用
  - `async def aclose(self) -> None`
  - `async def close_llm_clients() -> None` 关闭全局 `_audit_client` / `_chat_client`
- Consumes: 现有 `chat` / `_request` / stream 路径

- [ ] **Step 1: Write failing test**

```python
import httpx
import pytest
from app.core.llm_client import LLMClient


@pytest.mark.asyncio
async def test_llm_client_reuses_same_async_client(monkeypatch):
    created = []

    class FakeAsyncClient:
        def __init__(self, *a, **k):
            created.append(self)
            self.is_closed = False

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def aclose(self):
            self.is_closed = True

        async def post(self, *a, **k):
            req = httpx.Request("POST", "http://example.test/v1/chat/completions")
            return httpx.Response(
                200,
                json={
                    "choices": [{"message": {"content": "ok"}, "finish_reason": "stop"}],
                    "model": "m",
                    "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
                },
                request=req,
            )

    monkeypatch.setattr(httpx, "AsyncClient", FakeAsyncClient)
    client = LLMClient(api_key="k", api_base="http://example.test/v1", model="m", max_retries=1)
    await client.chat([{"role": "user", "content": "hi"}])
    await client.chat([{"role": "user", "content": "hi2"}])
    assert len(created) == 1
    await client.aclose()
    assert created[0].is_closed is True
```

- [ ] **Step 2: Run — expect FAIL**（当前每次 `async with AsyncClient` 会新建）

Run: `cd backend && pytest tests/test_llm_client_pool.py -v`

- [ ] **Step 3: Implement pool**

在 `LLMClient.__init__` 增加 `self._http: httpx.AsyncClient | None = None`。

```python
def _get_http(self) -> httpx.AsyncClient:
    if self._http is None or self._http.is_closed:
        self._http = httpx.AsyncClient(
            base_url=self.api_base,
            timeout=self.default_timeout,
            headers={"Authorization": f"Bearer {self.api_key}"},
        )
    return self._http

async def aclose(self) -> None:
    if self._http is not None and not self._http.is_closed:
        await self._http.aclose()
    self._http = None
```

将 `_request` / stream 中的 `async with httpx.AsyncClient(...)` 改为使用 `self._get_http()`（注意：stream 路径也要复用；若原先设了 per-call timeout，用 `httpx.Timeout` 在请求级覆盖）。

```python
async def close_llm_clients() -> None:
    global _audit_client, _chat_client
    for c in (_audit_client, _chat_client):
        if c is not None:
            await c.aclose()
```

在 `main.py` lifespan shutdown（已有 redis/dispose 处）`await close_llm_clients()`。

- [ ] **Step 4: Run — expect PASS**

- [ ] **Step 5: Commit**

```bash
git add backend/app/core/llm_client.py backend/app/main.py backend/tests/test_llm_client_pool.py
git commit -m "$(cat <<'EOF'
fix(llm): reuse shared httpx AsyncClient for LLM calls

EOF
)"
```

---

### Task 2: LLM 进程内熔断器

**Files:**
- Create: `backend/app/core/circuit_breaker.py`
- Modify: `backend/app/core/llm_client.py`（chat/_request 前检查；失败/成功反馈）
- Create: `backend/tests/test_circuit_breaker.py`

**Interfaces:**
- Produces:

```python
@dataclass
class CircuitBreaker:
    failure_threshold: int = 5
    recovery_timeout_sec: float = 30.0
    def allow(self) -> bool: ...
    def record_success(self) -> None: ...
    def record_failure(self) -> None: ...
    @property
    def state(self) -> str:  # "closed" | "open" | "half_open"
```

- `get_llm_breaker() -> CircuitBreaker` 单例
- 打开时 `LLMClient.chat` 抛 `LLMClientError(..., status_code=503)`，消息含 `circuit_open`

- [ ] **Step 1: Write failing tests**

```python
import time
from app.core.circuit_breaker import CircuitBreaker


def test_opens_after_threshold_failures():
    b = CircuitBreaker(failure_threshold=3, recovery_timeout_sec=60)
    assert b.allow() is True
    for _ in range(3):
        b.record_failure()
    assert b.state == "open"
    assert b.allow() is False


def test_half_open_after_timeout(monkeypatch):
    b = CircuitBreaker(failure_threshold=1, recovery_timeout_sec=10)
    b.record_failure()
    assert b.state == "open"
    monkeypatch.setattr(time, "monotonic", lambda: b._opened_at + 11)
    assert b.allow() is True
    assert b.state == "half_open"
    b.record_success()
    assert b.state == "closed"
```

（实现时 `_opened_at` 可为公开测试用属性，或提供 `force_open_at` 测试钩子；优先用可注入 `clock` 参数避免测私有字段。）

推荐接口：

```python
def __init__(..., clock=time.monotonic):
    self._clock = clock
```

- [ ] **Step 2: Run — expect FAIL**

- [ ] **Step 3: Implement + wire into LLMClient.chat**

在重试循环外：若 `not get_llm_breaker().allow(): raise LLMClientError("circuit_open", 503)`。  
成功 `record_success`；耗尽重试或最终失败 `record_failure`。

- [ ] **Step 4: Run — PASS**

- [ ] **Step 5: Commit**

```bash
git commit -m "$(cat <<'EOF'
feat(obs): add in-process circuit breaker for LLM outbound calls

EOF
)"
```

---

### Task 3: HTTP X-Request-ID / TraceId 中间件

**Files:**
- Create: `backend/app/core/request_context.py`
- Create: `backend/app/core/trace_middleware.py`
- Modify: `backend/app/main.py`（`app.add_middleware(RequestIdMiddleware)`，CORS 之后、业务前）
- Create: `backend/tests/test_trace_middleware.py`

**Interfaces:**
- `request_id_var: ContextVar[str]`
- `def get_request_id() -> str`
- Middleware：读 `X-Request-ID` 或生成 `uuid4().hex`；写入 contextvar；响应头回写

- [ ] **Step 1: Failing test**

```python
from fastapi import FastAPI
from fastapi.testclient import TestClient
from app.core.trace_middleware import RequestIdMiddleware
from app.core.request_context import get_request_id

app = FastAPI()
app.add_middleware(RequestIdMiddleware)

@app.get("/_echo_rid")
def echo():
    return {"rid": get_request_id()}

def test_generates_and_echoes_request_id():
    c = TestClient(app)
    r = c.get("/_echo_rid")
    assert r.status_code == 200
    assert r.headers.get("X-Request-ID")
    assert r.json()["rid"] == r.headers["X-Request-ID"]

def test_respects_incoming_request_id():
    c = TestClient(app)
    r = c.get("/_echo_rid", headers={"X-Request-ID": "abc-fixed-id"})
    assert r.headers["X-Request-ID"] == "abc-fixed-id"
    assert r.json()["rid"] == "abc-fixed-id"
```

- [ ] **Step 2–4: Implement, pass, commit**

```bash
git commit -m "$(cat <<'EOF'
feat(obs): add X-Request-ID middleware and contextvar

EOF
)"
```

可选增强（本 Task 内完成若成本低）：给 root logger 加 `Filter` 把 `request_id` 打进 `LogRecord`；否则在 Task 4 文档注明「日志字段后续」。

---

### Task 4: 轻量 `/api/metrics` 计数

**Files:**
- Create: `backend/app/core/metrics.py`
- Modify: `backend/app/main.py` 或新建 `routers/metrics.py` 挂 `GET /api/metrics`
- Modify: `trace_middleware.py` 或独立 middleware 增加 `http_requests_total`
- Modify: `llm_client.py` / `circuit_breaker.py` 增加 `llm_calls_total`、`llm_circuit_state`
- Create: `backend/tests/test_metrics.py`

**Interfaces:**
- `inc(name: str, labels: dict[str, str] | None = None, value: float = 1)`
- `set_gauge(name: str, value: float, labels: dict | None = None)`
- `render_prometheus() -> str`

暴露指标至少：
- `http_requests_total{method,status}`
- `llm_calls_total{result}`  # success|error|circuit_open
- `llm_circuit_state` gauge (0 closed, 1 half_open, 2 open)

- [ ] **Step 1: Test**

```python
from fastapi.testclient import TestClient
from app.main import app

def test_metrics_endpoint_exposes_prometheus_text():
    c = TestClient(app)
    c.get("/api/health")
    r = c.get("/api/metrics")
    assert r.status_code == 200
    body = r.text
    assert "http_requests_total" in body
```

- [ ] **Step 2–4: Implement (auth: metrics 可无 `require_role("admin")` 或开发态开放；默认 `require_role("admin")` 以防信息泄露，health 保持公开)**

若 TestClient 无 admin token，测试可直接 `from app.core.metrics import inc, render_prometheus` 单测渲染，另用 dependency_overrides 测路由。

- [ ] **Step 5: Commit**

```bash
git commit -m "$(cat <<'EOF'
feat(obs): expose Prometheus text metrics endpoint

EOF
)"
```

---

### Task 5: Pipeline 线程内独立 Session（消除共享 Session 进 to_thread）

**Files:**
- Modify: `backend/app/services/audit_pipeline.py`
- Create: `backend/tests/test_pipeline_thread_session.py`（单元测 helper，不跑全 pipeline）

**Interfaces:**
- 内部 helper：

```python
def _run_with_thread_db(fn, *args, **kwargs):
    from ..core.database import SessionLocal
    db = SessionLocal()
    try:
        return fn(db, *args, **kwargs)
    finally:
        db.close()
```

- 将下列调用改为不把外层 `db` 传入线程：
  - `load_standardized_data(db, ...)` → wrapper 内开 Session
  - `run_db_validation(report_id, extracted_data)` 若内部自开 Session 则不动；若吃外层 db 则改

**检查点：** `rg "asyncio.to_thread\\(.*\\bdb\\b" backend/app/services/audit_pipeline.py` 合并后应为 0。

- [ ] **Step 1: Failing test** — 断言 helper 关闭 Session（可用 mock SessionLocal）

```python
from unittest.mock import MagicMock
from app.services import audit_pipeline as ap

def test_run_with_thread_db_closes_session(monkeypatch):
    sess = MagicMock()
    monkeypatch.setattr(ap, "SessionLocal", lambda: sess)  # 若 helper 在模块内从 database import，则 patch database.SessionLocal
    def fn(db, x):
        assert db is sess
        return x + 1
    # 按实际 helper 位置调整 import
    from app.core.database import SessionLocal as Real
    # prefer implementing helper in audit_pipeline and patching there
```

实现时把 helper 放在 `audit_pipeline.py` 顶部附近，测试直接 `from app.services.audit_pipeline import _run_with_thread_db`。

```python
def test_run_with_thread_db_closes_session(monkeypatch):
    sess = MagicMock()
    monkeypatch.setattr("app.services.audit_pipeline.SessionLocal", lambda: sess)
    # 若 SessionLocal 仅在函数内 import，改为 patch app.core.database.SessionLocal
    ...
```

更稳妥：在 `backend/app/core/db_thread.py` 放 helper，pipeline 与测试都引用它。

**Recommended:** Create `backend/app/core/db_thread.py`:

```python
def run_with_thread_db(fn, *args, **kwargs):
    from .database import SessionLocal
    db = SessionLocal()
    try:
        return fn(db, *args, **kwargs)
    finally:
        db.close()
```

- [ ] **Step 2–4: Wire pipeline, ensure rg clean, commit**

```bash
git commit -m "$(cat <<'EOF'
fix(audit): use thread-local DB sessions inside asyncio.to_thread

EOF
)"
```

---

### Task 6: 生产 TLS 文档 + Redis 密码 + CI SCA

**Files:**
- Create: `docs/deploy-tls.md`
- Modify: `docker-compose.prod.yml`（Redis `--requirepass` + `REDIS_URL` 含密码；顶部注释 TLS 反代）
- Modify: `.github/workflows/ci.yml`（`pip install pip-audit` + `pip-audit -r requirements-lock.txt`）
- Modify: `README.md` / `AGENTS.md` 各加一行指向 `docs/deploy-tls.md`

**TLS 文档必须包含：**
- 推荐用 Nginx/Caddy 终结 TLS，反代 `127.0.0.1:8000`
- 示例 Caddy/Nginx snippet（HTTP→HTTPS）
- 说明应用本身仍听 HTTP；证书不进 git
- Redis 密码环境变量 `REDIS_PASSWORD`

- [ ] **Step 1: Compose 变更示例**

```yaml
  redis:
    image: redis:7-alpine
    command: ["redis-server", "--requirepass", "${REDIS_PASSWORD:?REDIS_PASSWORD must be set}"]
  api:
    environment:
      - REDIS_URL=redis://:${REDIS_PASSWORD:?REDIS_PASSWORD must be set}@redis:6379/0
```

- [ ] **Step 2: CI**

```yaml
- name: Dependency audit
  run: |
    pip install pip-audit
    pip-audit -r requirements-lock.txt
```

若 `pip-audit` 因传递依赖误报阻塞，允许 `continue-on-error: true` **仅当**在 PR 描述/checklist 注明；优先 fail。

- [ ] **Step 3: Commit**

```bash
git commit -m "$(cat <<'EOF'
chore(deploy): document TLS termination, harden Redis auth, add pip-audit CI

EOF
)"
```

---

### Task 7: Checklist Wave C 销号 + 结论升级

**Files:**
- Modify: `deliverables/code-review-checklist-2026-07-20.md`

- [ ] **Step 1: 跑回归**

```bash
cd backend && pytest \
  tests/test_llm_client_pool.py \
  tests/test_circuit_breaker.py \
  tests/test_trace_middleware.py \
  tests/test_metrics.py \
  tests/test_pipeline_thread_session.py \
  tests/test_data_access.py \
  tests/test_persist_pipeline_issues.py \
  -q
```

- [ ] **Step 2: 更新 §五 / §八**
  - Wave C 六项：能代码关闭的标「已修复」+ commit/证据
  - TLS：若仅文档+反代指引 →「部分修复（需运维落证书）」；结论可为 **完全通过（TLS 运维确认项除外）** 或保持有条件但缩小遗留面
  - 明确写出 SCA：CI pip-audit 已接入

- [ ] **Step 3: Commit**

```bash
git commit -m "$(cat <<'EOF'
docs(deliverables): close Wave C checklist items after observability hardening

EOF
)"
```

---

## Self-Review

1. **Spec coverage:** Wave C 六项均有 Task；TLS 不假装应用内 HTTPS。
2. **No ocean:** 不做 AsyncSession 全迁、不做完整 OTel。
3. **Type consistency:** CircuitBreaker clock 注入；metrics Prometheus text；Request-ID 头名统一 `X-Request-ID`。

---

## Execution Handoff

Plan saved to `docs/superpowers/plans/2026-07-21-delivery-observability-async.md`.

User already chose **Subagent-Driven** — controller will create branch `feature/delivery-wave-c-observability` and execute Task 1…N continuously.
