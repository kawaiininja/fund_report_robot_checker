# UFA Channel U Phase 1 Validation Runbook

> Status date: 2026-06-28
>
> Purpose: validate the current Channel U skeleton against a real PostgreSQL-backed backend environment.

## What This Validates

This runbook validates Phase 1 from `docs/ufa_remaining_implementation_roadmap.md`:

1. Alembic can apply the UFA schema migration.
2. PostgreSQL contains the four `ufa_` tables.
3. A DOCX audit run writes UFA extraction and reconciliation data.
4. Channel U issues are converted into standard `audit_issue` rows.
5. DOCX HTML contains `table_*` anchors for future issue highlighting.

## Current Local Environment Findings

The first validation attempt found two environment prerequisites:

- Bare `alembic upgrade head` failed with `ModuleNotFoundError: No module named 'app'`.
- Running Alembic with `PYTHONPATH=.` loads the backend app correctly.
- PostgreSQL was later started locally at `postgresql://audit:auditpwd123@localhost:5432/auditdb`.
- `PYTHONPATH=. APP_DEBUG=true JWT_SECRET=dev-secret-change-in-production DATABASE_URL='postgresql://audit:auditpwd123@localhost:5432/auditdb' alembic upgrade head` succeeded.
- The database reached Alembic revision `010_add_ufa_channel_tables (head)`.
- A temporary DOCX Channel U service-level validation wrote:
  - `ufa_extraction_run=1`
  - `ufa_field_value=19`
  - `ufa_reconciliation_run=1`
  - failed rules: `UFA-HOLDER-001`, `UFA-SHARE-001`

The remaining manual validation is UI-level click/highlight behavior in the audit workbench.

Automated coverage added in `frontend/src/views/audit-workbench/__tests__/highlight.spec.ts`:

- `findHighlightTarget()` locates `[data-node-id="table_N"]` anchors in document HTML.
- End-to-end helper test verifies issue `highlight_pos` → DOM target → flash animation.

Run:

```bash
cd frontend && npm test -- --run src/views/audit-workbench/__tests__/highlight.spec.ts
```

## Prerequisites

From the repository root `数字员工`:

```bash
export POSTGRES_USER=user
export POSTGRES_PASSWORD=pass
export JWT_SECRET=dev-secret-change-in-production
```

Start local dependencies:

```bash
docker compose -f docker-compose.yml up -d postgres redis
```

If Docker is unavailable, start a PostgreSQL 16 instance manually and ensure:

```text
host: localhost
port: 5432
database: auditdb
user: user
password: pass
```

## Migration Validation

From `backend`:

```bash
PYTHONPATH=. alembic heads
```

Expected:

```text
010_add_ufa_channel_tables (head)
```

Run migration:

```bash
PYTHONPATH=. alembic upgrade head
```

Verify the current revision:

```bash
PYTHONPATH=. alembic current
```

Expected revision includes:

```text
010_add_ufa_channel_tables
```

## Table Validation

With `psql`:

```bash
PGPASSWORD=pass psql -h localhost -U user -d auditdb -c "\dt ufa_*"
```

Expected tables:

```text
ufa_extraction_run
ufa_field_value
ufa_reconciliation_run
ufa_reconciliation_result
```

## Automated Backend Validation

From `backend`:

```bash
pytest tests/test_channel_u_service.py tests/test_docx_html_converter.py tests/test_audit_pipeline_units.py -q
```

Expected:

```text
14 passed
```

## Manual DOCX Audit Validation

1. Start the backend and frontend normally.
2. Upload a real or semi-real DOCX fund report.
3. Trigger audit.
4. Check PostgreSQL:

```bash
PGPASSWORD=pass psql -h localhost -U user -d auditdb -c "select id, report_id, status, summary from ufa_extraction_run order by created_at desc limit 5;"
PGPASSWORD=pass psql -h localhost -U user -d auditdb -c "select count(*) from ufa_field_value;"
PGPASSWORD=pass psql -h localhost -U user -d auditdb -c "select rule_code, status, message from ufa_reconciliation_result order by created_at desc limit 10;"
PGPASSWORD=pass psql -h localhost -U user -d auditdb -c "select title, issue_source, element_type, highlight_pos from audit_issue where issue_source = 'data_validator' order by created_at desc limit 10;"
```

5. Open the report content in the UI and confirm the rendered DOCX HTML contains table anchors like:

```html
<table class='doc-table' data-node-id="table_0">
```

## Known Non-Channel-U Test Blocker

The full backend test suite currently has an existing architecture threshold failure:

```text
tests/test_h1_h2_fix.py::TestH1_ArchitectureRefactor::test_reports_router_line_count_reduced
reports.py line count is 788, expected < 700
```

This should be handled separately from Channel U functional validation.
