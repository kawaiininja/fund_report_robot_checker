import { describe, expect, it } from 'vitest'

import { getIssueSourceLabel, isChannelUIssue } from '../issuePresentation'

describe('issuePresentation', () => {
  it('detects Channel U issues by source or UFA rule code', () => {
    expect(isChannelUIssue({ issueSource: 'data_validator', ruleId: null })).toBe(true)
    expect(isChannelUIssue({ issueSource: null, title: '数据稽核：份额变动' })).toBe(true)
    expect(isChannelUIssue({ issueSource: 'rule', title: '期末净值偏差' })).toBe(false)
  })

  it('maps issue source to display label', () => {
    expect(getIssueSourceLabel('data_validator')).toBe('Channel U · 数据稽核')
    expect(getIssueSourceLabel('ai_audit')).toBe('AI 审核')
    expect(getIssueSourceLabel(undefined)).toBe('')
  })
})
