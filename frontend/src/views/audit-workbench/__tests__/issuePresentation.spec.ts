import { describe, expect, it } from 'vitest'
import type { Issue } from '@/api/report'
import {
  findingSummaryText,
  getIssueSourceLabel,
  isChannelUIssue,
  isReconFinding,
  parseDescriptionReconFields,
  parseFindingReconFields,
} from '../issuePresentation'
import type { PanelFinding } from '../auditPanelClassification'

const baseFinding = (overrides: Partial<PanelFinding> = {}): PanelFinding => ({
  id: 'f1',
  stableKey: 'f1',
  issueId: null,
  source: 'issues',
  ruleCode: 'UFA-708',
  title: '数据稽核：跨期勾稽',
  description: 'UFA-708；公式 A = B；左值 1，右值 2',
  severity: 'warning',
  status: 'failed',
  dataQuality: 'valid',
  original: null,
  formula: 'A = B',
  leftValue: '1',
  rightValue: '2',
  ...overrides,
})

describe('issuePresentation', () => {
  it('detects Channel U issues from structured provenance', () => {
    expect(isChannelUIssue({ issueSource: 'data_validator' })).toBe(true)
    expect(isChannelUIssue({ elementType: 'data' })).toBe(true)
    expect(isChannelUIssue({ title: '数据稽核：跨期勾稽' })).toBe(true)
    expect(isChannelUIssue({ issueSource: 'ai_audit' })).toBe(false)
  })

  it('maps known source labels', () => {
    expect(getIssueSourceLabel('data_validator')).toContain('Channel U')
    expect(getIssueSourceLabel('rule')).toContain('历史')
    expect(getIssueSourceLabel('ai_audit')).toBe('AI 审核')
    expect(getIssueSourceLabel('channel_l')).toBe('通道 L / 审文SKILLS')
  })
})

describe('parseFindingReconFields', () => {
  it('prefers stamped finding fields', () => {
    const fields = parseFindingReconFields(
      baseFinding({
        clusteredRuleCodes: ['UFA-708', 'UFA-712'],
        diffValue: '差值: 1',
      }),
    )
    const labels = fields.map((f) => f.label)
    expect(labels).toContain('规则')
    expect(labels).toContain('规则簇')
    expect(labels).toContain('左值')
    expect(labels).toContain('右值')
    expect(labels).toContain('公式')
    expect(labels).toContain('差值')
  })

  it('reads reconDetail from AuditIssue original', () => {
    const issue = {
      id: 'i1',
      reportId: 'r1',
      severity: 'danger',
      section: '数据稽核',
      sectionTitle: '数据稽核',
      title: '数据稽核：跨期勾稽',
      description: '旧描述',
      ruleId: null,
      highlightPos: null,
      status: '待处理',
      handler: null,
      handledAt: null,
      createdAt: null,
      issueSource: 'data_validator',
      elementType: 'data',
      reconDetail: {
        ruleCode: 'UFA-875',
        formula: 'L = R',
        leftValue: '10',
        rightValue: '0',
        scope: 'cross',
      },
      diffValue: '差值: 10',
    } as Issue

    const fields = parseFindingReconFields({
      ...baseFinding({ ruleCode: 'UNKNOWN', formula: undefined, leftValue: null, rightValue: null }),
      original: issue,
    })
    expect(fields.find((f) => f.label === '规则')?.value).toBe('UFA-875')
    expect(fields.find((f) => f.label === '公式')?.value).toBe('L = R')
    expect(fields.find((f) => f.label === '左值')?.value).toBe('10')
  })

  it('parses combined left/right description parts', () => {
    const fields = parseDescriptionReconFields('跨期勾稽；左值 1071.000000，右值 13620.000000；差值 -12549')
    expect(fields.find((f) => f.label === '左值')?.value).toBe('1071.000000')
    expect(fields.find((f) => f.label === '右值')?.value).toBe('13620.000000')
  })
})

describe('findingSummaryText', () => {
  it('strips structured recon parts already shown in detail rows', () => {
    const text = findingSummaryText(
      baseFinding({
        description: 'UFA-708；公式 A = B；左值 1，右值 2；规则配置错误（语义校验）: 代码字段不同',
      }),
    )
    expect(text).toContain('规则配置错误')
    expect(text).not.toContain('公式 A = B')
    expect(text).not.toMatch(/^UFA-708/)
  })
})

describe('isReconFinding', () => {
  it('detects recon findings from stamped fields', () => {
    expect(isReconFinding(baseFinding())).toBe(true)
    expect(
      isReconFinding(
        baseFinding({
          formula: undefined,
          leftValue: null,
          rightValue: null,
          original: { reportId: 'r', issueSource: 'ai_audit', title: '文字问题' },
        }),
      ),
    ).toBe(false)
  })

  it('elementType=data is classified as Channel U (data) issue', () => {
    expect(isChannelUIssue({ elementType: 'data' })).toBe(true)
  })

  it('elementType=text is NOT classified as Channel U issue', () => {
    expect(isChannelUIssue({ elementType: 'text' })).toBe(false)
  })

  it('elementType=data takes precedence over issueSource check', () => {
    expect(isChannelUIssue({ elementType: 'data', issueSource: null })).toBe(true)
  })

  it('issueSource=ai_audit with no elementType is not a Channel U issue', () => {
    expect(isChannelUIssue({ issueSource: 'ai_audit' })).toBe(false)
  })
})

it.each([
  ['banned_word', '禁用词扫描'],
  ['huaanwork_compliance', 'HuaAnWork · 文字合规'],
  ['huaanwork_typo', 'HuaAnWork · 错别字'],
])('labels %s', (source, label) => {
  expect(getIssueSourceLabel(source)).toBe(label)
})
