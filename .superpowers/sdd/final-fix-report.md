# Final Fix Report — Residual IDOR (2026-07-20)

## Scope

Branch: `feature/delivery-checklist-remediation`

Closes residual horizontal IDOR on issue list/export entry points and report upload / workbench / robot chat.

## Changes

| Area | Fix |
|------|-----|
| `issues.py` | `list_issues`, `export_issues`, `batch_export_issues` scoped via `filter_issues_query` (AuditIssue→Report→Fund); explicit `report_id` also calls `require_report_access` |
| `reports.py` | `upload_report` calls `require_fund_code_access`; `get_current_auditing` uses `filter_reports_query` |
| `robot.py` | `robot_chat` calls `require_report_access` when `body.report_id` set |
| `data_access.py` | Added `filter_issues_query` helper |
| Tests | `test_issues_data_access_api.py` (5 cases) |
| Deliverables | `code-review-checklist-2026-07-20.md` IDOR row updated |

## Verification

```bash
cd backend && pytest tests/test_data_access.py tests/test_report_data_access_api.py \
  tests/test_robot_history_authz.py tests/test_persist_pipeline_issues.py \
  tests/test_file_safety.py tests/test_issues_data_access_api.py -v
```

Result: **28 passed**

## Commit

`fix(security): close residual fund-scope IDOR on issues list and entry points`

## Excluded from commit

Parity / migration docs and scripts (unrelated dirty workspace files).

---

## Export IDOR tests (2026-07-20)

| Change | Detail |
|--------|--------|
| `issues.py` | Moved `/issues/export` and `/issues/batch-export` before `/issues/{issue_id}` so `export` is not captured as an issue id |
| Tests | +4 cases in `test_issues_data_access_api.py`: GET export fund-scope, GET export foreign `report_id` → 403, batch-export strips foreign ids, batch-export foreign-only → empty |

```bash
cd backend && pytest tests/test_issues_data_access_api.py -v
```

Result: **9 passed**

Commit: `test(security): cover issues export IDOR for fund scope`
