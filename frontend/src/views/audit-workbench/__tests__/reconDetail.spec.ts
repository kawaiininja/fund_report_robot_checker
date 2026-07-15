import { describe, expect, it } from 'vitest'

import {
  isChannelUIssue,
  parseDescriptionReconFields,
  parseFindingReconFields,
} from '../issuePresentation'

describe('reconDetail parsing via issuePresentation', () => {
  it('parses full recon detail with left/right/diff', () => {
    const fields = parseDescriptionReconFields(
      '份额校验；左值 12345.67；右值 12300.00；差值 45.67',
    )
    expect(fields).toEqual([
      { label: '左值', value: '12345.67', class: '' },
      { label: '右值', value: '12300.00', class: '' },
      { label: '差值', value: '45.67', class: 'recon-diff' },
    ])
  })

  it('parses formula when left/right not present', () => {
    const fields = parseDescriptionReconFields(
      '份额校验；公式 表A_项目_本期 = 表B_项目_本期',
    )
    expect(fields).toEqual([
      { label: '公式', value: '表A_项目_本期 = 表B_项目_本期', class: 'recon-formula' },
    ])
  })

  it('falls back to diffValue field when description lacks it', () => {
    const fields = parseFindingReconFields({
      description: '份额校验',
      original: {
        reportId: 'r1',
        issueSource: 'data_validator',
        description: '份额校验',
        diffValue: '差值: 100.00',
      },
    })
    expect(fields.find((f) => f.label === '差值')?.value).toBe('差值: 100.00')
  })

  it('returns empty for non-recon issue', () => {
    expect(
      isChannelUIssue({
        issueSource: 'rule',
        description: '净值偏差超过10%',
      }),
    ).toBe(false)
  })

  it('handles empty description', () => {
    expect(parseDescriptionReconFields('')).toHaveLength(0)
  })

  it('handles description with only message (no structured fields)', () => {
    expect(parseDescriptionReconFields('新基金豁免跨期对比')).toHaveLength(0)
  })
})
