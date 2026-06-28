# UFA Channel U Remaining Implementation Roadmap

> Status date: 2026-06-28 (updated after Phase 4 frontend reload)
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
| PostgreSQL UFA tables | Partially complete | Models and migration exist. DB migration validated locally (revision `010`). |
| Source module integration | Partially complete | AST reconciliation migrated; extraction still uses `backend/fund_extraction` spike extractors with canonical field mapping. |
| Startup rule loading | Complete | `UFARulesManager` loads at startup; hot reload via `POST /api/rules/ufa-reload`. |
| HTML table anchors | Complete for backend HTML | DOCX converter emits `table_0`, `table_1`, etc. Frontend click/highlight covered by unit tests; manual workbench verification recommended. |
| Audit pipeline Channel U | Partially complete | Channel U uses AST engine with builtin + optional Excel rules; full ExtractPipeline extraction pending. |
| Rule reload UI | Complete | `RulesView.vue` exposes「同步 Excel 规则」button calling `/api/rules/ufa-reload`; parse errors shown in modal. |
| Verification | Partially complete | Unit tests pass for service, converter, rules API, and highlight helpers. Need real DOCX and PostgreSQL E2E validation. |

## Phase 1: Make The Current Skeleton Deployable

### Objective

Prove the current Channel U skeleton works in the real backend environment before expanding the formula engine.

### Tasks

- [x] Run Alembic migration against the configured PostgreSQL database.
- [x] Verify these tables exist:
  - `ufa_extraction_run`
  - `ufa_field_value`
  - `ufa_reconciliation_run`
  - `ufa_reconciliation_result`
- [x] Run a real or semi-real DOCX report through the audit flow (service-level validation).
- [x] Verify UFA rows are written and UFA issues appear in `audit_issue`.
- [ ] Manually check that issue highlighting can target `table_*` anchors in the audit workbench UI.
- [x] Keep existing focused tests green:
  - `pytest tests/test_channel_u_service.py tests/test_docx_html_converter.py tests/test_audit_pipeline_units.py -q`
  - `npm test -- --run src/views/audit-workbench/__tests__/highlight.spec.ts`

### Exit Criteria

- PostgreSQL schema migration succeeds.
- At least one DOCX audit run writes UFA extraction and reconciliation records.
- At least one Channel U issue appears in the audit workbench or `audit_issue`.
- Known unrelated full-suite failure is documented if still present: `reports.py` line-count architecture test.

## Phase 2: Integrate The Full AST Reconciliation Engine

### Objective

Replace the temporary deterministic checks with the Excel-driven formula engine from `数据提取/fund-extractor`.

### Tasks

- [x] Migrate or reuse formula components:
  - `reconciliation/formula_parser.py`
  - `reconciliation/formula_ast.py`
  - `reconciliation/evaluator.py`
  - `reconciliation/formula_cache.py`
  - `config/reconciliation_rules.py`
- [x] Add `PostgresDataLoader` to assemble `UFAStore` from `ufa_field_value`.
- [x] Add `PostgresSink` or service-layer persistence functions for formula results.
- [x] Keep the public `run_channel_u()` service boundary stable.
- [x] Convert formula failures into user-readable `IssueCandidate` records.
- [x] Add tests for:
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

- [x] Add `UFARulesManager`.
- [x] Load and cache:
  - reconciliation rules
  - table extraction rules
  - fund registry
- [x] Precompile formula ASTs.
- [x] Prefer deploy-time validation and runtime degradation over hard production startup failure unless explicitly configured.
- [x] Add `POST /api/rules/ufa-reload` with `require_role("admin", "rule_admin")`.
- [x] Return actionable parse errors to callers.

### Exit Criteria

- Rules can be loaded and reloaded without restarting the service.
- Invalid formulas are reported with rule location and message.
- Channel U reads rules from the manager instead of per-request disk reads.

## Phase 4: Frontend And Auditor Experience

### Objective

Make Channel U results understandable and actionable for auditors.

### Tasks

- [x] Add a Rules page action to trigger UFA rule reload.
- [x] Show Channel U issue source/type in the workbench.
- [x] Verify click-to-table behavior for `highlight_pos = {"type": "table", "nodeId": "table_N"}` (unit tests; manual UI check pending).
- [x] Translate UFA addresses and formulas into business-friendly descriptions.
- [x] Clearly show skipped/missing-data warnings.

### Exit Criteria

- Rule admins can reload Excel rules from the UI.
- Auditors can click Channel U issues and land on the relevant table.
- Issue descriptions do not require understanding raw UFA addresses.

## Phase 5: Cross-Period And Production Hardening

### Objective

Make the implementation robust for real production usage and historical reconciliation.

### Tasks

- [x] Preserve quarterly periods such as `2025Q1`, `2025Q2`, `2025Q3`, `2025Q4`.
- [x] Implement cross-period run lookup for prior annual/semi/quarterly reports (engine + Channel U cross-scope run).
- [x] Implement new-fund skip logic using `Fund.established_date`.
- [ ] Add retention or cleanup strategy for high-volume `ufa_field_value` rows.
- [ ] Add E2E tests with representative annual, semi-annual, and quarterly DOCX samples.
- [ ] Resolve existing full-suite blocker: `reports.py` line-count test or related router decomposition.

### Exit Criteria

- Current and cross-period formula checks are covered by automated tests.
- Data volume growth has an explicit cleanup or archival strategy.
- Full backend CI is green or non-Channel-U failures are explicitly triaged.

## Immediate Next Step

Proceed to Phase 5: enable cross-period reconciliation in production configs with Excel rules, add `ufa_field_value` retention strategy, wire full `ExtractPipeline`, and run E2E tests with representative annual/semi/quarterly DOCX samples.
