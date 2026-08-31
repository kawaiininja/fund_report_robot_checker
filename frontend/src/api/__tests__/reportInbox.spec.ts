import { describe, it, expect, vi, beforeEach } from 'vitest'
import { mapCurrentAuditing, getCurrentAuditingReport, mapReport } from '../report'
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

describe('mapCurrentAuditing', () => {
  it('maps inbox counts', () => {
    expect(mapCurrentAuditing({ report_id: null, in_progress_count: 2, pending_review_count: 0 }))
      .toEqual({ reportId: null, inProgressCount: 2, pendingReviewCount: 0 })
  })

  it('uses defaults for missing fields', () => {
    expect(mapCurrentAuditing({})).toEqual({ reportId: null, inProgressCount: 0, pendingReviewCount: 0 })
  })
})

describe('getCurrentAuditingReport', () => {
  beforeEach(() => {
    vi.clearAllMocks()
  })

  it('calls /reports/current-auditing and maps counts', async () => {
    vi.mocked(client.get).mockResolvedValueOnce({
      data: { report_id: 'r-next', in_progress_count: 1, pending_review_count: 3 },
    })
    const result = await getCurrentAuditingReport()
    expect(client.get).toHaveBeenCalledWith('/reports/current-auditing')
    expect(result).toEqual({ reportId: 'r-next', inProgressCount: 1, pendingReviewCount: 3 })
  })
})

describe('mapReport', () => {
  it('maps audit_verdict to auditVerdict', () => {
    const report = mapReport({
      id: 'r1',
      report_type: 'annual',
      period_end: '2024-12-31',
      status: 'pending',
      version: '1',
      audit_verdict: '通过',
    })
    expect(report.auditVerdict).toBe('通过')
  })

  it('defaults auditVerdict to null when absent', () => {
    const report = mapReport({
      id: 'r1',
      report_type: 'annual',
      period_end: '2024-12-31',
      status: 'pending',
      version: '1',
    })
    expect(report.auditVerdict).toBeNull()
  })
})
