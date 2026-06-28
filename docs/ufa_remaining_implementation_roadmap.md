# UFA Channel U Remaining Implementation Roadmap

> Status date: 2026-06-28
>
> Source references: `docs/ufa_integration_plan.md`, `docs/ufa_integration_decision_log.md`

## Goal

Complete the remaining work to turn the current Channel U minimum viable integration into the full UFA data extraction and reconciliation channel described in the integration plan.

The current code already has the first skeleton:

- UFA PostgreSQL models and Alembic migration.
- `channel_u_service.py` using the existing `backend/fund_extraction` rule extractor.
- Minimal deterministic checks for share changes, holder ratios, NAV-vs-benchmark difference.
- `audit_pipeline.py` integration into the numeric audit subtask.
- DOCX table anchors such as `data-node-id="table_0"` for future issue highlighting.

## Current Completion Matrix

| Plan Area | Current Status | Notes |
| --- | --- | --- |
| PostgreSQL UFA tables | Partially complete | Models and migration exist. Need DB migration validation against PostgreSQL. |
| Source module integration | Partially complete | AST reconciliation migrated; extraction still uses `backend/fund_extraction` spike extractors with canonical field mapping. |
| Startup rule loading | Not started | No `UFARulesManager`, AST precompile at startup, or reload API yet. Excel rules load per-request when `UFA_RULES_DIR` is set. |
| HTML table anchors | Complete for backend HTML | DOCX converter emits `table_0`, `table_1`, etc. Frontend click/highlight still needs manual verification. |
| Audit pipeline Channel U | Partially complete | Channel U uses AST engine with builtin + optional Excel rules; full ExtractPipeline extraction pending. |
| Rule reload UI | Not started | No `/api/rules/ufa-reload` and no frontend button yet. |
| Verification | Partially complete | Unit tests pass for service and converter. Need real DOCX and PostgreSQL E2E validation. |

## Phase 1: Make The Current Skeleton Deployable

### Objective

Prove the current Channel U skeleton works in the real backend environment before expanding the formula engine.

### Tasks

- [ ] Run Alembic migration against the configured PostgreSQL database.
- [ ] Verify these tables exist:
  - `ufa_extraction_run`
  - `ufa_field_value`
  - `ufa_reconciliation_run`
  - `ufa_reconciliation_result`
- [ ] Run a real or semi-real DOCX report through the audit flow.
- [ ] Verify UFA rows are written and UFA issues appear in `audit_issue`.
- [ ] Manually check that issue highlighting can target `table_*` anchors.
- [ ] Keep existing focused tests green:
  - `pytest tests/test_channel_u_service.py tests/test_docx_html_converter.py tests/test_audit_pipeline_units.py -q`

### Exit Criteria

- PostgreSQL schema migration succeeds.
- At least one DOCX audit run writes UFA extraction and reconciliation records.
- At least one Channel U issue appears in the audit workbench or `audit_issue`.
- Known unrelated full-suite failure is documented if still present: `reports.py` line-count architecture test.

## Phase 2: Integrate The Full AST Reconciliation Engine

### Objective

Replace the temporary deterministic checks with the Excel-driven formula engine from `数据提取/fund-extractor`.

### Tasks

- [ ] Migrate or reuse formula components:
  - `reconciliation/formula_parser.py`
  - `reconciliation/formula_ast.py`
  - `reconciliation/evaluator.py`
  - `reconciliation/formula_cache.py`
  - `config/reconciliation_rules.py`
- [ ] Add `PostgresDataLoader` to assemble `UFAStore` from `ufa_field_value`.
- [ ] Add `PostgresSink` or service-layer persistence functions for formula results.
- [ ] Keep the public `run_channel_u()` service boundary stable.
- [ ] Convert formula failures into user-readable `IssueCandidate` records.
- [ ] Add tests for:
  - current-period formulas
  - missing fields
  - skipped rules
  - failed formulas
  - disabled rule codes

### Exit Criteria

- Channel U can run Excel-driven formulas from rules config.
- Formula results are persisted in `ufa_reconciliation_result`.
- Failed or critical skipped results become `AuditIssue` entries.

## Phase 3: Add Rule Loading And Reload

### Objective

Load UFA Excel rules once, precompile formulas, and expose a controlled reload path.

### Tasks

- [ ] Add `UFARulesManager`.
- [ ] Load and cache:
  - reconciliation rules
  - table extraction rules
  - fund registry
- [ ] Precompile formula ASTs.
- [ ] Prefer deploy-time validation and runtime degradation over hard production startup failure unless explicitly configured.
- [ ] Add `POST /api/rules/ufa-reload` with `require_role("admin", "rule_admin")`.
- [ ] Return actionable parse errors to callers.

### Exit Criteria

- Rules can be loaded and reloaded without restarting the service.
- Invalid formulas are reported with rule location and message.
- Channel U reads rules from the manager instead of per-request disk reads.

## Phase 4: Frontend And Auditor Experience

### Objective

Make Channel U results understandable and actionable for auditors.

### Tasks

- [ ] Add a Rules page action to trigger UFA rule reload.
- [ ] Show Channel U issue source/type in the workbench.
- [ ] Verify click-to-table behavior for `highlight_pos = {"type": "table", "nodeId": "table_N"}`.
- [ ] Translate UFA addresses and formulas into business-friendly descriptions.
- [ ] Clearly show skipped/missing-data warnings.

### Exit Criteria

- Rule admins can reload Excel rules from the UI.
- Auditors can click Channel U issues and land on the relevant table.
- Issue descriptions do not require understanding raw UFA addresses.

## Phase 5: Cross-Period And Production Hardening

### Objective

Make the implementation robust for real production usage and historical reconciliation.

### Tasks

- [ ] Preserve quarterly periods such as `2025Q1`, `2025Q2`, `2025Q3`, `2025Q4`.
- [ ] Implement cross-period run lookup for prior annual/semi/quarterly reports.
- [ ] Implement new-fund skip logic using `Fund.established_date`.
- [ ] Add retention or cleanup strategy for high-volume `ufa_field_value` rows.
- [ ] Add E2E tests with representative annual, semi-annual, and quarterly DOCX samples.
- [ ] Resolve existing full-suite blocker: `reports.py` line-count test or related router decomposition.

### Exit Criteria

- Current and cross-period formula checks are covered by automated tests.
- Data volume growth has an explicit cleanup or archival strategy.
- Full backend CI is green or non-Channel-U failures are explicitly triaged.

## Immediate Next Step

Run Phase 1 validation. If the configured PostgreSQL database is unavailable in the local environment, add a repeatable validation command or script that can be run once PostgreSQL is available, and keep unit-level tests green.
