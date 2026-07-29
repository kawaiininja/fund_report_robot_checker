# Channel L On-Demand Robot Skills Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make automatic Channel L default-off; extract a shared Channel L runtime; add versioned audit skills (filter/discover) with DB truth + Markdown import/export; expose `/api/channel-l/...` and robot tool/SSE orchestration so 审文机器人 can run on-demand L without resurrecting Channel A.

**Architecture:** Shared `channel_l_runtime` is the only place that runs filter/discover LLM loops. Callers are (1) `audit_pipeline` Stage 4 when dual-gate ON, (2) HTTP `/api/channel-l/runs`, (3) robot tools. Skills live in `audit_skill` / `audit_skill_version` / `audit_skill_run`; published versions are immutable. Robot SSE keeps `session`/`thinking`/`chunk`/`done` and adds `tool_call` + `channel_l_*`. Discover persists `issue_source=channel_l` only.

**Tech Stack:** FastAPI + SQLAlchemy 2 + Alembic + pytest; Vue 3 `<script setup lang="ts">` + Pinia + Vitest; existing `get_audit_client` / `circuit_breaker` / SSE via native fetch.

**Spec:** `docs/superpowers/specs/2026-07-29-channel-l-robot-skills-design.md`

## Global Constraints

- Never resurrect Channel A (`run_rules` / DSL / `@register_rule` in audit pipeline).
- Automatic L: `effective = audit_channel_l_enabled(fail-closed) AND request.llm_review`. L missing/non-`"true"` / read error → `false`. U/B/C stay fail-open.
- On-demand L ignores `audit_channel_l_enabled`; gated by `audit_channel_l_ondemand_enabled` (missing=`true`), LLM key, RBAC, per-report single active run.
- Discover `issue_source` MUST be `channel_l` (never `ai_audit`). Filter never rewrites UFA/`data_validator` provenance into `ai_audit`.
- UFA bypass: only `rule_code` starting with `UFA-` (not all `data_validator`).
- On-demand filter on persisted issues: write run summary (+ optional `ai_suggestion`); **do not** change `status` or delete rows.
- `POST /api/channel-l/runs` always `202` + `{run_id, status:"queued"}`.
- Per report at most one `queued`/`running` L run → else `409` + `active_run_id`.
- Skill version payload immutable after leaving `draft`.
- RBAC: `auditor+` (incl. `fund_accountant`) run published; `rule_admin+` create/iterate/publish/rollback/import; report access → 404 if no access.
- Concurrency ≤5; hard timeout ≤300s; partial on timeout.
- Seeds: publish `filter-non-ufa-issues` and `discover-section-issues`.
- Commit style: `feat(channel-l):` / `fix(channel-l):` / `feat(robot):` / `feat(frontend):`; stage only task files — workspace has unrelated dirty files.
- Backend cwd `backend/`; frontend cwd `frontend/`. Alembic head at plan time: `d33e83d0f00e` (new revision must descend from current head at implement time).

---

## File Map

| Path | Responsibility |
|------|----------------|
| `backend/app/services/audit_pipeline.py` | L fail-closed in `_read_channel_flags`; Stage 4 calls runtime |
| `backend/app/services/channel_l_runtime.py` | **Create** — start/cancel/get run; filter + discover execution |
| `backend/app/services/channel_l_skills.py` | **Create** — skill CRUD, version, publish, rollback |
| `backend/app/services/channel_l_markdown.py` | **Create** — Markdown ↔ version payload |
| `backend/app/services/robot_service.py` | Keep `call_llm_for_review`; add tool helpers / intent routing hooks |
| `backend/app/services/robot_channel_l_tools.py` | **Create** — tool handlers calling runtime |
| `backend/app/models/models.py` | `AuditSkill` / `AuditSkillVersion` / `AuditSkillRun` |
| `backend/alembic/versions/<rev>_audit_skill_tables.py` | Migration for 3 tables + circular FK |
| `backend/app/schemas/channel_l.py` | **Create** — Pydantic DTOs |
| `backend/app/routers/channel_l.py` | **Create** — `/api/channel-l/...` |
| `backend/app/main.py` | `include_router(channel_l.router, prefix="/api")` |
| `backend/app/seed_channel_l_skills.py` or `backend/scripts/seed_channel_l_skills.py` | **Create** — default skills |
| `docs/channel-l/skills/*.md` | **Create** — exported sample Markdown (docs only) |
| `backend/app/routers/robot.py` | Emit tool/channel_l SSE events |
| `backend/app/services/analytics_metrics.py` | Radar dim for `channel_l` |
| `backend/app/services/result_aggregator.py` | Reuse for discover persist (no fork) |
| `frontend/src/api/robot.ts` | New SSE event types |
| `frontend/src/api/channelL.ts` | **Create** — API + `mapXxx` camelCase |
| `frontend/src/components/RobotChatPanel.vue` | Progress/result UI |
| `frontend/src/views/AdminView.vue` | L toggle copy + fail-closed load; minimal skills tab |
| `frontend/src/views/audit-workbench/issuePresentation.ts` | Label for `channel_l` |
| `backend/tests/test_audit_channel_flags.py` | Expect `l=False` default |
| `backend/tests/test_channel_l_*.py` | **Create** — runtime/API/skills/markdown/RBAC |
| `frontend/src/**/__tests__/*` | SSE types, labels, Admin L semantics |

---

### Task 1: Default-off Channel L flags (pipeline + Admin)

**Files:**
- Modify: `backend/app/services/audit_pipeline.py` (`_read_channel_flags`, ~lines 39–60)
- Modify: `frontend/src/views/AdminView.vue` (channel L load ~209, checkbox copy ~961)
- Test: `backend/tests/test_audit_channel_flags.py`
- Test: `frontend/src/views/__tests__/adminChannelL.spec.ts` (create; or extend existing Admin test if present)

**Interfaces:**
- Consumes: `SystemConfig` rows
- Produces: `_read_channel_flags(db) -> dict[str, bool]` where missing L → `False`; U/B/C unchanged; on DB error U/B/C `True`, L `False`

- [ ] **Step 1: Write the failing tests**

Update `backend/tests/test_audit_channel_flags.py`:

```python
class TestReadChannelFlags:
    """U/B/C fail-open; L fail-closed (only explicit 'true' enables L)."""

    def test_default_l_disabled_others_enabled(self, db):
        flags = _read_channel_flags(db)
        assert flags == {"u": True, "b": True, "c": True, "l": False}

    def test_l_explicit_true_enables(self, db):
        db.add(SystemConfig(key="audit_channel_l_enabled", value="true"))
        db.commit()
        assert _read_channel_flags(db)["l"] is True

    def test_l_garbage_stays_disabled(self, db):
        db.add(SystemConfig(key="audit_channel_l_enabled", value="1"))
        db.commit()
        assert _read_channel_flags(db)["l"] is False

    def test_read_error_l_fail_closed(self, db, monkeypatch):
        def _boom(*args, **kwargs):
            raise RuntimeError("db down")
        monkeypatch.setattr(db, "query", _boom)
        flags = _read_channel_flags(db)
        assert flags == {"u": True, "b": True, "c": True, "l": False}
```

Keep existing U/B/C fail-open cases; fix any assertion that still expects `l=True` by default.

- [ ] **Step 2: Run tests — expect fail**

```bash
cd backend && pytest tests/test_audit_channel_flags.py -v --tb=short
```

Expected: FAIL (`l` still `True` under old fail-open).

- [ ] **Step 3: Implement flag reader**

In `_read_channel_flags`:

```python
def _read_channel_flags(db) -> dict[str, bool]:
    """U/B/C: only explicit 'false' disables (fail-open).
    L: only explicit 'true' enables (fail-closed). Read errors: U/B/C open, L closed.
    """
    flags = {"u": True, "b": True, "c": True, "l": False}
    try:
        from ..models.models import SystemConfig
        rows = (
            db.query(SystemConfig)
            .filter(SystemConfig.key.in_(_AUDIT_CHANNEL_FLAG_KEYS.values()))
            .all()
        )
        values = {row.key: (row.value or "").strip().lower() for row in rows}
        for channel, key in _AUDIT_CHANNEL_FLAG_KEYS.items():
            raw = values.get(key)
            if channel == "l":
                flags[channel] = raw == "true"
            else:
                if raw == "false":
                    flags[channel] = False
    except Exception:
        logger.warning("[Pipeline] 读取审核通道开关失败，U/B/C 默认开、L 默认关", exc_info=True)
    return flags
```

AdminView load:

```typescript
channelL.value = (map.audit_channel_l_enabled || '').trim().toLowerCase() === 'true'
// U/B/C keep !== 'false'
```

Copy near checkbox: `通道 L · LLM 并发复核（默认关闭；开启后仍需请求 llm_review=true）`.

- [ ] **Step 4: Run tests — expect pass**

```bash
cd backend && pytest tests/test_audit_channel_flags.py -v --tb=short
```

- [ ] **Step 5: Commit**

```bash
git add backend/app/services/audit_pipeline.py backend/tests/test_audit_channel_flags.py frontend/src/views/AdminView.vue
git commit -m "$(cat <<'EOF'
feat(channel-l): default-off automatic Channel L flag

Fail-closed L in _read_channel_flags and Admin UI so pipeline skips
LLM review unless audit_channel_l_enabled=true AND llm_review.
EOF
)"
```

---

### Task 2: ORM models + Alembic migration

**Files:**
- Modify: `backend/app/models/models.py`
- Create: `backend/alembic/versions/<autogen>_create_audit_skill_tables.py`
- Test: `backend/tests/test_channel_l_models.py` (**Create**)

**Interfaces:**
- Produces: `AuditSkill`, `AuditSkillVersion`, `AuditSkillRun` mapped classes matching spec §3
- Circular FK: `AuditSkill.published_version_id` nullable; create FK with `use_alter=True` or post-create `op.create_foreign_key`

- [ ] **Step 1: Write failing model smoke test**

```python
# backend/tests/test_channel_l_models.py
from app.models.models import AuditSkill, AuditSkillVersion, AuditSkillRun

def test_audit_skill_tables_exist(db):
    skill = AuditSkill(
        id="00000000-0000-0000-0000-000000000001",
        slug="filter-non-ufa-issues",
        name="非 UFA 问题复核",
        description="test",
        mode="filter",
        status="draft",
    )
    db.add(skill)
    db.flush()
    ver = AuditSkillVersion(
        id="00000000-0000-0000-0000-000000000002",
        skill_id=skill.id,
        version=1,
        state="draft",
        title="v1",
        system_prompt="sys",
        user_prompt_template="{{issue_title}}",
        config={"scope": {"skip_ufa": True}},
    )
    db.add(ver)
    db.flush()
    assert ver.skill_id == skill.id
```

- [ ] **Step 2: Run — expect ImportError / table missing**

```bash
cd backend && pytest tests/test_channel_l_models.py -v --tb=short
```

- [ ] **Step 3: Add models + migration**

Add three classes to `models.py` (UUID string PKs consistent with nearby models; `JSONB` with SQLite test override already in conftest). Then:

```bash
cd backend && alembic revision --autogenerate -m "create_audit_skill_tables"
# Edit revision: ensure CHECK/unique (skill_id, version); published_version_id FK use_alter
cd backend && alembic upgrade head
```

Indexes on `audit_skill_run`: `(report_id, status)`, `created_at DESC`, `skill_version_id`.

- [ ] **Step 4: Re-run model test — pass**

- [ ] **Step 5: Commit**

```bash
git add backend/app/models/models.py backend/alembic/versions/*audit_skill* backend/tests/test_channel_l_models.py
git commit -m "$(cat <<'EOF'
feat(channel-l): add audit_skill tables and ORM models

Introduce versioned skill store and run ledger for on-demand Channel L.
EOF
)"
```

---

### Task 3: Markdown import/export + default skill seeds

**Files:**
- Create: `backend/app/services/channel_l_markdown.py`
- Create: `backend/scripts/seed_channel_l_skills.py`
- Create: `docs/channel-l/skills/filter-non-ufa-issues.md`
- Create: `docs/channel-l/skills/discover-section-issues.md`
- Test: `backend/tests/test_channel_l_markdown.py`

**Interfaces:**
- Produces:
  - `parse_skill_markdown(text: str) -> SkillMarkdownPayload` (raises `ValueError` on invalid)
  - `export_skill_markdown(skill, version) -> str`
  - `seed_default_channel_l_skills(db) -> None` — upserts + publishes both slugs

`SkillMarkdownPayload` fields: `slug`, `name`, `mode`, `description`, `system_prompt`, `user_prompt_template`, `config: dict`, optional `version` int for export only.

- [ ] **Step 1: Failing round-trip test**

```python
from app.services.channel_l_markdown import parse_skill_markdown, export_skill_markdown

SAMPLE = """---
slug: filter-non-ufa-issues
name: 非 UFA 问题复核
mode: filter
---

# 说明
desc

## System Prompt
You are a reviewer.

## User Prompt Template
Title: {{issue_title}}

## Config
```json
{"scope": {"skip_ufa": true, "max_candidates": 200}, "llm": {"temperature": 0.1, "max_tokens": 2000, "per_item_timeout_sec": 30}, "filter": {"on_confirmed_false": "skip_persist", "on_confirmed_null": "keep_unreviewed"}}
```
"""

def test_round_trip():
    p = parse_skill_markdown(SAMPLE)
    assert p.slug == "filter-non-ufa-issues"
    assert p.mode == "filter"
    assert p.config["scope"]["skip_ufa"] is True
    md = export_skill_markdown(p, version=1)
    p2 = parse_skill_markdown(md)
    assert p2.system_prompt == p.system_prompt

def test_invalid_json_rejected():
    bad = SAMPLE.replace('"skip_ufa": true', "not-json")
    try:
        parse_skill_markdown(bad)
        assert False, "expected ValueError"
    except ValueError:
        pass
```

(Adjust SAMPLE if fenced Config block escaping needs a raw string without nested fences — use alternate delimiter in test file.)

- [ ] **Step 2: Run — fail (module missing)**

- [ ] **Step 3: Implement parser/exporter + seed**

Seed publishes:
- `filter-non-ufa-issues` — system/user text adapted from `call_llm_for_review` prompt in `robot_service.py`
- `discover-section-issues` — conservative discover template; `config.discover.max_new_issues=50`, `output_schema=issue_candidate_v1`

Write matching Markdown under `docs/channel-l/skills/`.

- [ ] **Step 4: Tests pass; dry-run seed on test db**

```bash
cd backend && pytest tests/test_channel_l_markdown.py -v
cd backend && python scripts/seed_channel_l_skills.py  # or pytest fixture calling seed
```

- [ ] **Step 5: Commit**

```bash
git add backend/app/services/channel_l_markdown.py backend/scripts/seed_channel_l_skills.py \
  backend/tests/test_channel_l_markdown.py docs/channel-l/skills/
git commit -m "$(cat <<'EOF'
feat(channel-l): markdown skill IO and default skill seeds

Add Hybrid import/export helpers and publish filter/discover defaults.
EOF
)"
```

---

### Task 4: Shared runtime — filter path + run ledger

**Files:**
- Create: `backend/app/services/channel_l_runtime.py`
- Modify: `backend/app/services/robot_service.py` (optional thin `call_llm_for_review` reuse only)
- Test: `backend/tests/test_channel_l_runtime_filter.py`

**Interfaces:**
- Produces:
```python
@dataclass
class StartRunRequest:
    report_id: str
    skill_id: str | None = None
    slug: str | None = None
    skill_version_id: str | None = None  # rule_admin try only
    issue_ids: list[str] | None = None
    persist: bool = False  # discover try
    trigger: Literal["robot", "api", "pipeline"] = "api"
    session_id: str | None = None
    created_by: str | None = None
    candidates: list | None = None  # pipeline IssueCandidate list
    structured: Any = None
    rule_map: dict | None = None
    progress_cb: Callable[[dict], Awaitable[None]] | None = None

async def start_run(db, req: StartRunRequest) -> AuditSkillRun
    # inserts queued row; enforces ondemand flag + per-report lock;
    # schedules _execute_run; returns run (status queued|running)

async def get_run(db, run_id: str) -> AuditSkillRun | None
async def cancel_run(db, run_id: str, user_id: str) -> AuditSkillRun
async def list_runs(db, *, report_id=None, status=None, limit=50) -> list[AuditSkillRun]

async def run_filter_for_pipeline(...) -> list[dict]
    # returns same shape as today's _batch_llm_review results list
```

Filter rules per spec §5.1. Read `audit_channel_l_ondemand_enabled` for non-pipeline triggers (missing → True). Pipeline trigger skips that key (already gated by dual flag).

- [ ] **Step 1: Failing tests**

```python
import pytest
from app.services import channel_l_runtime as rt

@pytest.mark.asyncio
async def test_ufa_bypass_no_llm(db, monkeypatch):
    # seed published filter skill; candidate rule_code UFA-1
    calls = []
    async def fake_review(**kwargs):
        calls.append(kwargs)
        return {"confirmed": True, "reasoning": "x", "confidence": 1}
    monkeypatch.setattr("app.services.robot_service.call_llm_for_review", fake_review)
    results = await rt.run_filter_for_pipeline(
        candidates=[_cand(rule_code="UFA-1")],
        structured=_empty_structured(),
        rule_map={},
        skill_version=_default_filter_version(db),
        call_llm_for_review=fake_review,
    )
    assert calls == []
    assert results[0]["skip"] is False

@pytest.mark.asyncio
async def test_confirmed_false_skips_pipeline_candidate(db, monkeypatch):
    async def reject(**kwargs):
        return {"confirmed": False, "reasoning": "no", "confidence": 0.9}
    results = await rt.run_filter_for_pipeline(
        candidates=[_cand(rule_code="R1")],
        structured=_empty_structured(),
        rule_map={"R1": _rule()},
        skill_version=_default_filter_version(db),
        call_llm_for_review=reject,
    )
    assert results[0] is None

@pytest.mark.asyncio
async def test_second_active_run_conflicts(db):
    # start_run twice for same report → second raises ChannelLConflict with active_run_id
    ...
```

- [ ] **Step 2: Run — fail**

- [ ] **Step 3: Implement runtime filter + queue/lock**

Move concurrency/timeout logic from `_batch_llm_review` / `_review_single_issue` into runtime. Use skill templates when present; else fall back to `call_llm_for_review`.

`ChannelLConflict` exception with `active_run_id` attribute.

- [ ] **Step 4: Tests pass**

```bash
cd backend && pytest tests/test_channel_l_runtime_filter.py -v --tb=short
```

- [ ] **Step 5: Commit**

```bash
git add backend/app/services/channel_l_runtime.py backend/tests/test_channel_l_runtime_filter.py
git commit -m "$(cat <<'EOF'
feat(channel-l): shared runtime filter path and run ledger

Centralize UFA bypass, concurrency, and per-report active-run lock.
EOF
)"
```

---

### Task 5: Wire pipeline Stage 4 to runtime

**Files:**
- Modify: `backend/app/services/audit_pipeline.py` (Stage 4 ~848–860; remove or thin-wrap `_batch_llm_review`)
- Test: `backend/tests/test_h1_h2_fix.py` (adapt imports if `_batch_llm_review` moves)
- Test: `backend/tests/test_audit_channel_flags.py` wiring assertions

**Interfaces:**
- Consumes: `channel_l_runtime.run_filter_for_pipeline` / `start_run(..., trigger="pipeline")`
- Produces: same persist behavior as today when `effective_llm_review`

Prefer **synchronous await of filter inside pipeline** (pipeline already async Stage 4) using published `filter-non-ufa-issues`, still writing `audit_skill_run` with `trigger=pipeline` for auditability. Do not require 202 HTTP semantics inside pipeline.

- [ ] **Step 1: Update/adapt failing tests** if `_batch_llm_review` is removed — re-point to `run_filter_for_pipeline` or keep thin wrapper:

```python
async def _batch_llm_review(...):
    """Deprecated wrapper — delegates to channel_l_runtime."""
    from .channel_l_runtime import run_filter_for_pipeline
    return await run_filter_for_pipeline(...)
```

Pipeline body when `effective_llm_review`:

```python
review_results = await channel_l_runtime.run_filter_for_pipeline(
    db=db,
    report_id=str(report.id),
    candidates=issue_candidates,
    structured=structured,
    rule_map=rule_map,
    created_by=None,
    trigger="pipeline",
)
```

When not effective: keep today's skip path (all keep).

- [ ] **Step 2: Run regression**

```bash
cd backend && pytest tests/test_h1_h2_fix.py tests/test_audit_channel_flags.py -v --tb=short
```

- [ ] **Step 3: Fix until green**

- [ ] **Step 4: Commit**

```bash
git add backend/app/services/audit_pipeline.py backend/tests/test_h1_h2_fix.py
git commit -m "$(cat <<'EOF'
feat(channel-l): route pipeline Stage 4 through shared runtime

Eliminate a second LLM review loop when automatic L dual-gate is on.
EOF
)"
```

---

### Task 6: Skill CRUD / version / publish / rollback API

**Files:**
- Create: `backend/app/services/channel_l_skills.py`
- Create: `backend/app/schemas/channel_l.py`
- Create: `backend/app/routers/channel_l.py` (skills routes first)
- Modify: `backend/app/main.py`
- Test: `backend/tests/test_channel_l_skills_api.py`

**Interfaces:**
- Produces routes per spec §6.1 with `require_role`:
  - auditor+: list/get published
  - rule_admin+: create, patch, versions, publish, rollback, import, export
- Immutability: PATCH on non-draft version → 409

- [ ] **Step 1: Failing API tests**

```python
def test_auditor_cannot_publish(client, db):
    # create skill as admin/rule_admin fixture; switch to auditor client
    ...
    resp = client.post(f"/api/channel-l/skills/{sid}/versions/{vid}/publish")
    assert resp.status_code in (401, 403)

def test_published_version_immutable(client, db):
    ...
    resp = client.patch(...)  # or post new content onto published vid
    assert resp.status_code == 409

def test_auditor_lists_only_published(client, db):
    ...
```

Use existing `client` / role fixtures from `conftest.py`; add `rule_admin` user if missing.

- [ ] **Step 2: Implement service + router + register**

```python
# main.py
from .routers import channel_l
app.include_router(channel_l.router, prefix="/api", tags=["通道L"])
```

Router prefix internal: `/channel-l/...`.

- [ ] **Step 3: Tests pass**

```bash
cd backend && pytest tests/test_channel_l_skills_api.py -v --tb=short
```

- [ ] **Step 4: Commit**

```bash
git add backend/app/services/channel_l_skills.py backend/app/schemas/channel_l.py \
  backend/app/routers/channel_l.py backend/app/main.py backend/tests/test_channel_l_skills_api.py
git commit -m "$(cat <<'EOF'
feat(channel-l): skill CRUD versioning and publish API

Expose governed audit skills with immutable published versions.
EOF
)"
```

---

### Task 7: Runs HTTP API (always 202) + cancel/list

**Files:**
- Modify: `backend/app/routers/channel_l.py`
- Modify: `backend/app/schemas/channel_l.py`
- Test: `backend/tests/test_channel_l_runs_api.py`

**Interfaces:**
- `POST /api/channel-l/runs` → 202 `{run_id, status, skill_id, skill_version_id, mode, report_id}`
- Conflict → 409 `{detail, active_run_id}`
- `GET /api/channel-l/runs/{run_id}`, `GET /api/channel-l/runs`, `POST .../cancel`
- Background: `asyncio.create_task` / threadpool for `_execute_run` (document chosen approach; prefer asyncio task with its own SessionLocal)

- [ ] **Step 1: Failing tests**

```python
def test_start_run_returns_202(client, db, monkeypatch):
    monkeypatch.setattr("app.services.channel_l_runtime._execute_run", AsyncMock())
    resp = client.post("/api/channel-l/runs", json={
        "report_id": str(report.id),
        "slug": "filter-non-ufa-issues",
    })
    assert resp.status_code == 202
    assert resp.json()["status"] == "queued"

def test_conflict_409(client, db):
    # insert running AuditSkillRun for report
    resp = client.post(...)
    assert resp.status_code == 409
    assert "active_run_id" in resp.json()["detail"] or "active_run_id" in resp.json()
```

- [ ] **Step 2: Implement**

- [ ] **Step 3: Pass**

- [ ] **Step 4: Commit**

```bash
git add backend/app/routers/channel_l.py backend/app/schemas/channel_l.py backend/tests/test_channel_l_runs_api.py
git commit -m "$(cat <<'EOF'
feat(channel-l): async runs API with per-report conflict

Always return 202 queued and reject concurrent runs with 409.
EOF
)"
```

---

### Task 8: Discover mode + `issue_source=channel_l`

**Files:**
- Modify: `backend/app/services/channel_l_runtime.py`
- Modify: `backend/app/services/analytics_metrics.py` (radar dim)
- Modify: `frontend/src/views/audit-workbench/issuePresentation.ts`
- Test: `backend/tests/test_channel_l_runtime_discover.py`
- Test: `frontend/src/views/audit-workbench/__tests__/issuePresentation.spec.ts`

**Interfaces:**
- Discover LLM returns list validated to `issue_candidate_v1` (`title`, `description`, `severity`, `section_id` optional)
- Persist via `persist_pipeline_issues` with `issue_source="channel_l"` when `persist=True` or production published run (try default `persist=False`)
- Dedup: same report title+section approximate → `result_summary.duplicates`, skip insert
- Radar: add `{"label": "通道 L", "issue_sources": ["channel_l"]}`

- [ ] **Step 1: Failing tests**

```python
@pytest.mark.asyncio
async def test_discover_stamps_channel_l(db, monkeypatch):
    async def fake_llm(...):
        return {"issues": [{"title": "T", "description": "D", "severity": "warning", "section_id": "s1"}]}
    ...
    run = await start_and_await_discover(...)
    issues = db.query(AuditIssue).filter_by(report_id=...).all()
    assert issues[0].issue_source == "channel_l"

@pytest.mark.asyncio
async def test_discover_try_default_no_persist(...):
    ...
    assert db.query(AuditIssue).count() == 0
```

Frontend:

```typescript
expect(getIssueSourceLabel('channel_l')).toBe('通道 L / 审文技能')
```

- [ ] **Step 2–4: Implement, pass, commit**

```bash
git commit -m "$(cat <<'EOF'
feat(channel-l): discover mode with channel_l issue_source

Persist skill findings separately from Channel C ai_audit.
EOF
)"
```

---

### Task 9: Robot tools + SSE events

**Files:**
- Create: `backend/app/services/robot_channel_l_tools.py`
- Modify: `backend/app/routers/robot.py`
- Modify: `backend/app/services/robot_service.py` (intent keyword/LLM routing branch)
- Modify: `frontend/src/api/robot.ts`
- Modify: `frontend/src/components/RobotChatPanel.vue`
- Modify: `frontend/src/stores/audit.ts` (if message stream handled there)
- Test: `backend/tests/test_robot_channel_l_sse.py`
- Test: `frontend/src/api/__tests__/robot.spec.ts` (create/extend)

**Interfaces:**
- Tools: `list_audit_skills`, `start_channel_l_run`, `get_channel_l_run`, `cancel_channel_l_run`
- SSE events (JSON data as spec §4.2): `tool_call`, `channel_l_started`, `channel_l_progress`, `channel_l_done` then `chunk` summary then `done`
- Intent: heuristic first (keywords 复核/审一遍/通道L/skill 名) → tool path; require `report_id` bound

Routing sketch in `robot.py` after session event:

```python
if robot_channel_l_tools.looks_like_channel_l_intent(body.message):
    async for event in robot_channel_l_tools.handle_channel_l_chat(...):
        yield event  # already formatted SSE lines
    return
```

`frontend/src/api/robot.ts` extend union:

```typescript
| { type: 'tool_call'; data: ToolCallData }
| { type: 'channel_l_started'; data: ChannelLStartedData }
| { type: 'channel_l_progress'; data: ChannelLProgressData }
| { type: 'channel_l_done'; data: ChannelLDoneData }
```

Parser already forwards unknown `currentEvent` — typing + UI handling needed. Progress: show inline status bubble; on `channel_l_done` keep waiting for `chunk`/`done`.

- [ ] **Step 1: Failing backend SSE contract test** (TestClient stream or unit the generator)

- [ ] **Step 2: Implement tools + router branch + frontend types/UI**

- [ ] **Step 3: Pass tests**

```bash
cd backend && pytest tests/test_robot_channel_l_sse.py -v
cd frontend && npx vitest run src/api/__tests__/robot.spec.ts
```

- [ ] **Step 4: Commit**

```bash
git commit -m "$(cat <<'EOF'
feat(robot): Channel L tool orchestration and SSE progress

Let 审文对话 start shared runtime runs with structured events.
EOF
)"
```

---

### Task 10: Minimal Admin skills UI + API client

**Files:**
- Create: `frontend/src/api/channelL.ts` (with `mapSkill`, `mapRun`, `mapSkillVersion`)
- Modify: `frontend/src/views/AdminView.vue` — new sub-tab「审文技能」under admin (or sibling section): list published/draft (rule_admin), import textarea, link to export
- Do **not** build full Skill IDE (spec out of scope)

**Interfaces:**
- `listSkills`, `importSkillMarkdown`, `exportSkill`, `listRuns(reportId?)`
- snake_case → camelCase only in `channelL.ts`

- [ ] **Step 1: Unit-test mappers**

```typescript
// frontend/src/api/__tests__/channelL.spec.ts
expect(mapSkill({ skill_id: 'x', mode: 'filter', status: 'published' }).skillId).toBe('x')
```

- [ ] **Step 2: Implement API + minimal UI** (table + import button + status badge)

- [ ] **Step 3: `npx vitest run src/api/__tests__/channelL.spec.ts`**

- [ ] **Step 4: Commit**

```bash
git commit -m "$(cat <<'EOF'
feat(frontend): Channel L admin skill list and API client

Minimal viable skill governance UI atop /api/channel-l.
EOF
)"
```

---

### Task 11: End-to-end regression sweep

**Files:** none new unless fixes

- [ ] **Step 1: Backend suite slice**

```bash
cd backend && pytest tests/test_audit_channel_flags.py tests/test_channel_l_*.py \
  tests/test_robot_channel_l_sse.py tests/test_h1_h2_fix.py tests/test_analytics.py -q --tb=line
```

- [ ] **Step 2: Frontend slice**

```bash
cd frontend && npx vitest run src/api/__tests__/channelL.spec.ts \
  src/views/audit-workbench/__tests__/issuePresentation.spec.ts src/api/__tests__/robot.spec.ts
```

- [ ] **Step 3: Manual smoke checklist (document in commit body if fixes needed)**
  1. No `audit_channel_l_enabled` → pipeline skips L
  2. Robot「请用非 UFA 复核技能」→ SSE progress → run row
  3. Discover persist → issue_source `channel_l` in workbench label
  4. Second concurrent run → 409

- [ ] **Step 4: Commit only if fixes**

```bash
git commit -m "$(cat <<'EOF'
test(channel-l): close regression gaps from e2e sweep
EOF
)"
```

---

## Plan Self-Review

| Spec requirement | Task |
|------------------|------|
| L fail-closed + Admin copy + dual gate | Task 1 |
| Three tables + circular FK | Task 2 |
| Markdown Hybrid + seeds `filter-non-ufa-issues` / `discover-section-issues` | Task 3 |
| Shared runtime filter, UFA- bypass, timeout partial, per-report lock | Task 4 |
| Pipeline migrates to runtime | Task 5 |
| Skill CRUD/version/publish/rollback/import/export | Task 6 |
| Runs API always 202 + 409 | Task 7 |
| Discover `channel_l` + radar + labels | Task 8 |
| Robot tools + SSE + RobotChatPanel | Task 9 |
| Minimal Admin skill UI | Task 10 |
| Tests / regression | Tasks 1–11 |
| No Channel A | Global Constraints |
| On-demand independent of auto L flag; `audit_channel_l_ondemand_enabled` | Task 4 |
| On-demand filter no status mutate | Task 4 (§5.1) |

**Placeholder scan:** no TBD/TODO left in task steps; signatures named above.

**Type consistency:** `StartRunRequest`, `channel_l` issue_source, SSE event names, slugs match spec.

---

## Execution Handoff

Plan complete and saved to `docs/superpowers/plans/2026-07-29-channel-l-robot-skills.md`. Two execution options:

**1. Subagent-Driven (recommended)** — dispatch a fresh subagent per task, review between tasks, fast iteration (`superpowers:subagent-driven-development`)

**2. Inline Execution** — execute tasks in-session with `superpowers:executing-plans` and checkpoints

Which approach?
