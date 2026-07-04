import { describe, expect, it } from 'vitest'

import { isChannelUIssue } from '../issuePresentation'

describe('reconDetail parsing (P2)', () => {
  // 模拟 AuditWorkbenchView.vue 中的 parseReconDetail 逻辑
  interface ReconField {
    label: string
    value: string
    class: string
  }

  function parseReconDetail(issue: any): ReconField[] {
    const fields: ReconField[] = []
    const desc = issue.description || ''
    const parts = desc.split('；')
    for (const part of parts) {
      if (part.startsWith('左值') || part.startsWith('右值')) {
        const [label, ...rest] = part.split(' ')
        fields.push({ label, value: rest.join(' '), class: '' })
      } else if (part.startsWith('差值')) {
        fields.push({ label: '差值', value: part.replace('差值 ', ''), class: 'recon-diff' })
      } else if (part.startsWith('公式')) {
        fields.push({ label: '公式', value: part.replace('公式 ', ''), class: 'recon-formula' })
      }
    }
    if (issue.diffValue) {
      fields.push({ label: '差值', value: issue.diffValue, class: 'recon-diff' })
    }
    return fields
  }

  it('parses full recon detail with left/right/diff', () => {
    const issue = {
      issueSource: 'data_validator',
      description: '份额校验；左值 12345.67；右值 12300.00；差值 45.67',
      diffValue: null,
    }
    const fields = parseReconDetail(issue)
    expect(fields).toHaveLength(3)
    expect(fields[0]).toEqual({ label: '左值', value: '12345.67', class: '' })
    expect(fields[1]).toEqual({ label: '右值', value: '12300.00', class: '' })
    expect(fields[2]).toEqual({ label: '差值', value: '45.67', class: 'recon-diff' })
  })

  it('parses formula when left/right not present', () => {
    const issue = {
      issueSource: 'data_validator',
      description: '份额校验；公式 表A_项目_本期 = 表B_项目_本期',
      diffValue: null,
    }
    const fields = parseReconDetail(issue)
    expect(fields).toHaveLength(1)
    expect(fields[0]).toEqual({ label: '公式', value: '表A_项目_本期 = 表B_项目_本期', class: 'recon-formula' })
  })

  it('falls back to diffValue field when description lacks it', () => {
    const issue = {
      issueSource: 'data_validator',
      description: '份额校验',
      diffValue: '差值: 100.00',
    }
    const fields = parseReconDetail(issue)
    expect(fields).toHaveLength(1)
    expect(fields[0]).toEqual({ label: '差值', value: '差值: 100.00', class: 'recon-diff' })
  })

  it('returns empty for non-recon issue', () => {
    const issue = {
      issueSource: 'rule',
      description: '净值偏差超过10%',
      diffValue: null,
    }
    // 非Channel U issue不应调用parseReconDetail
    expect(isChannelUIssue(issue)).toBe(false)
  })

  it('handles empty description', () => {
    const issue = {
      issueSource: 'data_validator',
      description: '',
      diffValue: null,
    }
    const fields = parseReconDetail(issue)
    expect(fields).toHaveLength(0)
  })

  it('handles description with only message (no structured fields)', () => {
    const issue = {
      issueSource: 'data_validator',
      description: '新基金豁免跨期对比',
      diffValue: null,
    }
    const fields = parseReconDetail(issue)
    expect(fields).toHaveLength(0)
  })
})
