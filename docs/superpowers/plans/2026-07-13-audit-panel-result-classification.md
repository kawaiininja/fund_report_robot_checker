# Audit Panel Result Classification Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make the audit workbench's five tabs classify, count, and render reconciliation results consistently while preserving failed, unknown, and malformed records.

**Architecture:** Existing result APIs remain separate. The backend stamps issue provenance and exposes scoped UFA reconciliation results; a new frontend pure-function module normalizes all result types into one audit-panel model consumed by the composable and view. Each tab keeps independent data and request state.

**Tech Stack:** Python 3.12, FastAPI, SQLAlchemy, Pydantic, pytest; Vue 3 Composition API, TypeScript, Pinia, Axios, Vitest.

**Execution constraint:** Work in the current workspace because the feature depends on extensive uncommitted UFA work already present. Do not reset, replace, or broadly reformat those edits. Repository policy forbids automatic commits unless the user explicitly requests them, so this plan uses test checkpoints instead of commit steps.

**Baseline note (2026-07-31 review):** Parts of Tasks 1–4 already exist in the uncommitted workspace (`IssueCandidate.issue_source`/`element_type`, `_stamp_issue_origin`, scoped UFA API with stable IDs, `getAllIssues`, and a first-cut `auditPanelClassification.ts`). Treat those steps as verification-first: the new tests may pass immediately — use them to confirm the existing behavior matches this plan, and fix the divergences called out in the review notes below.

---

## File map

**Create**

- `frontend/src/views/audit-workbench/auditPanelClassification.ts` — pure normalization, classification, failure aggregation, stable-key, count, and state helpers.
- `frontend/src/views/audit-workbench/__tests__/auditPanelClassification.spec.ts` — direct tests of the production classifier.
- `frontend/src/api/__tests__/reportUfa.spec.ts` — UFA scope mapping and complete issue pagination tests.
- `frontend/src/stores/__tests__/audit.spec.ts` — store integration with complete issue pagination.

**Modify**

- `backend/app/services/rule_models.py` — optional issue provenance on `IssueCandidate`.
- `backend/app/services/channel_u_service.py` — emit issue candidates only for actionable UFA results.
- `backend/app/services/audit_pipeline.py` — stamp each channel's candidates and persist provenance.
- `backend/app/routers/reconciliation.py` — `current|cross` scope and stable result IDs.
- `backend/tests/test_channel_u_service.py` — pass/skip exclusion and provenance assertions.
- `backend/tests/test_ufa_reconciliations_api.py` — scope separation, IDs, and invalid scope.
- `frontend/src/api/report.ts` — UFA scope/ID mapping and `getAllIssues`.
- `frontend/src/stores/audit.ts` — consume complete issue pagination.
- `frontend/src/views/audit-workbench/useAuditWorkbench.ts` — independent tab resources and unified panel model.
- `frontend/src/views/AuditWorkbenchView.vue` — render the model, explicit states, stable keys, and correct comparison columns.
- `frontend/src/views/audit-workbench/__tests__/ufaReconciliations.spec.ts` — import production filter/status helpers instead of duplicating logic.
- `frontend/src/views/audit-workbench/__tests__/issuePresentation.spec.ts` — structured provenance precedence.

## Task 0: Establish a clean baseline without touching WIP

**Files**

- Review only: current Git status and directly related tests.

- [ ] **Step 1: Record the existing worktree state**

Run:

```bash
git status --short
git diff --check
```

Expected: the known UFA work remains modified/untracked, and `git diff --check` reports no whitespace errors introduced by this task.

- [ ] **Step 2: Run the pre-change focused tests**

Run:

```bash
cd backend && pytest \
  tests/test_channel_u_service.py \
  tests/test_ufa_reconciliations_api.py \
  tests/test_audit_pipeline_units.py \
  -q
cd frontend && npx vitest run src/views/audit-workbench/__tests__/
```

Expected: record the exact baseline result before adding tests. Any existing failure must be diagnosed separately from the new RED tests.

## Task 1: Make Channel U issue generation actionable

**Files**

- Modify: `backend/app/services/rule_models.py:153-164`
- Modify: `backend/app/services/channel_u_service.py:395-436`
- Test: `backend/tests/test_channel_u_service.py`

- [ ] **Step 1: Add a failing test for pass/skip exclusion and actionable provenance**

Append a focused test using real ORM rows:

```python
from app.models.models import UFAReconciliationResult
from app.services.channel_u_service import _reconciliation_results_to_issues


def test_reconciliation_results_only_create_actionable_issues():
    rows = [
        UFAReconciliationResult(rule_code="PASS-1", rule_name="通过", status="pass"),
        UFAReconciliationResult(rule_code="SKIP-1", rule_name="跳过", status="skipped"),
        UFAReconciliationResult(
            rule_code="FAIL-1",
            rule_name="失败",
            status="failed",
            severity="danger",
            message="不一致",
        ),
        UFAReconciliationResult(
            rule_code="FORMULA-1",
            rule_name="公式异常",
            status="formula_parse_failed",
            severity="warning",
            message="公式无法解析",
        ),
        UFAReconciliationResult(
            rule_code="UNKNOWN-1",
            rule_name="未知状态",
            status="unexpected",
            severity="warning",
            message="状态异常",
        ),
    ]

    issues = _reconciliation_results_to_issues(rows)

    # formula_parse_failed must produce an issue: the design requires
    # "失败、公式异常和需要人工处理的异常才生成问题项".
    assert [item.rule_code for item in issues] == ["FAIL-1", "FORMULA-1", "UNKNOWN-1"]
    assert all(item.issue_source == "data_validator" for item in issues)
    assert all(item.element_type == "data" for item in issues)
```

- [ ] **Step 2: Run the test and verify RED**

Run:

```bash
cd backend && pytest tests/test_channel_u_service.py -k "only_create_actionable" -v
```

Expected: FAIL because pass/skip currently produce candidates and `IssueCandidate` lacks provenance fields.

- [ ] **Step 3: Add optional provenance fields**

Update `IssueCandidate`:

```python
class IssueCandidate(BaseModel):
    rule_code: str
    severity: str
    section_id: str
    title: str
    description: str
    node_id: str = ""
    page_number: int = 0
    diff_value: str = ""
    recon_detail: dict | None = None
    issue_source: str | None = None
    element_type: str | None = None
```

- [ ] **Step 4: Exclude non-actionable rows and stamp Channel U provenance**

At the start of the loop:

```python
for row in rows:
    if row.status in {"pass", "skipped"}:
        continue
```

Remove the `is_pass` title/severity branch. The existing `_RECON_SKIP_STATUSES` set (`channel_u_service.py:433`) also contains `formula_parse_failed` — remove it so formula anomalies generate issues, as the design requires. The Step 1 test pins this. Construct each remaining candidate with:

```python
recon_detail["scope"] = getattr(getattr(row, "run", None), "scope", "current")

issues.append(IssueCandidate(
    rule_code=row.rule_code,
    severity=map_ufa_issue_severity(row),
    section_id=node_id or "数据稽核",
    title=format_ufa_issue_title(row),
    description=format_ufa_issue_description(row),
    diff_value=format_ufa_issue_diff(row),
    node_id=node_id,
    recon_detail=recon_detail,
    issue_source="data_validator",
    element_type="data",
))
```

Apply the same provenance values to `_missing_collection_table_issues`.

- [ ] **Step 5: Run the focused and existing Channel U tests**

Run:

```bash
cd backend && pytest tests/test_channel_u_service.py tests/test_ufa_issue_presentation.py -v
```

Expected: PASS. If an old assertion expects pass issues, update it to assert pass remains in `UFAReconciliationResult` but not in returned `issues`.

## Task 2: Persist provenance for every audit channel

**Files**

- Modify: `backend/app/services/audit_pipeline.py:632-749, 793-817`
- Test: `backend/tests/test_audit_pipeline_units.py`

- [ ] **Step 1: Add failing unit tests for channel stamping**

Extract and test a small helper:

```python
from app.services.audit_pipeline import _stamp_issue_origin
from app.services.rule_models import IssueCandidate


def _candidate() -> IssueCandidate:
    return IssueCandidate(
        rule_code="R-1",
        severity="info",
        section_id="sec1",
        title="问题",
        description="描述",
    )


def test_stamp_issue_origin_does_not_change_severity():
    original = _candidate()
    stamped = _stamp_issue_origin(
        [original],
        issue_source="ai_audit",
        element_type="text",
    )

    assert stamped[0].issue_source == "ai_audit"
    assert stamped[0].element_type == "text"
    assert stamped[0].severity == "info"
    assert original.issue_source is None
```

- [ ] **Step 2: Run the test and verify RED**

Run:

```bash
cd backend && pytest tests/test_audit_pipeline_units.py -k "stamp_issue_origin" -v
```

Expected: FAIL because `_stamp_issue_origin` does not exist.

- [ ] **Step 3: Implement immutable stamping**

Add near the pipeline helpers:

```python
def _stamp_issue_origin(
    candidates: list[IssueCandidate],
    *,
    issue_source: str,
    element_type: str,
) -> list[IssueCandidate]:
    return [
        candidate.model_copy(update={
            "issue_source": candidate.issue_source or issue_source,
            "element_type": candidate.element_type or element_type,
        })
        for candidate in candidates
    ]
```

Stamp channel results before extending `numeric_issues`:

```python
numeric_issues.extend(_stamp_issue_origin(
    channel_u.issues,
    issue_source="data_validator",
    element_type="data",
))
numeric_issues.extend(_stamp_issue_origin(
    rule_issues,
    issue_source="rule",
    element_type="data",
))
numeric_issues.extend(_stamp_issue_origin(
    db_issues,
    issue_source="data_validator",
    element_type="data",
))
```

Stamp text candidates when constructing them:

```python
IssueCandidate(
    rule_code=ti.get("rule_code", "TEXT-UNKNOWN"),
    severity=severity,
    section_id=ti.get("section_id", "sec1"),
    title=ti.get("title", "文字审核问题"),
    description=ti.get("description", ""),
    issue_source="ai_audit",
    element_type="text",
)
```

- [ ] **Step 4: Persist candidate metadata directly**

Replace prefix-only inference with:

```python
issue_source = candidate.issue_source
element_type = candidate.element_type
if issue_source is None and candidate.rule_code.startswith("UFA-"):
    issue_source = "data_validator"
if element_type is None and issue_source == "data_validator":
    element_type = "data"
```

Pass `issue_source` and `element_type` into `AuditIssue`. Keep the fallback for historical/custom Channel U codes.

Also persist `candidate.rule_code` into the `highlight_pos` payload (`pos["rule_code"] = candidate.rule_code`) for every candidate. Today only `recon_detail` is written into `highlight_pos` (`audit_pipeline.py:257-258`), so text-rule codes (`TEXT-…`) never reach the frontend and the design's "历史数据可按 TEXT- 规则码回退" fallback is unreachable. `highlight_pos` is JSONB — no schema change. Cover this with an assertion in the Step 1 tests, and have the frontend read it as another `ruleCode` source in `issueRuleCode`.

- [ ] **Step 5: Verify backend audit tests**

Run:

```bash
cd backend && pytest tests/test_audit_pipeline_units.py tests/test_audit_pipeline_file_path_scope.py tests/test_channel_u_service.py -v
```

Expected: PASS.

## Task 3: Expose scoped UFA reconciliation results

**Files**

- Modify: `backend/app/routers/reconciliation.py:5-9, 76-91, 307-351`
- Test: `backend/tests/test_ufa_reconciliations_api.py`

- [ ] **Step 1: Extend API tests for scope and stable IDs**

Create both current and cross runs, then assert:

```python
current = client.get(
    f"/api/reports/{report.id}/ufa-reconciliations",
    params={"scope": "current"},
)
cross = client.get(
    f"/api/reports/{report.id}/ufa-reconciliations",
    params={"scope": "cross"},
)
invalid = client.get(
    f"/api/reports/{report.id}/ufa-reconciliations",
    params={"scope": "other"},
)

assert current.status_code == 200
assert current.json()["scope"] == "current"
assert current.json()["results"][0]["id"] == str(current_result.id)
assert cross.status_code == 200
assert cross.json()["scope"] == "cross"
assert cross.json()["results"][0]["id"] == str(cross_result.id)
assert invalid.status_code == 422
```

- [ ] **Step 2: Run and verify RED**

Run:

```bash
cd backend && pytest tests/test_ufa_reconciliations_api.py -v
```

Expected: FAIL because scope is hard-coded to current and response rows omit IDs.

- [ ] **Step 3: Add typed scope and response fields**

> **Scope union (2026-07-31 review):** the workspace already exposes `Literal["current", "cross", "audit"]` in three places — the response model (`reconciliation.py:110`), this route's query param (`:381`), and the export endpoint (`:517`). Keep the three-value union: dropping `"audit"` changes existing behavior outside this feature's scope. The snippets below show `Literal["current", "cross"]` for brevity — apply them as additive changes on top of the existing union. The frontend only ever requests `current`/`cross`, so the frontend `UfaReconciliationScope` type stays two-valued. Also add the export endpoint (`/ufa-reconciliations/export`, which shares the scope param and row mapping) to this task's regression coverage.

Use:

```python
from typing import Any, Literal
from fastapi import APIRouter, Depends, HTTPException, Query

class UFAReconciliationResultOut(BaseModel):
    id: str
    rule_code: str
    rule_name: str
    formula: str
    status: str
    severity: str
    left_value: str | None = None
    right_value: str | None = None
    diff_value: str | None = None
    message: str | None = None

class UFAReconciliationsOut(BaseModel):
    report_id: str
    run_id: str | None = None
    scope: Literal["current", "cross"]
    results: list[UFAReconciliationResultOut]
```

Change the route signature and query:

```python
def get_ufa_reconciliations(
    report_id: uuid.UUID,
    scope: Literal["current", "cross"] = Query("current"),
    db: Session = Depends(get_db),
    _user=Depends(get_current_user),
):
    ...
    .filter(
        UFAReconciliationRun.report_id == report_id,
        UFAReconciliationRun.scope == scope,
    )
```

Include `scope=scope` in empty/success responses and `id=str(r.id)` in each result.

- [ ] **Step 4: Run API tests**

Run:

```bash
cd backend && pytest tests/test_ufa_reconciliations_api.py tests/test_ufa_fields_api.py -v
```

Expected: PASS.

## Task 4: Map scoped results and load all issues

**Files**

- Modify: `frontend/src/api/report.ts:39-86, 252-267, 598-633`
- Modify: `frontend/src/stores/audit.ts:85-101`
- Create: `frontend/src/api/__tests__/reportUfa.spec.ts`

- [ ] **Step 1: Write failing API tests**

Mock `client.get` and assert scope, IDs, safe defaults, and pagination:

```typescript
const rawIssue = (id: string) => ({
  id,
  report_id: 'report-1',
  severity: 'warning',
  section: 'sec1',
  section_title: '第一节',
  title: `问题 ${id}`,
  description: '问题描述',
  rule_id: null,
  highlight_pos: null,
  status: '待处理',
})

it('maps scoped UFA results with a stable id', async () => {
  vi.mocked(client.get).mockResolvedValueOnce({
    data: {
      report_id: 'report-1',
      run_id: 'run-1',
      scope: 'cross',
      results: [{
        id: 'result-1',
        rule_code: 'X-1',
        rule_name: null,
        formula: null,
        status: 'failed',
        severity: 'danger',
        left_value: '1',
        right_value: '2',
        diff_value: '1',
        message: null,
      }],
    },
  })

  const result = await getUfaReconciliations('report-1', 'cross')

  expect(client.get).toHaveBeenCalledWith(
    '/reports/report-1/ufa-reconciliations',
    { params: { scope: 'cross' } },
  )
  expect(result.results[0]).toMatchObject({
    id: 'result-1',
    ruleName: '未命名规则',
    formula: '',
  })
})

it('loads every issue page without duplication', async () => {
  vi.mocked(client.get)
    .mockResolvedValueOnce({ data: { total: 3, page: 1, page_size: 2, items: [rawIssue('1'), rawIssue('2')] } })
    .mockResolvedValueOnce({ data: { total: 3, page: 2, page_size: 2, items: [rawIssue('3')] } })

  const result = await getAllIssues('report-1', {}, 2)

  expect(result.items.map(item => item.id)).toEqual(['1', '2', '3'])
  expect(result.total).toBe(3)
})
```

- [ ] **Step 2: Run and verify RED**

Run:

```bash
cd frontend && npx vitest run src/api/__tests__/reportUfa.spec.ts
```

Expected: FAIL because scope/ID/default mapping and `getAllIssues` are absent.

- [ ] **Step 3: Implement scoped mapping**

Extend the types:

```typescript
export type UfaReconciliationScope = 'current' | 'cross'

export interface ReconciliationDetail {
  formula?: string
  leftValue?: string | null
  rightValue?: string | null
  status?: string
  ruleCode?: string | null
  ruleName?: string | null
  scope?: UfaReconciliationScope
}

// Replace both nested reconciliation object declarations in Issue with:
// highlightPos.recon?: ReconciliationDetail
// reconDetail?: ReconciliationDetail | null

export interface UfaReconciliationResult {
  id: string
  ruleCode: string
  ruleName: string
  formula: string
  status: string
  severity: string
  leftValue: string | null
  rightValue: string | null
  diffValue: string | null
  message: string | null
}

export interface UfaReconciliationsResponse {
  reportId: string
  runId: string | null
  scope: UfaReconciliationScope
  results: UfaReconciliationResult[]
}
```

In both `highlightPos.recon` and `reconDetail` branches of `mapIssue`, add:

```typescript
scope: data.highlight_pos.recon.scope,
```

Call with params and map safe values:

```typescript
export async function getUfaReconciliations(
  reportId: string,
  scope: UfaReconciliationScope = 'current',
): Promise<UfaReconciliationsResponse> {
  const res = await client.get(`/reports/${reportId}/ufa-reconciliations`, {
    params: { scope },
  })
  return {
    reportId: String(res.data.report_id ?? reportId),
    runId: res.data.run_id ?? null,
    scope,
    results: Array.isArray(res.data.results)
      ? res.data.results.map((row: any) => ({
          id: String(row.id ?? ''),
          ruleCode: String(row.rule_code ?? 'UNKNOWN'),
          ruleName: String(row.rule_name ?? '未命名规则'),
          formula: String(row.formula ?? ''),
          status: String(row.status ?? 'invalid'),
          severity: String(row.severity ?? 'warning'),
          leftValue: row.left_value == null ? null : String(row.left_value),
          rightValue: row.right_value == null ? null : String(row.right_value),
          diffValue: row.diff_value == null ? null : String(row.diff_value),
          message: row.message == null ? null : String(row.message),
        }))
      : [],
  }
}
```

- [ ] **Step 4: Implement complete issue pagination**

Extract the existing optional `getIssues` parameter object into a named type:

```typescript
export interface IssueQuery {
  severity?: string
  status?: string
  sectionId?: string
  page?: number
  pageSize?: number
}
```

Use `IssueQuery` in `getIssues`, then add:

```typescript
export async function getAllIssues(
  reportId: string,
  params: Omit<IssueQuery, 'page' | 'pageSize'> = {},
  pageSize = 100,
): Promise<IssueListResponse> {
  const items: Issue[] = []
  let page = 1
  let total = 0

  do {
    const result = await getIssues(reportId, { ...params, page, pageSize })
    total = result.total
    items.push(...result.items)
    if (result.items.length === 0) break
    page += 1
  } while (items.length < total)

  const uniqueItems = Array.from(new Map(items.map(item => [item.id, item])).values())
  return { total, page: 1, pageSize, items: uniqueItems }
}
```

Update `audit.ts` to import and call `getAllIssues`, preserving the current error behavior.

- [ ] **Step 5: Run API and store tests**

Create `frontend/src/stores/__tests__/audit.spec.ts`, mock `getAllIssues`, call `store.loadIssues('report-1')`, and assert the store receives all returned rows:

```typescript
const issue = (id: string): Issue => ({ id } as Issue)

it('stores the complete issue result', async () => {
  vi.mocked(getAllIssues).mockResolvedValue({
    total: 2,
    page: 1,
    pageSize: 100,
    items: [issue('1'), issue('2')],
  })
  const store = useAuditStore()

  await store.loadIssues('report-1')

  expect(store.issues.map(item => item.id)).toEqual(['1', '2'])
  expect(store.issuesTotal).toBe(2)
})
```

Run:

```bash
cd frontend && npx vitest run src/api/__tests__/reportUfa.spec.ts src/stores/__tests__/audit.spec.ts
```

Expected: PASS.

## Task 5: Build one production audit-panel classifier

**Files**

- Create: `frontend/src/views/audit-workbench/auditPanelClassification.ts`
- Create: `frontend/src/views/audit-workbench/__tests__/auditPanelClassification.spec.ts`
- Modify: `frontend/src/views/audit-workbench/__tests__/ufaReconciliations.spec.ts`
- Modify: `frontend/src/views/audit-workbench/__tests__/issuePresentation.spec.ts`

- [ ] **Step 1: Write failing classification tests**

Cover the accepted product rules:

```typescript
const issue = (overrides: Partial<Issue>): Issue => ({
  id: 'issue-default',
  reportId: 'report-1',
  severity: 'warning',
  section: 'sec1',
  sectionTitle: '第一节',
  title: '审核问题',
  description: '问题描述',
  ruleId: null,
  highlightPos: null,
  status: '待处理',
  handler: null,
  handledAt: null,
  createdAt: null,
  diffValue: '',
  aiSuggestion: null,
  fundType: null,
  issueSource: null,
  elementType: null,
  reconDetail: null,
  ...overrides,
})

const ufa = (
  overrides: Partial<UfaReconciliationResult>,
): UfaReconciliationResult => ({
  id: 'ufa-default',
  ruleCode: 'UFA-DEFAULT',
  ruleName: '默认规则',
  formula: '',
  status: 'pass',
  severity: 'warning',
  leftValue: null,
  rightValue: null,
  diffValue: null,
  message: null,
  ...overrides,
})

const comparison = (
  overrides: Partial<ComparisonPanelRow>,
): ComparisonPanelRow => ({
  stableKey: 'comparison-default',
  ruleCode: 'MATRIX-DEFAULT',
  field: '默认字段',
  reportValue: '1',
  sourceValues: { sec3: '2', bs: '—', eq: '—', port: '—' },
  matchState: 'match',
  ...overrides,
})

describe('buildAuditPanelModel', () => {
  it('uses provenance instead of severity to classify text', () => {
    const dataInfo = issue({ id: 'data', severity: 'info', elementType: 'data' })
    const textWarning = issue({ id: 'text', severity: 'warning', elementType: 'text' })

    const model = buildAuditPanelModel({
      issues: [dataInfo, textWarning],
      comparisons: [],
      current: [],
      cross: [],
    })

    expect(model.text.map(item => item.id)).toEqual(['text'])
    expect(model.issues.map(item => item.id)).toContain('data')
  })

  it('summarizes failures but not pass or skipped results', () => {
    const model = buildAuditPanelModel({
      issues: [],
      comparisons: [comparison({ stableKey: 'm1', matchState: 'mismatch' })],
      current: [
        ufa({ id: 'pass', status: 'pass' }),
        ufa({ id: 'fail', status: 'failed' }),
        ufa({ id: 'skip', status: 'skipped' }),
      ],
      cross: [],
    })

    expect(model.issues.map(item => item.stableKey)).toEqual(
      expect.arrayContaining(['comparison:m1', 'ufa-current:fail']),
    )
    expect(model.issues.map(item => item.stableKey)).not.toEqual(
      expect.arrayContaining(['ufa-current:pass', 'ufa-current:skip']),
    )
  })

  it('keeps malformed and unknown records visible', () => {
    const model = buildAuditPanelModel({
      issues: [issue({ id: 'unknown', issueSource: 'new_source', title: '' })],
      comparisons: [],
      current: [ufa({ id: '', ruleCode: '', status: '' })],
      cross: [],
    })

    expect(model.issues.some(item => item.dataQuality !== 'valid')).toBe(true)
    expect(model.invalidCount).toBeGreaterThan(0)
  })

  it('deduplicates an audit issue and its UFA failure', () => {
    const model = buildAuditPanelModel({
      issues: [issue({
        id: 'issue-1',
        issueSource: 'data_validator',
        reconDetail: { ruleCode: 'UFA-1', status: 'failed' },
      })],
      comparisons: [],
      current: [ufa({ id: 'result-1', ruleCode: 'UFA-1', status: 'failed' })],
      cross: [],
    })

    expect(model.issues.filter(item => item.ruleCode === 'UFA-1')).toHaveLength(1)
  })

  it('does not merge rows that share a ruleCode across locations', () => {
    const model = buildAuditPanelModel({
      issues: [
        issue({ id: 'a', issueSource: 'data_validator', section: 'table_1', reconDetail: { ruleCode: 'UFA-1', status: 'failed' } }),
        issue({ id: 'b', issueSource: 'data_validator', section: 'table_2', reconDetail: { ruleCode: 'UFA-1', status: 'failed' } }),
      ],
      comparisons: [],
      current: [],
      cross: [],
    })

    expect(model.issues.filter(item => item.ruleCode === 'UFA-1')).toHaveLength(2)
  })

  it('keeps tab badges consistent with their lists', () => {
    const model = buildAuditPanelModel({
      issues: [issue({ id: 't1', elementType: 'text' })],
      comparisons: [comparison({ stableKey: 'm1', matchState: 'mismatch' })],
      current: [ufa({ id: 'f1', status: 'failed' }), ufa({ id: 'p1', status: 'pass' })],
      cross: [],
    })
    const counts = Object.fromEntries(model.tabs.map(tab => [tab.key, tab.count]))

    expect(counts.issues).toBe(model.issues.length)
    expect(counts.text).toBe(model.text.length)
    expect(counts.compare).toBe(1)
    expect(counts.current).toBe(1)
  })
})
```

- [ ] **Step 2: Run and verify RED**

Run:

```bash
cd frontend && npx vitest run src/views/audit-workbench/__tests__/auditPanelClassification.spec.ts
```

Expected: FAIL because the module does not exist.

- [ ] **Step 3: Define focused public types and status helpers**

The production module must export:

```typescript
export type PanelTabKey = 'issues' | 'compare' | 'current' | 'cross' | 'text'
export type PanelResourceStatus = 'loading' | 'ready' | 'empty' | 'filtered-empty' | 'error'
export type DataQuality = 'valid' | 'unclassified' | 'invalid'
export type UfaFilter = 'all' | 'mismatch'

export interface PanelFinding {
  id: string
  stableKey: string
  issueId: string | null
  source: PanelTabKey
  ruleCode: string
  title: string
  description: string
  severity: 'danger' | 'warning' | 'info' | 'skip'
  status: string
  dataQuality: DataQuality
  original: unknown
}

export interface ComparisonPanelRow {
  stableKey: string
  ruleCode: string
  field: string
  reportValue: string
  sourceValues: Record<'sec3' | 'bs' | 'eq' | 'port', string>
  matchState: 'match' | 'tolerance' | 'mismatch'
}

export interface CrossPanelRow {
  stableKey: string
  source: 'ufa-cross' | 'legacy-cross'
  ruleCode: string
  field: string
  currentValue: string
  previousValue: string
  status: string
  severity: 'danger' | 'warning' | 'info'
}

export interface AuditPanelInput {
  issues: Issue[]
  comparisons: ComparisonPanelRow[]
  current: UfaReconciliationResult[]
  cross: CrossPanelRow[]
}

export interface AuditPanelModel {
  issues: PanelFinding[]
  text: Issue[]
  tabs: Array<{ key: PanelTabKey; label: string; count: number }>
  invalidCount: number
}

export const ACTIONABLE_STATUSES = new Set([
  'failed',
  'evaluation_failed',
  'field_missing',
  'formula_parse_failed',
  'fail',
  'invalid',
])
const NON_ACTIONABLE_STATUSES = new Set([
  'pass',
  'passed',
  'skipped',
  'match',
  'tolerance',
  'success',
])

export function isActionableStatus(status?: string | null): boolean {
  if (!status) return true
  if (ACTIONABLE_STATUSES.has(status)) return true
  return !NON_ACTIONABLE_STATUSES.has(status)
}

export function filterUfaReconciliations(
  rows: UfaReconciliationResult[],
  filter: UfaFilter,
): UfaReconciliationResult[] {
  return filter === 'all' ? rows : rows.filter(row => isActionableStatus(row.status))
}
```

- [ ] **Step 4: Implement deterministic issue classification**

Use this precedence (`'general'` = 无来源元数据的普通审核问题，属有效记录；`'unknown'` = 携带了来源元数据但无法识别 → 按设计 §2.4 标记“未分类”):

```typescript
export function classifyIssue(issue: Issue): 'text' | 'data' | 'general' | 'unknown' {
  if (issue.elementType === 'text' || issue.issueSource === 'ai_audit') return 'text'
  if (issue.elementType === 'data' || issue.issueSource === 'data_validator') return 'data'

  const ruleCode = issue.reconDetail?.ruleCode ?? ''
  if (ruleCode.startsWith('TEXT-')) return 'text'
  if (/^(UFA-|DB-|CY-)/.test(ruleCode)) return 'data'

  if (/文字|披露|模板|用词/.test(issue.title ?? '')) return 'text'
  if (!issue.issueSource && !issue.elementType) return 'general'
  return 'unknown'
}
```

Build findings with safe labels and canonical keys. The implementation should follow this complete control flow:

```typescript
function issueRuleCode(issue: Issue): string {
  return (
    issue.reconDetail?.ruleCode ||
    issue.highlightPos?.recon?.ruleCode ||
    // persisted by Task 2 for candidates without recon_detail (e.g. TEXT- rules)
    (issue.highlightPos as { rule_code?: string } | null)?.rule_code ||
    ''
  )
}

function canonicalKey(finding: PanelFinding): string {
  if (finding.ruleCode && finding.ruleCode !== 'UNKNOWN') {
    const detail = finding.original as Issue
    const scope = detail.reconDetail?.scope || detail.highlightPos?.recon?.scope || finding.source
    // 设计 §6：稳定键 = 来源 + scope + ruleCode + 定位字段。缺定位字段会把
    // 同 ruleCode 不同表/章节的记录错误合并，静默丢失记录。
    const locator =
      detail.section ||
      (finding.original as { field?: string }).field ||
      ''
    return `${scope}:${finding.ruleCode}:${locator}`
  }
  return finding.stableKey
}

function findingFromIssue(issue: Issue): PanelFinding {
  const classification = classifyIssue(issue)
  const ruleCode = issueRuleCode(issue) || 'UNKNOWN'
  return {
    id: issue.id,
    stableKey: `issue:${issue.id}`,
    issueId: issue.id,
    source: classification === 'text' ? 'text' : 'issues',
    ruleCode,
    title: issue.title || '未命名问题',
    description: issue.description || '暂无详情',
    severity: issue.severity || 'warning',
    status: issue.status || 'invalid',
    dataQuality: classification === 'unknown'
      ? 'unclassified'
      : (!issue.title || !issue.status ? 'invalid' : 'valid'),
    original: issue,
  }
}

function findingFromUfa(
  row: UfaReconciliationResult,
  source: 'current' | 'cross',
): PanelFinding {
  return {
    id: row.id || `${source}:${row.ruleCode}`,
    stableKey: `ufa-${source}:${row.id || row.ruleCode}`,
    issueId: null,
    source,
    ruleCode: row.ruleCode || 'UNKNOWN',
    title: row.ruleName || '未命名规则',
    description: row.message || '暂无详情',
    severity: (['danger', 'warning', 'info', 'skip'].includes(row.severity)
      ? row.severity
      : 'warning') as PanelFinding['severity'],
    status: row.status || 'invalid',
    dataQuality: row.id && row.ruleCode && row.status ? 'valid' : 'invalid',
    original: row,
  }
}

export function buildAuditPanelModel(input: AuditPanelInput): AuditPanelModel {
  const classifiedIssues = input.issues.map(findingFromIssue)
  const text = input.issues.filter(issue => classifyIssue(issue) === 'text')
  // AuditIssue rows are findings by definition. Text findings remain in the
  // problem summary while also appearing in the dedicated text tab.
  const ordinary = classifiedIssues
  const specialized: PanelFinding[] = [
    ...input.current
      .filter(row => isActionableStatus(row.status))
      .map(row => findingFromUfa(row, 'current')),
    ...input.cross
      .filter(row => isActionableStatus(row.status))
      .map(findingFromCross),
    ...input.comparisons
      .filter(row => row.matchState === 'mismatch')
      .map(findingFromComparison),
  ]

  const deduplicated = new Map<string, PanelFinding>()
  for (const finding of [...specialized, ...ordinary]) {
    const key = canonicalKey(finding)
    const existing = deduplicated.get(key)
    if (!existing || finding.issueId) deduplicated.set(key, finding)
  }
  const issues = [...deduplicated.values()]

  return {
    issues,
    text,
    tabs: [
      { key: 'issues', label: '问题清单', count: issues.length },
      { key: 'compare', label: '多源比对', count: input.comparisons.filter(row => row.matchState === 'mismatch').length },
      { key: 'current', label: '当期比对', count: input.current.filter(row => isActionableStatus(row.status)).length },
      { key: 'cross', label: '跨期比对', count: input.cross.filter(row => isActionableStatus(row.status)).length },
      { key: 'text', label: '文字校验', count: text.length },
    ],
    invalidCount: issues.filter(item => item.dataQuality !== 'valid').length,
  }
}
```

Use these normalizers for the other two sources:

```typescript
function findingFromComparison(row: ComparisonPanelRow): PanelFinding {
  return {
    id: row.stableKey,
    stableKey: `comparison:${row.stableKey}`,
    issueId: null,
    source: 'compare',
    ruleCode: row.ruleCode || 'UNKNOWN',
    title: row.field || '未命名字段',
    description: '多源数据不一致',
    severity: 'warning',
    status: row.matchState,
    dataQuality: row.stableKey && row.field ? 'valid' : 'invalid',
    original: row,
  }
}

function findingFromCross(row: CrossPanelRow): PanelFinding {
  return {
    id: row.stableKey,
    stableKey: `cross:${row.stableKey}`,
    issueId: null,
    source: 'cross',
    ruleCode: row.ruleCode || 'UNKNOWN',
    title: row.field || '未命名跨期规则',
    description: `${row.currentValue || '—'} / ${row.previousValue || '—'}`,
    severity: row.severity,
    status: row.status || 'invalid',
    dataQuality: row.stableKey && row.ruleCode && row.status ? 'valid' : 'invalid',
    original: row,
  }
}
```

- [ ] **Step 5: Keep tests coupled to production code**

Replace the local `filterUfaReconciliations` in `ufaReconciliations.spec.ts` with:

```typescript
import { filterUfaReconciliations } from '../auditPanelClassification'
```

Extend `issuePresentation.spec.ts` to assert `elementType='text'` and `elementType='data'` behavior.

- [ ] **Step 6: Run classifier tests**

Run:

```bash
cd frontend && npx vitest run \
  src/views/audit-workbench/__tests__/auditPanelClassification.spec.ts \
  src/views/audit-workbench/__tests__/ufaReconciliations.spec.ts \
  src/views/audit-workbench/__tests__/issuePresentation.spec.ts
```

Expected: PASS with no warnings.

## Task 6: Integrate independent tab resources in the composable

**Files**

- Modify: `frontend/src/views/audit-workbench/useAuditWorkbench.ts:78-216, 641-660`
- Test: `frontend/src/views/audit-workbench/__tests__/auditPanelClassification.spec.ts`

- [ ] **Step 1: Add failing resource-state tests**

Add:

```typescript
it('distinguishes empty, filtered-empty, and error', () => {
  expect(resolvePanelResourceStatus({ loading: false, error: null, total: 0, visible: 0 }))
    .toBe('empty')
  expect(resolvePanelResourceStatus({ loading: false, error: null, total: 2, visible: 0 }))
    .toBe('filtered-empty')
  expect(resolvePanelResourceStatus({ loading: false, error: '请求失败', total: 2, visible: 2 }))
    .toBe('error')
})

it('keeps sibling tab data when one request fails', async () => {
  // Mock the API module so getUfaReconciliations(rid, 'cross') rejects while
  // every other request resolves with one row. Shape the loader as small
  // per-tab request functions so this is unit-testable.
  const panel = await loadPanelResources('report-1')

  expect(panel.crossError.value).toBeTruthy()
  expect(panel.currentError.value).toBeNull()
  expect(panel.ufaCurrentResults.value).toHaveLength(1)
  expect(panel.crossResults.value).toHaveLength(0)
})
```

- [ ] **Step 2: Run and verify RED**

Run:

```bash
cd frontend && npx vitest run src/views/audit-workbench/__tests__/auditPanelClassification.spec.ts
```

Expected: FAIL because `resolvePanelResourceStatus` is absent.

- [ ] **Step 3: Implement the state helper**

```typescript
export function resolvePanelResourceStatus(input: {
  loading: boolean
  error: string | null
  total: number
  visible: number
}): PanelResourceStatus {
  if (input.loading) return 'loading'
  if (input.error) return 'error'
  if (input.total === 0) return 'empty'
  if (input.visible === 0) return 'filtered-empty'
  return 'ready'
}

/** 设计 §5：当期/跨期需区分“无结果”与“全部通过”。 */
export function isAllPassed(rows: Array<{ status?: string | null }>): boolean {
  return rows.length > 0 && rows.every(row => !isActionableStatus(row.status))
}
```

- [ ] **Step 4: Add independent data/error/loading state**

In `useAuditWorkbench` keep separate refs for:

```typescript
const ufaCurrentResults = ref<UfaReconciliationResult[]>([])
const ufaCrossResults = ref<UfaReconciliationResult[]>([])
const comparisonError = ref<string | null>(null)
const currentError = ref<string | null>(null)
const crossError = ref<string | null>(null)
const comparisonLoading = ref(false)
const currentLoading = ref(false)
const crossLoading = ref(false)
```

Load independent requests with `Promise.allSettled`, or small request functions whose `catch` updates only their own error. Do not clear another tab's data. Call:

```typescript
getUfaReconciliations(rid, 'current')
getUfaReconciliations(rid, 'cross')
getReconciliationMatrix(rid)
getCrossPeriod(rid)
```

Normalize UFA cross rows and legacy cross rows into the existing cross display shape with `stableKey` and `source`, then merge them into a single `crossResults` computed list — this is the name Step 5 feeds into the panel model. Per design §4.2 ("以来源和稳定键去重"), dedupe across the two sources: when a UFA-cross row and a legacy-cross row identify the same rule/field, keep the UFA row (it carries a backend ID) and count the collision for the invalid-notice. Cover the merge/dedup with a unit test.

- [ ] **Step 5: Build one computed panel model**

```typescript
const auditPanelModel = computed(() => buildAuditPanelModel({
  issues: auditStore.issues,
  comparisons: compareResults.value,
  current: ufaCurrentResults.value,
  cross: crossResults.value,
}))
```

Derive `filteredIssues`, `textChecks`, tab counts, filtered current/cross rows, and `issueStats` from this model. Remove severity/title filtering from the composable and remove classification filters from the Vue template.

- [ ] **Step 6: Fix comparison source IDs in the model**

Use the `ComparisonPanelRow` keyed value map defined in Task 5:

```typescript
interface ComparisonPanelRow {
  stableKey: string
  ruleCode: string
  field: string
  reportValue: string
  sourceValues: Record<'sec3' | 'bs' | 'eq' | 'port', string>
  matchState: 'match' | 'tolerance' | 'mismatch'
}
```

Populate source values using the backend source identifier, defaulting missing values to `—`.

- [ ] **Step 7: Run workbench unit tests**

Run:

```bash
cd frontend && npx vitest run src/views/audit-workbench/__tests__/
```

Expected: PASS.

## Task 7: Render the unified model and explicit states

**Files**

- Modify: `frontend/src/views/AuditWorkbenchView.vue:1-92, 291-551, related styles`

- [ ] **Step 1: Replace inline tab definitions**

Consume `auditPanelModel.tabs`, where each tab contains `key`, `label`, and `count`. The template becomes:

```vue
<span
  v-for="tab in auditPanelModel.tabs"
  :key="tab.key"
  class="right-tab-item"
  :class="{ active: activeRightTab === tab.key }"
  @click="activeRightTab = tab.key"
>
  {{ tab.label }}
  <span v-if="tab.count > 0" class="tab-count">{{ tab.count }}</span>
</span>
```

- [ ] **Step 2: Render normalized issue findings safely**

Use `finding.stableKey`. Only show workflow buttons when `finding.issueId` exists:

```vue
<div
  v-for="finding in auditPanelModel.issues"
  :key="finding.stableKey"
  class="issue-card"
  :class="[finding.severity, `quality-${finding.dataQuality}`]"
>
  <span v-if="finding.dataQuality !== 'valid'" class="issue-data-quality">
    {{ finding.dataQuality === 'invalid' ? '数据异常' : '未分类' }}
  </span>
  <span class="issue-title">{{ finding.title || '未命名问题' }}</span>
  <div class="issue-desc">{{ finding.description || '暂无详情' }}</div>
  <div v-if="finding.issueId" class="issue-actions">
    <!-- preserve the existing action buttons and handlers -->
  </div>
</div>
```

- [ ] **Step 3: Render independent resource states**

For each specialized tab, render in this order:

```vue
<div v-if="tabState.status === 'loading'" class="panel-state">正在加载…</div>
<div v-else-if="tabState.status === 'error'" class="panel-state panel-state-error">
  <span>{{ tabState.error }}</span>
  <button class="btn btn-sm" @click="retryTab(activeRightTab)">重试</button>
</div>
<div v-else-if="tabState.status === 'empty'" class="panel-state">
  暂无校验结果
</div>
<div v-else-if="tabState.status === 'filtered-empty'" class="panel-state">
  当前筛选无匹配结果
</div>
```

Use source-specific text for “无上期报告” where the legacy cross API provides that reason. When the active filter hides every row because they all passed (`isAllPassed`), render “全部通过” instead of the generic filtered-empty message, so the cross/current tabs distinguish 无上期报告 / 无结果 / 全部通过 per design §5.

- [ ] **Step 4: Use stable keys and safe fields**

Change:

```vue
:key="row.ruleCode"
```

to:

```vue
:key="row.id || row.stableKey"
```

Render absent values as `—`, unknown statuses with the danger/anomaly style, and an invalid-count notice above otherwise valid rows.

- [ ] **Step 4b: Verify the card display hierarchy (design §7)**

Result cards in every specialized tab must render, in order: (1) status label, rule name, rule code; (2) left value, right value, diff or key summary; (3) source, section, and rule type; (4) formula, error message, or suggestion — with `—` for missing values and the existing color variables. Where the current view already renders these, pin the structure with a component test so the model refactor cannot silently regress it.

- [ ] **Step 5: Render comparison columns from source IDs**

```vue
<td
  v-for="source in compareSources.filter(item => item.checked)"
  :key="source.id"
>
  {{ row.sourceValues[source.id] ?? '—' }}
</td>
```

Remove the mismatched `val/ta/idx/pos` checks and update the stale “4 tabs” file comment to “5 tabs”.

- [ ] **Step 6: Run workbench tests and type-check**

Run:

```bash
cd frontend && npx vitest run src/views/audit-workbench/__tests__/
cd frontend && npm run build
```

Expected: all tests PASS and Vue/TypeScript build exits 0.

## Task 8: Final regression and audit

**Files**

- Review only: every file listed in the file map.

- [ ] **Step 1: Run backend regression set**

```bash
cd backend && pytest \
  tests/test_audit_pipeline_units.py \
  tests/test_audit_pipeline_file_path_scope.py \
  tests/test_channel_u_service.py \
  tests/test_ufa_issue_presentation.py \
  tests/test_ufa_reconciliations_api.py \
  tests/test_ufa_fields_api.py \
  tests/test_ufa_reconciliation_engine.py \
  -v
```

Expected: PASS, including the `/ufa-reconciliations/export` scope cases added in Task 3.

- [ ] **Step 2: Run frontend regression set**

```bash
cd frontend && npx vitest run \
  src/api/__tests__/reportUfa.spec.ts \
  src/views/audit-workbench/__tests__/
cd frontend && npm run build
```

Expected: PASS and build exits 0.

- [ ] **Step 3: Verify live behavior**

With the already running application:

1. Open `http://localhost:5173`.
2. Select a report with Channel U results.
3. Confirm current pass rows remain in “当期比对” and do not appear in “文字校验” or “问题清单”.
4. Confirm failed current/cross/multi-source rows appear in their specialized tab and once in “问题清单”.
5. Confirm an info-severity text issue appears in “文字校验”, while an info-severity data issue does not.
6. Apply “只显示不一致” and verify the source-empty and filtered-empty messages differ.
7. Simulate one failed API request and confirm other tabs retain their data.
8. Toggle all comparison sources and confirm table headers and body cells remain aligned.

- [ ] **Step 4: Review diffs and workspace hygiene**

Run:

```bash
git diff --check
git status --short
```

Confirm:

- no unrelated tracked files changed by this task;
- pre-existing uncommitted UFA changes remain intact;
- no debug logging, temporary scripts, generated build output, or `.superpowers/` artifacts are staged;
- the design and plan documents match the implemented behavior.
