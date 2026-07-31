# Channel C Configurable Rules Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make Channel C (文字 AI 审核) dimensions, section requirements, banned words, prompt segments, and exec params configurable via DB + RulesView「文字审核」Tab; save triggers hot-reload through shared `ruleset_revision`; keep safety constraints and JSON output schema code-locked.

**Architecture:** Three dedicated tables (`text_audit_rule` / `text_audit_prompt_segment` / `text_audit_config`) as single source of truth (方案 A — not UnifiedRule). `text_audit_config_service` merges global + per-`report_type` overrides into an immutable `TextAuditSnapshot` (process cache keyed by canonical report type + revision). `prompt_assembler` is a pure function that builds section/cross-check prompts from the snapshot with a fixed 7-segment skeleton. `text_auditor` and `audit_pipeline` consume one snapshot per audit run. Writes bump shared `ruleset_revision` in the same txn as `config_change_log`, then `broadcast_reload` after commit; `_do_reload` clears Channel C cache alongside UFA reload.

**Tech Stack:** FastAPI + SQLAlchemy 2 + Alembic + pytest; Vue 3 `<script setup lang="ts">` + Vitest; existing `_increment_ruleset_revision` / `broadcast_reload` / `ConfigChangeLog`.

**Spec:** `docs/superpowers/specs/2026-07-30-channel-c-configurable-rules-design.md`

## Global Constraints

- Do **not** touch UnifiedRule / Channel A / Channel L skill tables. Channel L prompts stay out of this config surface.
- `TEXT-CROSS-001` rule entry stays **code-locked** (not in `text_audit_rule`). Only `cross_check_instruction` segment + `cross_check_max_sections` / `cross_check_excerpt_chars` are configurable; no UI enable/disable for that rule.
- Dimension codes whitelist (exactly 5): `disclosure_completeness` / `text_compliance` / `risk_disclosure` / `format_norm` / `semantic_consistency`. No new dimension codes via API. **PUT may not change `code`** on existing dimension rows — only `name` / `content` / `default_severity` / `enabled` / `sort_order` (spec §3.6).
- Section codes whitelist (exactly 7): `sec1`…`sec7`. Match with **exact** `section_id == code`. Drop the old `_get_relevant_rules` `startswith(key.replace("sec",""))` dead branch (for standard `secN` IDs from `docx_parser` it never fired; exact `==` already did the work). Do **not** document this as fixing a `sec10`→`sec1` false positive under `secN` IDs — that path does not occur. Exact match is intentional: `sec3.1` / `sec10` miss and fall back to generic disclosure hint (same as today). **PUT may not change `code`** on section rows (content/enabled/sort/name only).
- Banned-word `code` is free-form (the word itself).
- Canonical `report_type` values only: `''` (global), `annual`, `semi`, `quarterly`. Never store NULL for scope columns — use `''`. Normalize Chinese / `q1`–`q4` before write/read per spec §3.6 (`normalize_report_type`: strip whitespace; English case-insensitive).
- Prompt freedom: structured segment assembly only. Safety block + output JSON schema + section body injection are code-locked; placeholder whitelist per `segment_key`.
- Write paths require non-empty `reason` + `expected_version` (create may omit version). Optimistic lock mismatch → **409**. Audit log + config write + revision bump in **one DB transaction**; `broadcast_reload` **only after commit**. Broadcast failure → success + warning (30s poll fallback).
- Shared revision channel (no separate Channel C channel). `_do_reload` must also `invalidate()` Channel C snapshot cache (UFA reload as accepted side effect).
- Hot path: `get_snapshot` uses in-memory cache; do not query rule tables per section. One audit run uses one snapshot/revision for all sections + cross-check.
- Fallback / seed: builtin snapshot **== Appendix A == migration seed** (not a verbatim dump of pre-change `_SECTION_AUDIT_RULES`). `sec7` follows Appendix A on purpose (name + fuller content); do **not** copy legacy `影响投资者决策的其他重要信息章节`. Regression parity vs old online prompt is **substring-level only** (role opener / safety / banned words / JSON keys + confidence convention) — full-text equality is impossible under the new 7-segment skeleton.
- Pipeline Channel C findings keep `issue_source="ai_audit"` (unchanged; not `channel_l` / `rule`).
- Prompt-segment type overrides need a create path: **`POST /prompt-segments`** (mirror `POST /rules`: body = segment fields + `reason` + optional `report_type`; whitelist `segment_key`; `dimension_extra` requires whitelisted `dimension_code`). Spec §6 includes this endpoint (PUT-by-id alone cannot create type-scoped copies for「覆盖」UX).
- `GET /preview-prompt`: query is only `report_type` + `section_id`. Inject fixed placeholder title/text into assembler locked segment 5 — module constants `PREVIEW_SECTION_TITLE = "（示例章节标题）"` and `PREVIEW_SECTION_TEXT = "（示例章节正文）"` (optional one-line explanatory placeholder sentence allowed). Do **not** load a real report; preview and audit share `build_section_prompt`, differ only in title/text source.
- `PUT /exec-params`: treat each `(key, report_type)` row as its own optimistic-lock unit — request carries per-key `expected_version` (e.g. `updates: [{key, value, expected_version}]`); any mismatch → 409 for the whole request (single txn).
- RBAC: GET/preview → `require_role("auditor")`（层级门槛 1 → **所有已登录系统角色可读**，含 `fund_accountant`；非「审核岗隔离」）。POST/PUT/DELETE/reload → `require_role("rule_admin")`（admin via hierarchy）。Frontend hides write controls below `rule_admin`.
- Alembic: new revision must descend from **current** head at implement time (plan-time head was `d33e83d0f00e`; verify with `alembic heads`). Never edit already-applied migrations.
- Commit style: `feat(channel-c):` / `fix(channel-c):` / `feat(frontend):`. Stage **only** task files — workspace has unrelated dirty files.
- Backend cwd `backend/`; frontend cwd `frontend/`.

---

## File Map

| Path | Responsibility |
|------|----------------|
| `backend/app/models/models.py` | Add `TextAuditRule` / `TextAuditPromptSegment` / `TextAuditConfig`; extend `ConfigChangeLog` with `revision_before` / `revision_after` |
| `backend/alembic/versions/<rev>_text_audit_config_tables.py` | **Create** — 3 tables + unique constraints + seed Appendix A + CCL revision columns |
| `backend/app/services/prompt_assembler.py` | **Create** — pure `build_section_prompt` / `build_cross_check_prompt` |
| `backend/app/services/text_audit_config_service.py` | **Create** — normalize, merge, snapshot cache, invalidate, builtin fallback, write helpers + audit |
| `backend/app/schemas/text_audit_config.py` | **Create** — Pydantic DTOs |
| `backend/app/routers/text_audit_config.py` | **Create** — `/api/text-audit-config/*` |
| `backend/app/main.py` | `include_router(..., prefix="/api/text-audit-config")` |
| `backend/app/services/text_auditor.py` | Thin: delete hardcoded constants; take `snapshot`; use assembler + exec_params |
| `backend/app/services/audit_pipeline.py` | Once per C run: normalize → `get_snapshot` → pass snapshot; confidence threshold from snapshot |
| `backend/app/services/worker_sync_service.py` | `_do_reload` also clears Channel C cache |
| `backend/scripts/seed_page_modules.py` | Add `rules_engine` / `textAudit` module |
| `frontend/src/api/textAuditConfig.ts` | **Create** — API + `mapTextAuditRule` / `mapTextAuditPromptSegment` / `mapTextAuditExecParams` / `mapPromptPreview` |
| `frontend/src/views/RulesView.vue` | New `textAudit` Tab UI |
| `frontend/src/views/__tests__/RulesView.spec.ts` | Expect 6 → 7 tabs |
| `backend/tests/test_text_audit_models.py` | **Create** — ORM / CCL revision columns smoke |
| `backend/tests/test_prompt_assembler.py` | **Create** |
| `backend/tests/test_text_audit_config_service.py` | **Create** |
| `backend/tests/test_text_audit_config_api.py` | **Create** |
| `backend/tests/test_text_auditor_snapshot.py` | **Create** — snapshot wiring + parity with builtin defaults |
| `backend/tests/test_text_audit_integration.py` | **Create** — hot-reload / report_type / txn integrity |
| `frontend/src/api/__tests__/textAuditConfig.spec.ts` | **Create** — mapXxx |

---

### Task 1: ORM models + Alembic migration + seed

**Files:**
- Modify: `backend/app/models/models.py`
- Create: `backend/alembic/versions/<autogen>_text_audit_config_tables.py`
- Test: `backend/tests/test_text_audit_models.py` (**Create**)

**Interfaces:**
- Produces ORM classes matching spec §3.1–§3.3
- Unique constraints:
  - `text_audit_rule(rule_type, code, report_type)`
  - `text_audit_prompt_segment(segment_key, dimension_code, report_type)`
  - `text_audit_config(key, report_type)`
- `report_type` / non-dimension `dimension_code` default `''` (never NULL)
- `ConfigChangeLog.revision_before` / `revision_after`: `Integer` nullable
- Migration **data seed** inserts Appendix A rows (all `report_type=''`)

- [ ] **Step 1: Write failing model smoke test**

```python
# backend/tests/test_text_audit_models.py
from app.models.models import TextAuditRule, TextAuditPromptSegment, TextAuditConfig, ConfigChangeLog

def test_text_audit_tables_exist(db):
    row = TextAuditRule(
        rule_type="dimension",
        code="disclosure_completeness",
        name="法定披露完整性",
        content="检查是否遗漏法律法规要求的必须披露事项",
        default_severity="danger",
        report_type="",
        enabled=True,
        sort_order=1,
        version=1,
    )
    db.add(row)
    db.flush()
    assert row.id is not None
    assert hasattr(ConfigChangeLog, "revision_before")
    assert hasattr(ConfigChangeLog, "revision_after")
```

- [ ] **Step 2: Run — expect fail**

```bash
cd backend && pytest tests/test_text_audit_models.py -v --tb=short
```

- [ ] **Step 3: Add models + migration + seed**

Add three mapped classes near other config models in `models.py` (UUID PK, `DateTime(timezone=True)`, optimistic `version` Integer default 1). Extend `ConfigChangeLog` with:

```python
revision_before: Mapped[int | None] = mapped_column(Integer)
revision_after: Mapped[int | None] = mapped_column(Integer)
```

Then:

```bash
cd backend && alembic revision --autogenerate -m "text_audit_config_tables"
# Edit: ensure UniqueConstraints; report_type server_default ''; seed Appendix A in upgrade()
# Parent revision = current alembic heads (verify; do not assume d33e83d0f00e)
cd backend && alembic upgrade head
```

Seed content (global rows) — copy verbatim from spec Appendix A:

| Table | Count |
|-------|-------|
| `text_audit_rule` dimension | 5 |
| `text_audit_rule` section_requirement | 7 (`sec7` per Appendix A — intentional fuller text vs legacy hardcode) |
| `text_audit_rule` banned_word | 2 (`保证`, `稳赚`) |
| `text_audit_prompt_segment` | 2 (`role_instruction`, `cross_check_instruction`; `dimension_code=''`) |
| `text_audit_config` | 7 keys (0.6 / 6000 / 120 / 60 / 1 / 10 / 500) |

Also seed a code-path note: builtin fallback in Task 3 must match these values so empty-table and seeded behavior are equivalent.

- [ ] **Step 4: Re-run model test — pass**

- [ ] **Step 5: Commit**

```bash
git add backend/app/models/models.py backend/alembic/versions/*text_audit* backend/tests/test_text_audit_models.py
git commit -m "$(cat <<'EOF'
feat(channel-c): add text audit config tables and seed

Introduce dedicated Channel C rule/segment/exec-param tables with
Appendix A defaults and config_change_log revision columns.
EOF
)"
```

---

### Task 2: `prompt_assembler` (pure functions)

**Files:**
- Create: `backend/app/services/prompt_assembler.py`
- Test: `backend/tests/test_prompt_assembler.py` (**Create**)

**Interfaces:**

```python
@dataclass(frozen=True)
class TextAuditSnapshot:
    report_type: str
    revision: int
    dimensions: tuple[...]          # enabled, sorted
    section_requirements: tuple[...]  # enabled
    banned_words: tuple[...]
    prompt_segments: Mapping[str, str]  # segment_key (+ optional dim) → template
    exec_params: Mapping[str, float | int]

def build_section_prompt(snapshot: TextAuditSnapshot, section_id: str, title: str, text: str) -> str: ...
def build_cross_check_prompt(snapshot: TextAuditSnapshot, summaries: str) -> str: ...
def render_segment(template: str, allowed: set[str], values: dict[str, str]) -> str: ...
def validate_segment_placeholders(segment_key: str, template_text: str) -> None:  # raises ValueError
```

Fixed section-prompt order (spec §4.2):

1. `role_instruction` (editable segment)
2. Dimension list (locked title + snapshot dims; optional `dimension_extra` after each dim)
3. Banned-word list (locked title + snapshot words)
4. Safety constraint (**code-locked**)
5. Section title/body (**code-locked** injection)
6. Section-specific requirements (locked title + exact `section_id` match)
7. JSON schema + confidence convention (**code-locked**)

Rules:
- Do **not** use `str.format` on full assembled prompt; replace whitelisted `{...}` tokens one-by-one.
- `role_instruction`: no dynamic placeholders.
- `cross_check_instruction`: only `{section_summaries}`.
- `dimension_extra`: only `{dimension_code}`, `{dimension_name}`, `{dimension_description}`.
- Preview API and runtime must call the **same** functions.

- [ ] **Step 1: Failing unit tests**

Cover at least:
- All 5 dimensions appear when enabled; disabled dim omitted
- Exact `sec3` match injects requirement; `sec3.1` / `sec10` do **not** inherit (same as today's `secN` exact-`==` behavior; not a startswith false-positive story)
- Banned words injected; disabled banned word omitted
- Illegal placeholder in `role_instruction` → `ValueError`
- Locked safety / JSON schema strings always present and not overridable by segments
- Cross-check prompt uses `cross_check_instruction` + locked schema

- [ ] **Step 2: Run — fail (module missing)**

```bash
cd backend && pytest tests/test_prompt_assembler.py -v --tb=short
```

- [ ] **Step 3: Implement assembler**

Keep locked strings as module constants (extract from current `_TEXT_AUDIT_PROMPT` safety + JSON blocks and cross-check opener structure). Put `TextAuditSnapshot` dataclass either in this module or a small `text_audit_types.py` — prefer `prompt_assembler.py` or `text_audit_config_service.py` exporting one shared type (pick one; API + auditor import from the same place).

- [ ] **Step 4: Tests pass**

- [ ] **Step 5: Commit**

```bash
git add backend/app/services/prompt_assembler.py backend/tests/test_prompt_assembler.py
git commit -m "$(cat <<'EOF'
feat(channel-c): add prompt_assembler for Channel C

Pure snapshot-driven prompt builder with locked safety/schema
segments and per-key placeholder whitelists.
EOF
)"
```

---

### Task 3: `text_audit_config_service` (normalize, merge, cache, fallback)

**Files:**
- Create: `backend/app/services/text_audit_config_service.py`
- Test: `backend/tests/test_text_audit_config_service.py` (**Create**)

**Interfaces:**

```python
def normalize_report_type(raw: str | None, *, strict: bool = False) -> str: ...
def get_builtin_snapshot() -> TextAuditSnapshot: ...  # Appendix A / seed equivalent (incl. intentional sec7); revision=0
def get_snapshot(report_type: str) -> TextAuditSnapshot: ...
def invalidate() -> None: ...
def get_cached_revision() -> int | None: ...
```

Merge rules (spec §3.5): for each code/key, type-specific row wins over global; type row `enabled=False` suppresses the global row.

Cache: process-local `{canonical_report_type: (revision, snapshot)}`. On `invalidate()` clear all. Hot path must not hit rule tables when cache warm for current worker revision. Implementation choice (spec §4.1): either (a) cache holds revision from last reload and trust invalidate, or (b) compare `ruleset_revision` without querying rule tables — do **not** claim both “zero DB” and “always SELECT revision” in comments inconsistently. Prefer (a): invalidate on `_do_reload` / explicit reload.

Fallback: if load throws or merged dimensions empty → `get_builtin_snapshot()` + warning log. On transient DB failure after a warm cache exists → keep previous snapshot.

`normalize_report_type` mapping (spec §3.6) — implement exactly (strip whitespace first; English tokens case-insensitive):

| Input | Result |
|-------|--------|
| None / `''` / `global` / `default` | `''` |
| `annual` / `年报` | `annual` |
| `semi` / `中报` / `半年报` | `semi` |
| `quarterly` / `季报` / 一–四季报 / `q1`–`q4` | `quarterly` |
| other + `strict=True` | `ValueError` |
| other + `strict=False` | warn + `''` |

Known quarterly aliases must **not** fall through to unknown. Assert e.g. `normalize_report_type("  Q2  ") == "quarterly"` and `normalize_report_type("ANNUAL") == "annual"`.

- [ ] **Step 1: Failing tests**

```python
def test_normalize_q1_to_quarterly():
    assert normalize_report_type("q1") == "quarterly"
    assert normalize_report_type("年报") == "annual"

def test_type_override_disables_global(db):
    # seed global dim enabled; type row enabled=False → dim absent from snapshot
    ...

def test_cache_invalidate(db, monkeypatch):
    s1 = get_snapshot("")
    # mutate DB + invalidate → new content
    ...

def test_builtin_fallback_on_empty_dimensions(monkeypatch):
    ...
```

- [ ] **Step 2: Run — fail**

```bash
cd backend && pytest tests/test_text_audit_config_service.py -v --tb=short
```

- [ ] **Step 3: Implement service**

Also provide internal write helpers used by the router (Task 4) so revision bump + audit logging stay in one place:

```python
def bump_and_log_change(db, *, operator_id, reason, table_name, record_id, action, old, new, changed_fields, expected_record_version=None) -> int:
    """Within open transaction: optimistic lock on row, write ConfigChangeLog with revision_before/after, call _increment_ruleset_revision. Returns new_revision. Caller commits then broadcast_reload."""
```

Use row lock on `RulesetRevision.id == 1` when incrementing (existing helper already `flush`es; ensure concurrent saves cannot lose a revision — if current helper lacks `with_for_update()`, add it carefully without breaking other callers, or lock inside Channel C write path before calling `_increment_ruleset_revision`).

- [ ] **Step 4: Tests pass**

- [ ] **Step 5: Commit**

```bash
git add backend/app/services/text_audit_config_service.py backend/tests/test_text_audit_config_service.py
git commit -m "$(cat <<'EOF'
feat(channel-c): add text_audit_config_service

Normalize report types, merge global/type overrides, cache snapshots,
and provide builtin fallback matching Appendix A.
EOF
)"
```

---

### Task 4: REST API `/api/text-audit-config`

**Files:**
- Create: `backend/app/schemas/text_audit_config.py`
- Create: `backend/app/routers/text_audit_config.py`
- Modify: `backend/app/main.py` (register router)
- Test: `backend/tests/test_text_audit_config_api.py` (**Create**)

**Endpoints** (prefix `/api/text-audit-config`):

| Method | Path | Role | Notes |
|--------|------|------|-------|
| GET | `/rules?report_type=` | auditor | Global + type rows; mark effective/inherited |
| POST | `/rules` | rule_admin | Whitelist code; `reason`; normalize `report_type` strict |
| POST | `/rules/batch-import` | rule_admin | `banned_word` only; ≤200; skip existing codes; one revision bump; response `{created: [...], skipped: [...]}`; **per-row flush/savepoint** — unique-constraint races → that word to `skipped`, never whole-request 500 |
| PUT | `/rules/{id}` | rule_admin | `expected_version` → 409; reject changing `code` on `dimension` / `section_requirement` (400) |
| DELETE | `/rules/{id}` | rule_admin | Type override rows only; global → 400 (use `enabled=false`) |
| GET | `/prompt-segments?report_type=` | auditor | |
| POST | `/prompt-segments` | rule_admin | Create global or type-override / `dimension_extra` row (supports「覆盖」); placeholder validation |
| PUT | `/prompt-segments/{id}` | rule_admin | Placeholder/length/control-char validation; do not allow changing `segment_key` / `dimension_code` / `report_type` identity fields (400) — delete+recreate type row instead |
| GET | `/exec-params?report_type=` | auditor | |
| PUT | `/exec-params` | rule_admin | Per-key `expected_version`; Pydantic ranges; `0 < llm_call_timeout_sec < section_timeout_sec`; upsert type overrides by `(key, report_type)` |
| GET | `/preview-prompt?report_type=&section_id=` | auditor | Same assembler as runtime; saved config only; title/text = `（示例章节标题）` / `（示例章节正文）` constants — never real report body |
| POST | `/reload` | rule_admin | `invalidate` + `broadcast_reload(current)`; no config mutation |

Write transaction pattern:

```python
# 1) validate reason / normalize / whitelist / placeholders
# 2) apply mutation + version += 1 (or 409)
# 3) ConfigChangeLog(..., revision_before=..., revision_after=...)
# 4) new_rev = _increment_ruleset_revision(db, user.id, reason)
# 5) db.commit()
# 6) ok = broadcast_reload(new_rev); if not ok: log warning
# 7) invalidate() local cache (or rely on _do_reload — still invalidate locally for this worker)
```

Segment validation (spec §3.4.2): strip; max 4000 chars; reject NUL/control chars / pathological whitespace; scan `{...}` against whitelist.

**batch-import concurrency:** do not rely on a pre-check alone. Insert each word with `flush` (or nested savepoint); on unique violation for `(rule_type, code, report_type)`, append to `skipped` and continue. One transaction, one revision bump at end; never abort the whole batch with 500 for a duplicate race.

- [ ] **Step 1: API tests (failing)**

Cover:
- CRUD happy path + RBAC (auditor cannot PUT; fund_accountant can GET)
- Missing `reason` → 400
- Bad dimension code → 400 with whitelist message
- PUT changing dimension/section `code` → 400
- `expected_version` conflict → 409
- DELETE global row → 400
- batch-import ≤200, duplicates skipped, single revision bump; body asserts `created` / `skipped` lists; concurrent-style unique conflict mid-batch still returns 200 with word in `skipped` (simulate via pre-inserted row or IntegrityError path)
- `POST /prompt-segments` creates type-override copy; PUT cannot retarget identity fields
- Illegal placeholder → 400
- `llm_call_timeout_sec >= section_timeout_sec` → 400
- Successful PUT increments `ruleset_revision` and writes `config_change_log` with both revision columns
- preview contains updated banned word only after save
- preview prompt contains `（示例章节标题）` and `（示例章节正文）` (or the module-constant equivalents)

- [ ] **Step 2: Run — fail**

```bash
cd backend && pytest tests/test_text_audit_config_api.py -v --tb=short
```

- [ ] **Step 3: Implement schemas + router + register**

```python
# main.py — majority nested-prefix style for this domain
app.include_router(text_audit_config.router, prefix="/api/text-audit-config", tags=["文字审核配置"])
```

- [ ] **Step 4: Tests pass**

- [ ] **Step 5: Commit**

```bash
git add backend/app/schemas/text_audit_config.py backend/app/routers/text_audit_config.py backend/app/main.py backend/tests/test_text_audit_config_api.py
git commit -m "$(cat <<'EOF'
feat(channel-c): add text-audit-config REST API

Expose Channel C rule/segment/exec-param CRUD with optimistic locking,
audit logging, and post-commit reload broadcast.
EOF
)"
```

---

### Task 5: Thin `text_auditor` + pipeline snapshot wiring

**Files:**
- Modify: `backend/app/services/text_auditor.py`
- Modify: `backend/app/services/audit_pipeline.py` (`_run_text_subtask` ~L789–833)
- Test: `backend/tests/test_text_auditor_snapshot.py` (**Create**)
- Keep green: `backend/tests/test_channel_a_removed_from_pipeline.py` (still references `run_text_audit` in source)

**Interfaces:**

```python
async def run_text_audit(
    sections: list[dict],
    extracted_data: dict | None = None,
    *,
    snapshot: TextAuditSnapshot,
    dimensions: list[str] | None = None,  # optional filter; default = snapshot.enabled dims
    llm_client: LLMClient | None = None,
) -> list[dict]:
```

Changes in `text_auditor.py`:
- Delete `AUDIT_DIMENSIONS`, `_TEXT_AUDIT_PROMPT`, `_SECTION_AUDIT_RULES` as runtime sources (may keep private copies only inside `get_builtin_snapshot` if colocated — prefer single builtin builder in config service).
- `_audit_single_section` / cross-check take `snapshot`; truncation / timeouts / retries / cross limits from `snapshot.exec_params`.
- Prompt via `build_section_prompt` / `build_cross_check_prompt`.
- Section rule lookup: exact match only.
- Keep `rule_code="TEXT-CROSS-001"` hardcoded for cross-check issues.
- Dimension severity / `rule_code` generation still depends on the 5 whitelist codes.
- LLM timeout/429 retry behavior unchanged except that retry/timeout counts come from `snapshot.exec_params`.
- Emitted candidates stay `issue_source="ai_audit"` at the pipeline boundary (do not relabel).

Pipeline `_run_text_subtask`:

```python
from ..services.text_audit_config_service import get_snapshot, normalize_report_type

rt = normalize_report_type(getattr(report, "report_type", None), strict=False)
snapshot = get_snapshot(rt)
text_issues_raw = await run_text_audit(
    sections=sections_dict_for_audit,
    extracted_data=extracted_data,
    snapshot=snapshot,
)
threshold = float(snapshot.exec_params["confidence_downgrade_threshold"])
if confidence < threshold and severity in ("danger", "warning"):
    severity = "info"
```

- [ ] **Step 1: Tests**

- Mock LLM; assert prompt contains a configured banned word from snapshot
- Assert same `snapshot.revision` used for section + cross-check (spy assembler calls)
- Builtin snapshot prompt parity: **substring-level** vs pre-change online prompt (role opener, safety line, JSON keys, `保证`/`稳赚`) — not full-text equal; builtin `sec7` content must equal Appendix A, not legacy `_SECTION_AUDIT_RULES["sec7"]`
- Pipeline source still contains `run_text_audit`

- [ ] **Step 2: Run failing tests**

```bash
cd backend && pytest tests/test_text_auditor_snapshot.py tests/test_channel_a_removed_from_pipeline.py -v --tb=short
```

- [ ] **Step 3: Implement thinning + pipeline wiring**

- [ ] **Step 4: Pass**

- [ ] **Step 5: Commit**

```bash
git add backend/app/services/text_auditor.py backend/app/services/audit_pipeline.py backend/tests/test_text_auditor_snapshot.py
git commit -m "$(cat <<'EOF'
feat(channel-c): drive text auditor from config snapshot

Remove hardcoded Channel C constants; pipeline loads one snapshot
per run and applies configurable confidence downgrade threshold.
EOF
)"
```

---

### Task 6: Worker reload hook

**Files:**
- Modify: `backend/app/services/worker_sync_service.py` (`_do_reload` ~L270–298)
- Test: extend `backend/tests/test_worker_sync_service.py` (or create `test_text_audit_reload.py`)

**Behavior:**

```python
def _do_reload(revision: int) -> None:
    from app.services.ufa.rules_manager import get_ufa_rules_manager
    from app.services import text_audit_config_service

    text_audit_config_service.invalidate()
    # existing UFA reload + heartbeat ...
```

Invalidate **before** or **after** UFA reload is fine; must run even if UFA reload throws (use try/finally or invalidate first).

- [ ] **Step 1: Test that `_do_reload` calls invalidate**

```python
def test_do_reload_invalidates_channel_c(monkeypatch):
    called = {"n": 0}
    monkeypatch.setattr(
        "app.services.text_audit_config_service.invalidate",
        lambda: called.__setitem__("n", called["n"] + 1),
    )
    # stub UFA manager.reload / SessionLocal as existing tests do
    from app.services.worker_sync_service import _do_reload
    _do_reload(42)
    assert called["n"] == 1
```

- [ ] **Step 2: Run — fail until hooked**

- [ ] **Step 3: Implement hook**

- [ ] **Step 4: Pass**

- [ ] **Step 5: Commit**

```bash
git add backend/app/services/worker_sync_service.py backend/tests/test_worker_sync_service.py
git commit -m "$(cat <<'EOF'
feat(channel-c): invalidate text audit cache on rules reload

Clear Channel C snapshots in _do_reload via shared ruleset_revision.
EOF
)"
```

---

### Task 7: Frontend RulesView「文字审核」Tab

**Files:**
- Create: `frontend/src/api/textAuditConfig.ts`
- Create: `frontend/src/api/__tests__/textAuditConfig.spec.ts`
- Modify: `frontend/src/views/RulesView.vue`
- Modify: `backend/scripts/seed_page_modules.py`
- Modify: `frontend/src/views/__tests__/RulesView.spec.ts` (expect **7** tabs)

**API layer:** snake_case → camelCase via `mapTextAuditRule` / `mapTextAuditPromptSegment` / `mapTextAuditExecParams` / `mapPromptPreview`. Do not consume snake_case in the Vue template.

**Page module:**
- `FALLBACK_TAB_META` add `textAudit: { label: '文字审核', icon: '✍️' }` (no `ruleKind`)
- `seed_page_modules.py` add `module_key: "textAudit"`, `sort_order: 50` (after reconciliation 40; formula editor remains frontend-injected), `rule_kind: None`, `config_schema` for `reportType` / active sub-panel
- In `RulesView.vue`, mirror other tabs: `bindStateToConfig('textAudit', { reportType, activeSubPanel, ... }, …)` so report-type switch and sub-panel survive reload (schema keys must match seed `config_schema`)
- Lifespan already re-seeds modules on startup

**UI structure** (spec §7):
1. Report-type switcher: 全局默认 / 年报 / 半年报 / 季报 → query/body use `''` / `annual` / `semi` / `quarterly`
2. 审核维度 — inline edit name/content/severity/enabled/sort; codes fixed
3. 章节专项要求 — sec1–7 select + content + enabled
4. 禁用词库 — word + reason + severity; batch import textarea → `POST /rules/batch-import`
5. 提示词与参数 — left segment editor + placeholder hints (`maxLength={4000}` + live char count); right preview (`GET /preview-prompt`, 500ms debounce, saved-only; shows backend示例 title/body placeholders, no real report); exec params form with min/max
6. Type override UX: inherited rows gray +「覆盖」(rules → `POST /rules`; segments → `POST /prompt-segments`; exec-params → `PUT /exec-params` upsert); type rows「恢复继承」(DELETE override / delete type-scoped param row) — all audited
7. Write controls hidden unless `rule_admin`+; always require reason modal/field on save
8. Show 409 toast: reload latest config
9. Batch-import UI surfaces `created` / `skipped` counts from API response

- [ ] **Step 1: mapXxx + RulesView tab count tests**

```typescript
// RulesView.spec.ts
expect(tabItems.length).toBe(7)
```

- [ ] **Step 2: Run frontend tests — fail**

```bash
cd frontend && npx vitest run src/views/__tests__/RulesView.spec.ts src/api/__tests__/textAuditConfig.spec.ts
```

- [ ] **Step 3: Implement API module + Tab pane + seed**

Keep CSS consistent with existing RulesView tables/forms (no new design system).

- [ ] **Step 4: Pass + `npm run build` typecheck if touched types break**

```bash
cd frontend && npx vitest run src/views/__tests__/RulesView.spec.ts src/api/__tests__/textAuditConfig.spec.ts
cd frontend && npm run build
```

- [ ] **Step 5: Commit**

```bash
git add frontend/src/api/textAuditConfig.ts frontend/src/api/__tests__/textAuditConfig.spec.ts frontend/src/views/RulesView.vue frontend/src/views/__tests__/RulesView.spec.ts backend/scripts/seed_page_modules.py
git commit -m "$(cat <<'EOF'
feat(frontend): add RulesView textAudit tab for Channel C

Expose configurable dimensions, section rules, banned words, prompt
segments, and exec params with camelCase API mapping.
EOF
)"
```

---

### Task 8: Integration + regression acceptance

**Files:**
- Create: `backend/tests/test_text_audit_integration.py` (or extend existing)
- No product code unless gaps found

**Scenarios (spec §8–§9):**

1. **report_type routing:** DB type overrides for `annual` / `semi` / `quarterly`; inputs `年报`/`annual`, `中报`/`semi`, `季报`/`q1`/`q2`/`q3`/`q4` each hit the matching canonical override; unknown type uses global (`strict=False`).
2. **Hot reload:** mutate config via service/API in-process → `invalidate` / `_do_reload` → next `run_text_audit` prompt includes new banned word (mock LLM captures prompt).
3. **Snapshot consistency:** single `get_snapshot` per pipeline C run; monkeypatch assembler to record `id(snapshot)` / `revision` across section + cross-check.
4. **Txn integrity:** force audit-log failure → no config change, no revision bump, no broadcast.
5. **DB uniqueness:** inserting duplicate `(segment_key, dimension_code='', report_type='')` raises IntegrityError.
6. **Builtin parity:** `get_builtin_snapshot()` == Appendix A seed; assembled prompt has substring parity with pre-change online prompt (role opener / safety / banned words / JSON keys) — not full-text equality; `sec7` text is Appendix A (intentional), not legacy hardcode.
7. **Error matrix smoke:** empty reason 400; version conflict 409; broadcast failure still 200 with warning (mock `broadcast_reload` → False).
8. **issue_source:** pipeline-wrapped Channel C candidates remain `ai_audit`.

- [ ] **Step 1: Write integration tests**

- [ ] **Step 2: Run full Channel C suite**

```bash
cd backend && pytest tests/test_text_audit_models.py tests/test_prompt_assembler.py tests/test_text_audit_config_service.py tests/test_text_audit_config_api.py tests/test_text_auditor_snapshot.py tests/test_text_audit_integration.py tests/test_worker_sync_service.py tests/test_channel_a_removed_from_pipeline.py -v --tb=short
```

- [ ] **Step 3: Fix any gaps**

- [ ] **Step 4: Final commit if needed**

```bash
git add backend/tests/test_text_audit_integration.py
git commit -m "$(cat <<'EOF'
test(channel-c): add integration coverage for config hot-reload

Verify report_type normalization, snapshot consistency, and audit
transaction rollback behavior.
EOF
)"
```

---

## Acceptance Checklist

- [ ] Three tables exist with unique constraints; `report_type` / non-dim `dimension_code` use `''` not NULL
- [ ] Migration seeds Appendix A; builtin fallback matches seed (incl. intentional `sec7`); substring parity vs old online prompt only
- [ ] `config_change_log` has `revision_before` / `revision_after`; writes require `reason`
- [ ] Assembler 7-segment order; safety + JSON schema not editable; placeholder whitelist enforced; exact `section_id == code` (no startswith)
- [ ] `normalize_report_type` maps 中文 / `q1`–`q4`; write path strict; audit path non-strict
- [ ] Type override merge + `enabled=false` suppression works
- [ ] API RBAC + 409 optimistic lock + batch-import (≤200, skip dupes / unique-race → `skipped`, one bump, never whole-batch 500)
- [ ] PUT cannot change dimension/section `code`; `POST /prompt-segments` supports type「覆盖」
- [ ] DELETE global rule forbidden; type override delete = restore inherit
- [ ] Pipeline loads one snapshot; confidence threshold from `exec_params`; `issue_source=ai_audit`
- [ ] `TEXT-CROSS-001` still code-locked; only instruction + cross params configurable
- [ ] `_do_reload` invalidates Channel C cache; broadcast after commit only
- [ ] RulesView has 7th「文字审核」Tab; `bindStateToConfig('textAudit', …)`; segment textarea `maxLength=4000` + counter; mapXxx present; seed_page_modules includes `textAudit`
- [ ] Integration covers `年报`/`中报`/`季报`+`q1`–`q4` canonical routing
- [ ] YAGNI: no draft/publish history UI; no UnifiedRule binding; no Channel L shared config

## Out of Scope (from spec §10)

- Draft/publish version stream and historical rollback (table `version` is optimistic lock only)
- Migrating into UnifiedRule table family
- Making cross-check excerpt **algorithm** configurable (params only)
- Channel L filter/discover prompts and skills

## Implementation Notes for Agents

- Prefer small commits per task; never `git add -A` while unrelated dirty files exist.
- Do not overwrite `backend/.env`.
- After migration, restart API so lifespan + reload listener pick up behavior; `seed_page_modules` runs on lifespan.
- If `RulesetRevision` lock change is shared, run existing rule-version / page-config tests to avoid regressions:
  ```bash
  cd backend && pytest tests/test_page_config.py tests/test_worker_sync_service.py -q --tb=short
  ```
