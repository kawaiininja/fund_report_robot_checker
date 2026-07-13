import { describe, it, expect, vi, beforeEach } from 'vitest'
import { getUfaReconciliations, getAllIssues } from '../report'
import type { ReconciliationDetail } from '../report'
import client from '../client'

vi.mock('../client', () => ({
  default: {
    get: vi.fn(),
    post: vi.fn(),
    put: vi.fn(),
    patch: vi.fn(),
    delete: vi.fn(),
  },
}))

/** Minimal raw issue shape matching backend snake_case */
function rawIssue(id: string) {
  return {
    id,
    report_id: 'r1',
    severity: 'warning',
    section: 's',
    section_title: 's',
    title: 't',
    description: 'd',
    rule_id: null,
    highlight_pos: null,
    status: 'pending',
    handler: null,
    handled_at: null,
    created_at: null,
  }
}

// ---------------------------------------------------------------------------
// getUfaReconciliations
// ---------------------------------------------------------------------------

describe('getUfaReconciliations', () => {
  beforeEach(() => {
    vi.clearAllMocks()
  })

  it('calls endpoint with params.scope', async () => {
    vi.mocked(client.get).mockResolvedValueOnce({
      data: { report_id: 'report-1', run_id: null, scope: 'cross', results: [] },
    })
    await getUfaReconciliations('report-1', 'cross')
    expect(client.get).toHaveBeenCalledWith('/reports/report-1/ufa-reconciliations', {
      params: { scope: 'cross' },
    })
  })

  it('defaults scope to "current" when not specified', async () => {
    vi.mocked(client.get).mockResolvedValueOnce({
      data: { report_id: 'r1', run_id: null, scope: 'current', results: [] },
    })
    await getUfaReconciliations('r1')
    expect(client.get).toHaveBeenCalledWith('/reports/r1/ufa-reconciliations', {
      params: { scope: 'current' },
    })
  })

  it('maps top-level scope from response', async () => {
    vi.mocked(client.get).mockResolvedValueOnce({
      data: { report_id: 'report-1', run_id: 'run-abc', scope: 'cross', results: [] },
    })
    const result = await getUfaReconciliations('report-1', 'cross')
    expect(result.scope).toBe('cross')
  })

  it('maps result.id from response', async () => {
    vi.mocked(client.get).mockResolvedValueOnce({
      data: {
        report_id: 'r1',
        run_id: null,
        scope: 'current',
        results: [
          {
            id: 'res-1',
            rule_code: 'R001',
            rule_name: '测试规则',
            formula: 'A=B',
            status: 'pass',
            severity: 'warning',
            left_value: '1',
            right_value: '1',
            diff_value: null,
            message: null,
          },
        ],
      },
    })
    const result = await getUfaReconciliations('r1')
    expect(result.results[0].id).toBe('res-1')
  })

  it('uses safe defaults: null rule_name → "未命名规则", null formula → "", null rule_code → "UNKNOWN"', async () => {
    vi.mocked(client.get).mockResolvedValueOnce({
      data: {
        report_id: 'r1',
        run_id: null,
        scope: 'current',
        results: [
          {
            id: 'x',
            rule_code: null,
            rule_name: null,
            formula: null,
            status: null,
            severity: null,
            left_value: null,
            right_value: null,
            diff_value: null,
            message: null,
          },
        ],
      },
    })
    const result = await getUfaReconciliations('r1')
    const r = result.results[0]
    expect(r.ruleName).toBe('未命名规则')
    expect(r.formula).toBe('')
    expect(r.ruleCode).toBe('UNKNOWN')
    expect(r.status).toBe('invalid')
    expect(r.severity).toBe('warning')
  })

  it('normalizes number and string value fields to string | null', async () => {
    vi.mocked(client.get).mockResolvedValueOnce({
      data: {
        report_id: 'r1',
        run_id: null,
        scope: 'current',
        results: [
          {
            id: 'x',
            rule_code: 'R1',
            rule_name: 'Rule',
            formula: 'A',
            status: 'pass',
            severity: 'info',
            left_value: 100,
            right_value: '90',
            diff_value: 10,
            message: null,
          },
        ],
      },
    })
    const result = await getUfaReconciliations('r1')
    expect(result.results[0].leftValue).toBe('100')
    expect(result.results[0].rightValue).toBe('90')
    expect(result.results[0].diffValue).toBe('10')
  })

  it('normalizes numeric rule metadata and message to strings', async () => {
    vi.mocked(client.get).mockResolvedValueOnce({
      data: {
        report_id: 'r1',
        run_id: null,
        scope: 'current',
        results: [
          {
            id: 1,
            rule_code: 101,
            rule_name: 202,
            formula: 303,
            status: 404,
            severity: 505,
            message: 606,
          },
        ],
      },
    })

    const result = await getUfaReconciliations('r1')
    expect(result.results[0]).toMatchObject({
      id: '1',
      ruleCode: '101',
      ruleName: '202',
      formula: '303',
      status: '404',
      severity: '505',
      message: '606',
    })
  })

  it('returns an empty result list for truthy non-array results', async () => {
    vi.mocked(client.get).mockResolvedValueOnce({
      data: {
        report_id: 'r1',
        run_id: null,
        scope: 'current',
        results: { id: 'not-an-array' },
      },
    })

    await expect(getUfaReconciliations('r1')).resolves.toMatchObject({ results: [] })
  })

  it('normalizes missing id and report metadata, and rejects invalid response scope', async () => {
    vi.mocked(client.get).mockResolvedValueOnce({
      data: {
        report_id: null,
        run_id: 42,
        scope: 'unexpected',
        results: [
          {
            rule_code: 'R1',
            rule_name: 'Rule',
            formula: 'A',
            status: 'pass',
            severity: 'info',
          },
        ],
      },
    })

    const result = await getUfaReconciliations('fallback-report', 'cross')
    expect(result.reportId).toBe('fallback-report')
    expect(result.runId).toBe('42')
    expect(result.scope).toBe('cross')
    expect(result.results[0].id).toBe('')
  })

  it('allows partially populated reconciliation details', () => {
    const detail = { leftValue: null, scope: 'cross' } satisfies ReconciliationDetail
    const emptyDetail: ReconciliationDetail = {}

    expect(detail).toEqual({ leftValue: null, scope: 'cross' })
    expect(emptyDetail).toEqual({})
  })
})

// ---------------------------------------------------------------------------
// getAllIssues
// ---------------------------------------------------------------------------

describe('getAllIssues', () => {
  beforeEach(() => {
    vi.mocked(client.get).mockReset()
  })

  it('loads sequential pages until an empty page and sends page params each time', async () => {
    vi.mocked(client.get)
      .mockResolvedValueOnce({
        data: {
          total: 3,
          page: 1,
          page_size: 2,
          items: [rawIssue('i1'), rawIssue('i2')],
        },
      })
      .mockResolvedValueOnce({
        data: {
          total: 3,
          page: 2,
          page_size: 2,
          items: [rawIssue('i3')],
        },
      })
      .mockResolvedValueOnce({
        data: { total: 3, page: 3, page_size: 2, items: [] },
      })

    const result = await getAllIssues('r1', {}, 2)
    expect(client.get).toHaveBeenNthCalledWith(1, '/reports/r1/issues', {
      params: { page: 1, page_size: 2 },
    })
    expect(client.get).toHaveBeenNthCalledWith(2, '/reports/r1/issues', {
      params: { page: 2, page_size: 2 },
    })
    expect(client.get).toHaveBeenNthCalledWith(3, '/reports/r1/issues', {
      params: { page: 3, page_size: 2 },
    })
    expect(result.items).toHaveLength(3)
    expect(result.total).toBe(3)
    expect(result.items.map((i) => i.id)).toEqual(['i1', 'i2', 'i3'])
  })

  it('stops fetching when a page returns empty items', async () => {
    vi.mocked(client.get)
      .mockResolvedValueOnce({
        data: { total: 5, page: 1, page_size: 2, items: [rawIssue('i1'), rawIssue('i2')] },
      })
      .mockResolvedValueOnce({
        data: { total: 5, page: 2, page_size: 2, items: [] },
      })

    const result = await getAllIssues('r1', {}, 2)
    expect(result.items).toHaveLength(2)
    expect(result.total).toBe(5)
    expect(client.get).toHaveBeenCalledTimes(2)
    expect(client.get).toHaveBeenNthCalledWith(1, '/reports/r1/issues', {
      params: { page: 1, page_size: 2 },
    })
    expect(client.get).toHaveBeenNthCalledWith(2, '/reports/r1/issues', {
      params: { page: 2, page_size: 2 },
    })
  })

  it('stops when no new ids are added (duplicate protection against infinite loop)', async () => {
    vi.mocked(client.get)
      .mockResolvedValueOnce({
        data: { total: 5, page: 1, page_size: 2, items: [rawIssue('i1'), rawIssue('i2')] },
      })
      .mockResolvedValueOnce({
        // Same ids as page 1 – server bug scenario
        data: { total: 5, page: 2, page_size: 2, items: [rawIssue('i1'), rawIssue('i2')] },
      })

    const result = await getAllIssues('r1', {}, 2)
    expect(result.items).toHaveLength(2)
    expect(client.get).toHaveBeenCalledTimes(2)
    expect(client.get).toHaveBeenNthCalledWith(1, '/reports/r1/issues', {
      params: { page: 1, page_size: 2 },
    })
    expect(client.get).toHaveBeenNthCalledWith(2, '/reports/r1/issues', {
      params: { page: 2, page_size: 2 },
    })
  })

  it('continues when total is under-reported and returns at least the unique count', async () => {
    vi.mocked(client.get)
      .mockResolvedValueOnce({
        data: { total: 1, page: 1, page_size: 100, items: [rawIssue('i1')] },
      })
      .mockResolvedValueOnce({
        data: { total: 1, page: 2, page_size: 100, items: [rawIssue('i2')] },
      })
      .mockResolvedValueOnce({
        data: { total: 1, page: 3, page_size: 100, items: [] },
      })

    const result = await getAllIssues('r1', {}, 100)
    expect(client.get).toHaveBeenCalledTimes(3)
    expect(client.get).toHaveBeenNthCalledWith(1, '/reports/r1/issues', {
      params: { page: 1, page_size: 100 },
    })
    expect(client.get).toHaveBeenNthCalledWith(2, '/reports/r1/issues', {
      params: { page: 2, page_size: 100 },
    })
    expect(client.get).toHaveBeenNthCalledWith(3, '/reports/r1/issues', {
      params: { page: 3, page_size: 100 },
    })
    expect(result.total).toBe(2)
    expect(result.items.map((item) => item.id)).toEqual(['i1', 'i2'])
  })

  it('uses last-write-wins for duplicate ids before stopping on no new ids', async () => {
    vi.mocked(client.get)
      .mockResolvedValueOnce({
        data: {
          total: 2,
          page: 1,
          page_size: 2,
          items: [{ ...rawIssue('i1'), title: 'old' }, rawIssue('i2')],
        },
      })
      .mockResolvedValueOnce({
        data: {
          total: 2,
          page: 2,
          page_size: 2,
          items: [{ ...rawIssue('i1'), title: 'new' }],
        },
      })

    const result = await getAllIssues('r1', {}, 2)

    expect(client.get).toHaveBeenCalledTimes(2)
    expect(client.get).toHaveBeenNthCalledWith(1, '/reports/r1/issues', {
      params: { page: 1, page_size: 2 },
    })
    expect(client.get).toHaveBeenNthCalledWith(2, '/reports/r1/issues', {
      params: { page: 2, page_size: 2 },
    })
    expect(result.items.find((item) => item.id === 'i1')?.title).toBe('new')
  })
})
