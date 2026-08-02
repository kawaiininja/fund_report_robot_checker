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
- Pipeline aggregator scoping (spec §7.3-7): `persist_pipeline_issues` diff/replace may eliminate/delete only pipeline-owned sources (`ai_audit` / `data_validator` / `rule`); never eliminate, delete, or overwrite provenance of `channel_l` / `manual` issues; merge-key hit on a foreign-source row → skip that row. Same defensive filter in `merge_issues_to_task`.
- `force_rerun=true` (replace mode = physical delete) requires `rule_admin+` at route layer (spec §7.3-8); others → 403.
- `POST /api/channel-l/runs` always `202` + `{run_id, status:"queued"}`.
- Per report at most one `queued`/`running` L run (non-pipeline triggers) → else `409` + `active_run_id`. `trigger=pipeline` bypasses per-report lock (runs synchronously, no `queued` state).
- The per-report lock must be atomic at the database/distributed-lock layer; a check-then-insert query alone is insufficient under concurrent requests or multiple workers.
- Skill version payload immutable after leaving `draft`.
- `created_by` / `updated_by` are nullable for system/pipeline records, or use one explicit system user; pipeline must never depend on a real request user.
- RBAC: `auditor+` (incl. `fund_accountant`) run published; `rule_admin+` create/iterate/publish/rollback/import; report access → 404 if no access.
- Channel L routes must normalize inaccessible/nonexistent reports to the same 404 response, even though the existing generic data-access helper may return 403 for fund-scope denial.
- Concurrency ≤5; hard timeout ≤300s; partial on timeout.
- Run execution is handled by a dedicated `channel_l_worker` process backed by PostgreSQL; the API process must not use `asyncio.create_task` or FastAPI `BackgroundTasks` for Channel L runs.
- Seeds: publish `filter-non-ufa-issues` and `discover-section-issues`.
- Commit style: `feat(channel-l):` / `fix(channel-l):` / `feat(robot):` / `feat(frontend):`; stage only task files — workspace has unrelated dirty files.
- Backend cwd `backend/`; frontend cwd `frontend/`. Alembic head at plan time: `d33e83d0f00e` (new revision must descend from current head at implement time).

---

## File Map

| Path | Responsibility |
|------|----------------|
| `backend/app/services/audit_pipeline.py` | L fail-closed in `_read_channel_flags`; Stage 4 calls runtime |
| `backend/app/services/channel_l_runtime.py` | **Create** — start/cancel/get run; filter + discover execution |
| `backend/app/services/channel_l_persistence.py` | **Create** — discover append/dedupe persistence; never uses pipeline diff/replace semantics |
| `backend/app/workers/channel_l_worker.py` | **Create** — PostgreSQL queue claim, lease/heartbeat, retry and run execution |
| `docker-compose.prod.yml` | Add `channel-l-worker` service + `--check` healthcheck (Task 8, spec §5.4) |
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
| `backend/app/services/result_aggregator.py` | Scope diff/replace elimination to pipeline-owned sources; skip foreign merge hits (Task 6); reuse for discover persist (no fork) |
| `backend/app/routers/reports.py` | `force_rerun=true` → rule_admin+ gate (Task 6) |
| `frontend/src/api/robot.ts` | New SSE event types |
| `frontend/src/api/channelL.ts` | **Create** — API + `mapXxx` camelCase |
| `frontend/src/components/RobotChatPanel.vue` | Progress/result UI |
| `frontend/src/views/AdminView.vue` | L toggle copy + fail-closed load; minimal skills tab |
| `frontend/src/views/audit-workbench/issuePresentation.ts` | Label for `channel_l` |
| `frontend/src/views/audit-workbench/auditPanelClassification.ts` | Classify `channel_l` findings consistently in the workbench |
| `backend/tests/test_audit_channel_flags.py` | Expect `l=False` default |
| `backend/tests/test_channel_l_*.py` | **Create** — runtime/API/skills/markdown/RBAC |
| `backend/tests/test_persist_pipeline_issues.py` | Extend — aggregator scoping + `force_rerun` RBAC (Task 6) |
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

Existing-config preservation (spec §2.1): no migration or seed inserts `audit_channel_l_enabled` (missing key already means OFF); if the key already exists as `"true"` in production, respect it — never overwrite. The seed script (Task 3) must not touch this key.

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

Add worker fields to `audit_skill_run`: nullable `worker_id`, nullable `lease_until`, `attempt_count` defaulting to 0, and nullable `last_heartbeat_at`. Add migration tests for stale-lease recovery and retry limits.

Also widen `audit_issue.issue_source` from `String(20)` to `String(32)` and update column comment to include `channel_l`:

```python
# In the same migration
op.alter_column('audit_issue', 'issue_source', type_=sa.String(32),
                comment='rule / data_validator / ai_audit / channel_l / manual')
```

Add the provenance column `audit_issue.skill_run_id` (spec §7.3-9, P0) in the same migration, **after** the three tables are created:

```python
op.add_column('audit_issue', sa.Column('skill_run_id', sa.UUID(), nullable=True))
op.create_foreign_key('fk_audit_issue_skill_run_id', 'audit_issue', 'audit_skill_run',
                      ['skill_run_id'], ['id'], ondelete='SET NULL')
op.create_index('ix_audit_issue_skill_run_id', 'audit_issue', ['skill_run_id'])
```

Run-retention deletes null this column via the FK, never cascade-delete issues; historical rows stay NULL (no backfill). Update `models.py` with the matching nullable column.

Update `models.py` accordingly:

```python
issue_source: Mapped[str | None] = mapped_column(String(32))  # rule / data_validator / ai_audit / channel_l / manual
```

Make `created_by` / `updated_by` nullable (or use the explicit system principal consistently), and add migration coverage for the circular foreign key, `issue_source` width, CHECK constraints, and downgrade/upgrade behavior on PostgreSQL.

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

Import validation must enforce the spec §3.2 length limits before any write: `name` ≤128, `description` ≤5000, `title` ≤128, `system_prompt` ≤10,000, `user_prompt_template` ≤10,000, `changelog` ≤2,000 chars, serialized `config` ≤16 KB, and the uploaded Markdown file ≤64 KB total. Any violation → reject the whole payload (`ValueError` → 400 at the API layer) naming the offending field; never truncate-and-write. Add a test that an oversized `system_prompt` is rejected.

Validation beyond length (spec §3.2 / §3.2.1, locked): import must also validate config structure (`scope` / `llm` / `filter` / `discover` keys with expected types), reject unknown payload fields, and enforce the placeholder whitelist per mode — filter: `{{issue_title}}`, `{{issue_description}}`, `{{section_text}}`, `{{rule_description}}`; discover: `{{report_meta}}`, `{{section_bundle}}`, `{{existing_issues_summary}}`. An unknown `{{...}}` placeholder or an unexpected field → reject the whole payload (`ValueError` → 400) naming the offender. Add tests: unknown placeholder rejected; unknown frontmatter/config field rejected.

Config caps (spec §3.2 / §5.5, locked): `config.llm.temperature` / `max_tokens` / `per_item_timeout_sec` may tune below system limits but never above (hard caps: per-item timeout and total timeout ≤300s, `max_tokens` within the audit-client ceiling). Over-cap values → reject 400 naming the field at authoring time (import/create/iterate/publish); do not silently clamp. The runtime enforces the same caps defensively at execution.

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
    structured: Any = None          # pipeline-only (run_filter_for_pipeline); on-demand runs rebuild context from DB in the worker
    rule_map: dict | None = None    # pipeline-only; on-demand runs re-resolve rules from DB
    # NOTE: no progress callback — execution lives in the channel_l_worker process;
    # progress reaches SSE via `progress` JSONB polling (Task 10), not in-process callbacks.

async def start_run(db, req: StartRunRequest) -> AuditSkillRun
    # inserts queued row only; enforces ondemand flag + per-report lock;
    # returns run (status "queued") — execution happens exclusively in channel_l_worker (Task 8)

async def get_run(db, run_id: str) -> AuditSkillRun | None
async def cancel_run(db, run_id: str, user_id: str) -> AuditSkillRun
async def list_runs(db, *, report_id=None, status=None, limit=50) -> list[AuditSkillRun]

async def run_filter_for_pipeline(
    db,  # Session — writes audit_skill_run(trigger=pipeline)
    report_id: str,
    candidates: list,
    structured: Any,
    rule_map: dict,
    created_by: str | None = None,
    trigger: str = "pipeline",
    skill_version: AuditSkillVersion | None = None,
    call_llm_for_review = None,
) -> list[dict]
    # Creates audit_skill_run(trigger=pipeline, status=running) — no queued state.
    # Returns same shape as today's _batch_llm_review results list.
    # Does NOT check per-report active lock (pipeline bypass).
```

Filter rules per spec §5.1. Read `audit_channel_l_ondemand_enabled` for non-pipeline triggers (missing → True). Pipeline trigger skips that key (already gated by dual flag).

Scope truncation (spec §3.2.1, locked): when candidates exceed `config.scope.max_candidates`, sort by `severity` (`danger` > `warning` > `info`) then `created_at` ascending, truncate to the limit, and record `truncated: true` plus the dropped count in `result_summary`.

On-demand `ai_suggestion` writes must be idempotent (spec §5.1): strip any existing `[通道L…]` prefix before appending the new one, so repeated runs never stack prefixes. Add a test that two consecutive runs leave exactly one prefix.

Cost observability (spec §7.1, locked): every run records `llm_calls` (LLM call count) and `token_usage` (`prompt`/`completion` tokens, when the client exposes them) in `result_summary`. Applies to both filter and discover paths.

Run logging (spec §7.1): every run logs `run_id`, `skill_version_id`, `report_id`, elapsed time, and per-item success/failure counts; never write full report text into info-level logs.

Failure error codes (spec §7.1 / §5.5, locked): missing LLM key → run `failed` with error code `llm_key_missing` (API surfaces 503/422 with a clear message; the pipeline dual-gate path keeps today's "skip review, keep issues" behavior); worker-side circuit breaker open → run `failed` with error code `circuit_open`, and the robot `chunk` says so plainly. The breaker is process-local: API (including pipeline Stage 4) and `channel_l_worker` processes count and trip independently; `/api/health` reflects only the API process; no shared breaker state via Redis/DB.

The runtime must expose one resolver for persisted issues (`rule_id → Rule.code`, then `unified_rule_id → UnifiedRule.code` where applicable) so UFA bypass is based only on a real `UFA-` business code. It must not treat `data_validator` or a UUID as evidence of UFA. Unresolvable rule codes are never assumed to be UFA. UFA bypass is unconditional (spec §3.2.1, locked): the runtime bypasses `UFA-` prefixed codes even when `config.scope.skip_ufa` is `false`.

The non-pipeline executor must use its own `SessionLocal`; it must not retain the request-scoped session after returning 202. Startup recovery must mark stale `running` records failed or requeue them according to the chosen execution policy.

The executor is the standalone `channel_l_worker`, not an API-process task. Claim queued rows with PostgreSQL `FOR UPDATE SKIP LOCKED`, set `running` and lease fields in the same transaction, heartbeat during execution, and requeue or fail expired leases according to `attempt_count`.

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

@pytest.mark.asyncio
async def test_pipeline_trigger_bypasses_lock(db, monkeypatch):
    """Pipeline run does not block on existing active on-demand run."""
    # Insert a running AuditSkillRun(trigger='api') for report
    # run_filter_for_pipeline for same report should succeed (no conflict)
    ...

@pytest.mark.asyncio
async def test_ondemand_ignores_pipeline_running(db, monkeypatch):
    """On-demand start_run should not count pipeline running records as active."""
    # Insert a running AuditSkillRun(trigger='pipeline') for report
    # start_run(trigger='robot') for same report should succeed (no conflict)
    ...
```

- [ ] **Step 2: Run — fail**

- [ ] **Step 3: Implement runtime filter + queue/lock**

Move concurrency/timeout logic from `_batch_llm_review` / `_review_single_issue` into runtime.

LLM call path (spec §2.3, locked — rendering and calling live only in the runtime; callers never see prompts):

1. `user_prompt_template` non-empty → runtime renders it against the §3.2.1 placeholder whitelist, sends `system_prompt` as the system message and the rendered template as the user message, and calls `get_audit_client().chat_json()` **directly** — not via `call_llm_for_review`.
2. `user_prompt_template` empty/missing → thin fallback to `call_llm_for_review`'s existing default prompt (reuse without changing its signature).
3. Both paths share the same cross-cutting layer: `_sanitize_untrusted_text` on untrusted input, `temperature` / `max_tokens` / `per_item_timeout_sec` from `config.llm` capped at system limits, the concurrency semaphore + 300s total timeout, and the circuit breaker.
4. `call_llm_for_review`'s signature is frozen — never add a `system_prompt` parameter. Template rendering has exactly one entry point (the runtime), so robot and pipeline can never grow separate prompt loops.

`ChannelLConflict` exception with `active_run_id` attribute.

Per-report lock: query `audit_skill_run` for `status IN ('queued','running') AND trigger IN ('robot','api')` — pipeline trigger is excluded from lock check. `run_filter_for_pipeline` creates run with `status='running'` directly (no queued).

Read `audit_channel_l_ondemand_enabled` for non-pipeline triggers (missing → True). Also expose it in `/api/health` response:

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

**Skill version governance (spec §2.3, locked):** the pipeline binds `filter-non-ufa-issues` to a **fixed system version ID** recorded as a code/config constant (e.g. `PIPELINE_FILTER_SKILL_VERSION_ID`), not to the floating `published_version_id` pointer. Upgrading the pipeline to a newer skill version is an explicit code/config change; ordinary skill publish/rollback must never implicitly change production audit behavior. Every pipeline run records the actual `skill_version_id` executed in `audit_skill_run`.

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

### Task 6: Aggregator issue_source scoping + force_rerun RBAC (spec §7.3-7/8, P0)

**Files:**
- Modify: `backend/app/services/result_aggregator.py` (`persist_pipeline_issues` ~L60-99; `merge_issues_to_task` ~L131/150/173-175)
- Modify: `backend/app/routers/reports.py` (`trigger_audit` ~L451-488, force_rerun gate)
- Test: `backend/tests/test_persist_pipeline_issues.py` (extend)

**Interfaces:**
- Pipeline-owned sources: `_PIPELINE_OWNED_SOURCES = ("ai_audit", "data_validator", "rule")` — the only sources eligible for elimination/delete in diff/replace.
- diff: only pipeline-owned `待处理` issues eligible for 「已消除」; `channel_l` / `manual` untouched.
- replace: `delete()` scoped with `.filter(AuditIssue.issue_source.in_(_PIPELINE_OWNED_SOURCES))`.
- Merge-key hit on a foreign-source row: skip the row entirely — no `issue_source` / `highlight_pos` / provenance overwrite; count as `skipped_foreign` in return value or log.
- `merge_issues_to_task`: same filter (dead code today; defense against future re-wiring).
- `POST /reports/{report_id}/audit`: `force_rerun=true` requires rule_admin+ (rank ≥ 3), else 403 `FORCE_RERUN_FORBIDDEN`. Endpoint keeps `require_role("admin", "reviewer")`; the force_rerun check is an inline rank comparison on `current_user`.

**Why here:** must land before Task 9 (discover persists `channel_l` issues) — otherwise the first pipeline re-run after discover would mark skill findings 「已消除」.

- [ ] **Step 1: Write the failing tests**

```python
def test_diff_does_not_eliminate_foreign_source_issues(db):
    r = _report(db)
    # seed one channel_l and one manual issue, both status=待处理
    persist_pipeline_issues(db, r.id, [], mode="diff")  # pipeline detects nothing
    statuses = {i.issue_source: i.status for i in db.query(AuditIssue).filter_by(report_id=r.id)}
    assert statuses["channel_l"] == "待处理"
    assert statuses["manual"] == "待处理"

def test_diff_still_eliminates_pipeline_owned(db):
    # ai_audit issue not re-detected → 已消除 (existing behavior preserved)
    ...

def test_replace_deletes_only_pipeline_owned(db):
    # seed channel_l + data_validator rows; mode="replace" → channel_l survives
    ...

def test_merge_hit_on_foreign_issue_preserves_provenance(db):
    # channel_l issue shares merge key with incoming pipeline candidate
    # → row keeps issue_source="channel_l", highlight_pos untouched
    ...

def test_force_rerun_requires_rule_admin(client, db):
    # reviewer token + force_rerun=true → 403
    # rule_admin token + force_rerun=true → not 403
    ...
```

- [ ] **Step 2: Run — expect fail**

```bash
cd backend && pytest tests/test_persist_pipeline_issues.py -v --tb=short
```

- [ ] **Step 3: Implement scope filters + RBAC gate**

In `persist_pipeline_issues`: scope both the replace `delete()` and the diff elimination loop to `_PIPELINE_OWNED_SOURCES`; in the merge branch, when the key hits an existing row whose `issue_source` is not pipeline-owned, skip it. Apply the same owned-source filter to `merge_issues_to_task`. In `trigger_audit`: after `require_report_access`, if `body and body.force_rerun` and user rank < rule_admin → raise 403.

- [ ] **Step 4: Tests pass + existing aggregator tests stay green**

Existing `test_persist_pipeline_issues.py` cases use pipeline-owned sources (`rule`), so `test_replace_mode_clears_all` etc. remain valid unchanged.

- [ ] **Step 5: Commit**

```bash
git add backend/app/services/result_aggregator.py backend/app/routers/reports.py \
  backend/tests/test_persist_pipeline_issues.py
git commit -m "$(cat <<'EOF'
fix(channel-l): scope pipeline issue elimination to pipeline-owned sources

Prevent diff/replace from eliminating or deleting channel_l/manual
issues or overwriting their provenance; gate force_rerun to rule_admin+.
EOF
)"
```

---

### Task 7: Skill CRUD / version / publish / rollback API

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
- Payload validation (spec §3.2, locked): create/iterate/publish enforce the same validation as Markdown import (Task 3) — length limits, config structure, placeholder whitelist, unknown-field rejection — over-limit/invalid → 400 naming the field, whole payload rejected, no truncate-and-write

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

Lifecycle state machine (spec §3.4, locked — implement exactly):

- States: `draft` (the only editable state) → `try` (content frozen once any try run exists) → `published` → `superseded` / `rolled_back`. No `try → draft` path; changes to a frozen version always create a new higher `version`.
- Publish: target version → `published`; the previous production version → `superseded`; write `audit_skill.published_version_id` and `status=published`.
- Rollback: target may be any historical `published` / `superseded` / `rolled_back` version of the same skill; target → `published` (`published_at` refreshed to the rollback time, changelog records "rollback from v{n}"); the replaced current `published` → `rolled_back`.
- `superseded` and `rolled_back` are behaviorally equivalent (historical read-only, cannot be triggered, valid rollback targets); they differ only in audit meaning (`superseded` = replaced by a new publish, `rolled_back` = replaced by a rollback).
- Multiple `try` versions may coexist; creating a new version never changes existing `try` states. Skill `archived` → all historical versions read-only.
- Concurrency: publish/rollback/next-version allocation run in a **single transaction** — `SELECT ... FOR UPDATE` on the `audit_skill` row → re-read state inside the lock → validate the target belongs to this skill and is in a legal state → update the replaced version → update the target version → write the pointer. A target that is no longer legal after the in-lock re-read → 409. The unique `(skill_id, version)` constraint is the final concurrency guard.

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

### Task 8: Runs HTTP API (always 202) + cancel/list

**Files:**
- Modify: `backend/app/routers/channel_l.py`
- Modify: `backend/app/schemas/channel_l.py`
- Create: `backend/app/workers/channel_l_worker.py`
- Modify: `docker-compose.prod.yml` (add `channel-l-worker` service, spec §5.4)
- Test: `backend/tests/test_channel_l_runs_api.py`
- Test: `backend/tests/test_channel_l_worker.py`

**Interfaces:**
- `POST /api/channel-l/runs` → 202 `{run_id, status, skill_id, skill_version_id, mode, report_id}`
- Conflict → 409 `{detail, active_run_id}`
- `GET /api/channel-l/runs/{run_id}`, `GET /api/channel-l/runs`, `POST .../cancel`
- `skill_version_id` in the run request is honored only for `rule_admin+` (try runs, spec §3.4); the route layer returns 403 when a lesser role passes it — do not rely on the `StartRunRequest` comment as the enforcement point.
- Background execution: persist `queued` before returning 202. The dedicated `channel_l_worker` claims jobs from PostgreSQL with `FOR UPDATE SKIP LOCKED`, uses a fresh `SessionLocal`, records terminal exceptions, heartbeats its lease, and recovers queued/stale-running rows. No API-process task is used.
- Cancel cooperation (spec §4.3, locked): `cancel` only sets `cancelled` — no process kill. Claim pre-check never executes a `queued` row already `cancelled`; during `running`, the worker re-reads run status on every item loop and lease heartbeat, stops dispatching new LLM calls on `cancelled`, keeps completed items, and writes terminal `cancelled` (worst-case latency one per-item cycle).
- On-demand kill-switch (spec §5.5-4, locked): at claim time the worker re-reads `audit_channel_l_ondemand_enabled`; if disabled, the claimed `queued` run goes straight to `failed` with error code `ondemand_disabled` (no hang). `running` runs are not interrupted.
- Run retention (spec §5.5, locked): the worker's startup-recovery tick plus an hourly tick delete `audit_skill_run` rows older than 180 days, always keeping the newest ≥20 runs per report; `audit_issue.skill_run_id` is nulled by `ON DELETE SET NULL`, issues are never cascade-deleted.
- Compose delivery (spec §5.4, locked): `docker-compose.prod.yml` gains a `channel-l-worker` service — same `build: ./backend` image, `command: python -m app.workers.channel_l_worker`, `depends_on: [postgres]` (not api), `restart: unless-stopped`, env reusing `DATABASE_URL` / `LLM_API_KEY`, replicas as the throughput knob, and a `healthcheck` running `python -m app.workers.channel_l_worker --check` (exits 0 when DB + config are reachable; no HTTP endpoint).

- [ ] **Step 1: Failing tests**

```python
def test_start_run_returns_202(client, db, monkeypatch):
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

Worker tests must verify: two workers cannot claim the same row; claim sets lease fields atomically; expired leases are requeued or failed according to retry limit; terminal exceptions are persisted as `failed`; a `queued` run cancelled before claim is never executed; a `running` run cancelled mid-loop stops dispatching new items and lands on `cancelled`; claim with `audit_channel_l_ondemand_enabled=false` fails the run with `ondemand_disabled`; the retention tick deletes runs older than 180 days while keeping ≥20 per report.

- [ ] **Step 2: Implement**

- [ ] **Step 3: Pass**

- [ ] **Step 4: Commit**

```bash
git add backend/app/routers/channel_l.py backend/app/schemas/channel_l.py backend/app/workers/channel_l_worker.py \
  backend/tests/test_channel_l_runs_api.py backend/tests/test_channel_l_worker.py
git commit -m "$(cat <<'EOF'
feat(channel-l): async runs API with per-report conflict

Always return 202 queued and reject concurrent runs with 409.
EOF
)"
```

---

### Task 9: Discover mode + `issue_source=channel_l`

**Files:**
- Modify: `backend/app/services/channel_l_runtime.py`
- Create: `backend/app/services/channel_l_persistence.py`
- Modify: `backend/app/services/analytics_metrics.py` (radar dim)
- Modify: `frontend/src/views/audit-workbench/issuePresentation.ts`
- Test: `backend/tests/test_channel_l_runtime_discover.py`
- Test: `frontend/src/views/audit-workbench/__tests__/issuePresentation.spec.ts`
- Modify/Test: `frontend/src/views/audit-workbench/auditPanelClassification.ts` and its existing classification tests

**Interfaces:**
- Context assembly (spec §5.2, locked — do not improvise): on-demand sections rebuilt from `report.parsed_structure` + `report.raw_text` (both empty → run `failed`, error code `report_not_parsed`); `{{report_meta}}` one line ≤200 chars; `{{section_bundle}}` = `## {章节标题}\n{正文}` per selected chapter, body sanitized via `_sanitize_untrusted_text` and truncated to 3000 chars, chapters in report order, total budget 60,000 chars (drop trailing whole chapters, record count in `result_summary.warnings`); `{{existing_issues_summary}}` = all non-`已消除` issues of **every** `issue_source`, newest 100 by `created_at` desc, rendered `- [{severity}] {title}（{section}）` with title ≤100 chars, total budget 10,000 chars (drop oldest first).
- Injection guard (spec §5.2-5, locked): each chapter body wrapped in `【章节开始】`/`【章节结束】`, the issues summary wrapped in `【已有问题开始】`/`【已有问题结束】`; runtime unconditionally prepends the untrusted-material guard directive (aligned with `call_llm_for_review`'s existing safety wording) to the rendered system prompt — skill authors cannot disable it.
- Discover LLM returns a list validated per `issue_candidate_v1` (spec §3.2.1, locked): required `title` (1–500 chars), `description` (1–2000), `severity` ∈ {`danger`, `warning`, `info`}; optional `section` (≤100, set NULL and record a `result_summary.warnings` entry when it cannot map to a report chapter) and `evidence_quote` (≤500, verbatim quote). Unknown fields rejected; an item failing validation is dropped and counted in `result_summary.rejected_count`; all items failing → run `failed`.
- Persist via a new Channel L append/dedupe helper with `issue_source="channel_l"` when `persist=True` or production published run (try default `persist=False`); do not call `persist_pipeline_issues(mode="diff"/"replace")`, because that would mark unrelated existing issues as eliminated.
- Provenance (spec §5.2 / §7.3-9, locked): every persisted finding writes the independent column `audit_issue.skill_run_id` (added in Task 2); the run row carries `skill_id` / `skill_version_id`. **Never** store provenance in `highlight_pos`.
- Dedup (spec §5.2, locked v1): same `report_id`, normalized (trim + case-fold) `title` exact-equal AND `section` equal → mark `duplicate_of` in `result_summary`, skip insert by default (configurable).
- Cost observability: same as Task 4 — `result_summary` records `llm_calls` + `token_usage`.
- Radar: add `{"label": "通道 L", "issue_sources": ["channel_l"]}`

- [ ] **Step 1: Failing tests**

```python
@pytest.mark.asyncio
async def test_discover_stamps_channel_l(db, monkeypatch):
    async def fake_llm(...):
        return {"issues": [{"title": "T", "description": "D", "severity": "warning", "section": "s1", "evidence_quote": "原文引用"}]}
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

### Task 10: Robot tools + SSE events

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
- Intent: heuristic first (keywords 复核/审一遍/通道L/skill 名) → candidate tool path, then distinguish explain/list/start/get/cancel intents; require `report_id` bound for execution. “通道 L 是什么” must not start a run, and discover requires explicit confirmation.
- Confirmation protocol (spec §6.3, locked): SSE stays one-way server→client — no new interactive event types. Before any discover `start_run` the robot sends a `chunk` naming the skill, scope, and estimated candidate count, then waits; only an explicit affirmative in the user's **next message** (是/确认/开始 etc.) triggers the run. Denial or no timely confirmation → do not start. `thinking` may cover lightweight steps ("正在选择技能") but never replaces the structured `channel_l_*` events.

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

Cross-process progress (spec §4.3, locked): the worker writes `progress` JSONB at most once per item (same transaction as the lease heartbeat, or a short follow-up transaction). The robot SSE handler runs in the API process and learns progress **only** by polling the `audit_skill_run` row — after emitting `channel_l_started` it polls `status`/`progress` every **2s**, pushes `channel_l_progress` only when `progress` changed (no empty events), and on a terminal status (`succeeded`/`partial`/`failed`/`cancelled`) pushes `channel_l_done` and stops. Polling caps at **10 minutes** per SSE connection, then pushes one `channel_l_progress` ("任务仍在执行，请稍后查询") and stops — the client continues via `GET /api/channel-l/runs/{run_id}`. A failed poll read is skipped without breaking the stream; **3 consecutive failures** push a notice and stop polling. No PostgreSQL `LISTEN/NOTIFY`, no Redis pub/sub.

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

### Task 11: Minimal Admin skills UI + API client

**Files:**
- Create: `frontend/src/api/channelL.ts` (with `mapSkill`, `mapRun`, `mapSkillVersion`)
- Modify: `frontend/src/views/AdminView.vue` — new sub-tab「审文技能」under admin (or sibling section): list published/draft (rule_admin), import textarea, link to export
- Do **not** build full Skill IDE (spec out of scope)

**Interfaces:**
- `listSkills`, `importSkillMarkdown`, `exportSkill`, `listRuns(reportId?)`
- snake_case → camelCase only in `channelL.ts`
- Admin 审核通道 Tab: add `audit_channel_l_ondemand_enabled` sub-toggle under channel L checkbox, copy: 「允许审文机器人按需触发通道 L（独立于自动管线开关）」, default checked (missing key = true), read/write via existing `system_config` API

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

### Task 12: End-to-end regression sweep

**Files:** none new unless fixes

- [ ] **Step 1: Backend suite slice**

```bash
cd backend && pytest tests/test_audit_channel_flags.py tests/test_channel_l_*.py \
  tests/test_robot_channel_l_sse.py tests/test_h1_h2_fix.py tests/test_analytics.py \
  tests/test_persist_pipeline_issues.py -q --tb=line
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
  5. Worker restart/recovery → queued/stale-running run reaches a deterministic terminal or requeued state
  6. Two workers cannot claim the same queued run
  7. Pipeline re-run (diff) with `channel_l`/`manual` issues present → foreign issues untouched; `force_rerun=true` as reviewer → 403, as rule_admin → allowed
  8. Cancel a queued run → worker never executes it; cancel a running run → lands on `cancelled` within one per-item cycle
  9. `docker-compose.prod.yml` up → `channel-l-worker` container healthy (`--check` passes) and drains a queued run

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
| Aggregator diff/replace scoped to pipeline-owned sources; no provenance overwrite (spec §7.3-7) | Task 6 |
| `force_rerun` restricted to rule_admin+ (spec §7.3-8) | Task 6 |
| Skill CRUD/version/publish/rollback/import/export | Task 7 |
| Runs API always 202 + 409 | Task 8 |
| Discover `channel_l` + radar + labels | Task 9 |
| Robot tools + SSE + RobotChatPanel | Task 10 |
| Minimal Admin skill UI | Task 11 |
| Tests / regression | Tasks 1–12 |
| No Channel A | Global Constraints |
| On-demand independent of auto L flag; `audit_channel_l_ondemand_enabled` | Task 4 (runtime read) + Task 11 (Admin UI sub-toggle + health) |
| On-demand filter no status mutate | Task 4 (§5.1) |
| Pipeline trigger bypasses per-report lock | Task 4 (lock query excludes `trigger=pipeline`) |
| `issue_source` expand String(32) | Task 2 (migration `alter_column`) |
| Discover append/dedupe without eliminating unrelated issues | Task 9 (Channel L persistence helper) |
| Persisted-issue UFA bypass resolves business rule code | Task 4 (rule resolver) |
| Workbench classifies `channel_l` consistently | Task 9 (`auditPanelClassification.ts`) |
| 202 execution does not retain request DB session | Task 8 (fresh `SessionLocal` + recovery) |
| Durable execution without API-process task | Task 8 (`channel_l_worker` + PostgreSQL claim/lease) |
| Worker restart and retry limit | Task 8 (lease recovery tests) |
| `audit_issue.skill_run_id` provenance column + `ON DELETE SET NULL` (spec §7.3-9) | Task 2 (migration) + Task 9 (writes) |
| Payload length limits, over-limit 400 whole-payload reject (spec §3.2) | Task 3 (import) + Task 7 (CRUD) |
| Lifecycle state machine — `superseded`/`rolled_back` semantics, rollback target any historical state, single-tx skill-row lock + 409, try coexistence (spec §3.4) | Task 7 |
| LLM call path — template render → direct `chat_json`, empty-template fallback, `call_llm_for_review` signature frozen (spec §2.3) | Task 4 |
| `max_candidates` truncation — severity/`created_at` sort + `truncated` flag (spec §3.2.1) | Task 4 |
| Placeholder whitelist + unknown-field rejection (spec §3.2 / §3.2.1) | Task 3 (import) + Task 7 (CRUD) |
| Pipeline skill version governance — fixed system version ID (spec §2.3) | Task 5 |
| `ai_suggestion` prefix idempotency (spec §5.1) | Task 4 |
| Cancel worker cooperation (spec §4.3) | Task 8 (claim/heartbeat checks + tests) |
| Ondemand-disabled claim → `failed(ondemand_disabled)`; run retention 180d + ≥20/report (spec §5.5) | Task 8 (worker ticks) |
| Compose `channel-l-worker` service + `--check` healthcheck (spec §5.4) | Task 8 |
| SSE progress via 2s DB polling, 10min cap, 3-failure stop, no LISTEN/NOTIFY/Redis (spec §4.3) | Task 10 |
| Discover context assembly budgets + injection guard (spec §5.2) | Task 9 |
| `issue_candidate_v1` full 5-field schema + constraints + `rejected_count` (spec §3.2.1) | Task 9 |
| `llm_calls` / `token_usage` cost observability (spec §7.1) | Task 4 + Task 9 |
| Config caps reject-over-limit at authoring (spec §3.2 / §5.5) | Task 3 (import) + Task 7 (CRUD) |
| `skip_ufa` unconditional UFA bypass (spec §3.2.1) | Task 4 |
| Error codes `llm_key_missing` / `circuit_open`; process-local breaker (spec §7.1 / §5.5) | Task 4 |
| Run logging fields, no full report text in info logs (spec §7.1) | Task 4 |
| Discover confirmation protocol — `chunk` preview + next-message consent (spec §6.3) | Task 10 |
| Existing `audit_channel_l_enabled=true` never overwritten (spec §2.1) | Task 1 |
| `skill_version_id` rule_admin gate enforced at route layer (spec §3.4) | Task 8 |

**Placeholder scan:** no TBD/TODO left in task steps; signatures named above.

**Type consistency:** `StartRunRequest`, `channel_l` issue_source, SSE event names, slugs match spec.

---

## Execution Handoff

Plan complete and saved to `docs/superpowers/plans/2026-07-29-channel-l-robot-skills.md`. Two execution options:

**1. Subagent-Driven (recommended)** — dispatch a fresh subagent per task, review between tasks, fast iteration (`superpowers:subagent-driven-development`)

**2. Inline Execution** — execute tasks in-session with `superpowers:executing-plans` and checkpoints

Which approach?
