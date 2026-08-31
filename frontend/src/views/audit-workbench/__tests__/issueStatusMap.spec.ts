import { describe, it, expect } from 'vitest'
import { mapWorkbenchIssueStatus } from '../issueStatusMap'

describe('mapWorkbenchIssueStatus', () => {
  it('maps AI action labels to backend statuses', () => {
    expect(mapWorkbenchIssueStatus('已采纳')).toBe('已确认')
    expect(mapWorkbenchIssueStatus('已拒绝')).toBe('已驳回')
    expect(mapWorkbenchIssueStatus('已忽略')).toBe('已忽略')
  })
})
