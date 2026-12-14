import { describe, it, expect } from 'vitest'
import type { Issue, UfaReconciliationResult, ReconciliationMatrixRow, CrossPeriodRow } from '@/api/report'
import {
  classifyIssue,
  isActionableStatus,
  filterUfaReconciliations,
  resolvePanelResourceStatus,
  buildAuditPanelModel,
  mapMatrixRowToComparisonPanelRow,
  mapLegacyCrossRowToCrossPanelRow,
  mapUfaCrossResultToCrossPanelRow,
  areReciprocalFormulas,
  type ComparisonPanelRow,
  type CrossPanelRow,
} from '../auditPanelClassification'

// ---- test helpers ----

const issue = (overrides: Partial<Issue> = {}): Issue => ({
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

const ufa = (overrides: Partial<UfaReconciliationResult> = {}): UfaReconciliationResult => ({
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
  missingFields: [],
  placeholderFields: [],
  valueOrigin: 'real',
  leftItems: [],
  ...overrides,
})

const comparison = (overrides: Partial<ComparisonPanelRow> = {}): ComparisonPanelRow => ({
  stableKey: 'comparison-default',
  ruleCode: 'MATRIX-DEFAULT',
  field: '默认字段',
  reportValue: '1',
  sourceValues: { sec3: '2', bs: '—', eq: '—', port: '—' },
  matchState: 'match',
  ...overrides,
})

const crossRow = (overrides: Partial<CrossPanelRow> = {}): CrossPanelRow => ({
  stableKey: 'cross-default',
  source: 'legacy-cross',
  ruleCode: 'CY-001',
  field: '跨期字段',
  currentValue: '100',
  previousValue: '200',
  status: 'fail',
  severity: 'warning',
  ...overrides,
})

// ---- classifyIssue ----

describe('classifyIssue', () => {
  it('elementType=text classifies as text regardless of severity', () => {
    expect(classifyIssue(issue({ elementType: 'text', severity: 'danger' }))).toBe('text')
    expect(classifyIssue(issue({ elementType: 'text', severity: 'info' }))).toBe('text')
  })

  it('elementType=data classifies as data regardless of severity', () => {
    expect(classifyIssue(issue({ elementType: 'data', severity: 'info' }))).toBe('data')
    expect(classifyIssue(issue({ elementType: 'data', severity: 'danger' }))).toBe('data')
  })

  it('issueSource=ai_audit classifies as text', () => {
    expect(classifyIssue(issue({ issueSource: 'ai_audit' }))).toBe('text')
  })

  it('issueSource=channel_l classifies as text (mirrors ai_audit bucket)', () => {
    expect(classifyIssue(issue({ issueSource: 'channel_l' }))).toBe('text')
  })

  it('issueSource=data_validator classifies as data', () => {
    expect(classifyIssue(issue({ issueSource: 'data_validator' }))).toBe('data')
  })

  it('elementType takes priority over conflicting issueSource', () => {
    expect(
      classifyIssue(issue({ elementType: 'data', issueSource: 'ai_audit' })),
    ).toBe('data')
    expect(
      classifyIssue(issue({ elementType: 'text', issueSource: 'data_validator' })),
    ).toBe('text')
  })

  it('structured fields take priority over ruleCode prefix', () => {
    // elementType wins over ruleCode prefix
    expect(
      classifyIssue(issue({ elementType: 'text', reconDetail: { ruleCode: 'UFA-001' } })),
    ).toBe('text')
    expect(
      classifyIssue(issue({ elementType: 'data', reconDetail: { ruleCode: 'TEXT-001' } })),
    ).toBe('data')
  })

  it('severity=info alone does NOT classify as text', () => {
    expect(classifyIssue(issue({ severity: 'info' }))).not.toBe('text')
    expect(classifyIssue(issue({ severity: 'info' }))).toBe('general')
  })

  it('severity=danger alone does NOT classify as data', () => {
    expect(classifyIssue(issue({ severity: 'danger' }))).not.toBe('data')
    expect(classifyIssue(issue({ severity: 'danger' }))).toBe('general')
  })

  it('never uses the database ruleId UUID as a business rule code or classification hint', () => {
    expect(classifyIssue(issue({ ruleId: 'TEXT-001' }))).toBe('general')
    expect(classifyIssue(issue({ ruleId: 'UFA-001' }))).toBe('general')
  })

  it('uses reconDetail.ruleCode prefix as fallback', () => {
    expect(classifyIssue(issue({ reconDetail: { ruleCode: 'UFA-G001' } }))).toBe('data')
    expect(classifyIssue(issue({ reconDetail: { ruleCode: 'TEXT-W001' } }))).toBe('text')
  })

  it('uses title keywords as final fallback', () => {
    expect(classifyIssue(issue({ title: '本节文字表达有误' }))).toBe('text')
    expect(classifyIssue(issue({ title: '披露不完整' }))).toBe('text')
    expect(classifyIssue(issue({ title: '模板不符合规范' }))).toBe('text')
    expect(classifyIssue(issue({ title: '用词不当' }))).toBe('text')
  })

  it('returns general for issues with no metadata (historical compat)', () => {
    expect(classifyIssue(issue())).toBe('general')
  })

  it('returns unknown for issues with unrecognized source or elementType', () => {
    expect(classifyIssue(issue({ issueSource: 'new_unknown_source' }))).toBe('unknown')
    expect(classifyIssue(issue({ elementType: 'image' }))).toBe('unknown')
  })
})

// ---- isActionableStatus ----

describe('isActionableStatus', () => {
  it('null / undefined / empty string are actionable exceptions', () => {
    expect(isActionableStatus(null)).toBe(true)
    expect(isActionableStatus(undefined)).toBe(true)
    expect(isActionableStatus('')).toBe(true)
  })

  it('known failure statuses are actionable', () => {
    for (const s of [
      'failed',
      'evaluation_failed',
      'field_missing',
      'fail',
      'invalid',
    ]) {
      expect(isActionableStatus(s), s).toBe(true)
    }
  })

  it('known passing / rule-config statuses are not actionable', () => {
    for (const s of ['pass', 'passed', 'skipped', 'formula_parse_failed', 'match', 'tolerance', 'success']) {
      expect(isActionableStatus(s), s).toBe(false)
    }
  })

  it('unknown / unrecognized statuses are treated as actionable', () => {
    expect(isActionableStatus('some_new_status')).toBe(true)
    expect(isActionableStatus('weird_value')).toBe(true)
  })
})

// ---- filterUfaReconciliations ----

describe('filterUfaReconciliations', () => {
  const rows = [
    ufa({ id: 'r1', ruleCode: 'R-1', status: 'pass' }),
    ufa({ id: 'r2', ruleCode: 'R-2', status: 'failed' }),
    ufa({ id: 'r3', ruleCode: 'R-3', status: 'evaluation_failed' }),
    ufa({ id: 'r4', ruleCode: 'R-4', status: 'skipped' }),
    ufa({ id: 'r5', ruleCode: 'R-5', status: 'match' }),
    ufa({ id: 'r6', ruleCode: 'R-6', status: '' }),
  ]

  it('returns all rows for filter="all"', () => {
    expect(filterUfaReconciliations(rows, 'all')).toHaveLength(6)
  })

  it('hides UFA-EXTRACT soft diagnostics for filter="all"', () => {
    const withExtract = [
      ...rows,
      ufa({ id: 'ex1', ruleCode: 'UFA-EXTRACT-001', status: 'skipped', ruleName: 'UFA 提取过程异常' }),
      ufa({ id: 'ex2', ruleCode: 'UFA-EXTRACT-002', status: 'evaluation_failed', ruleName: 'UFA 未提取到有效底稿数据' }),
    ]
    const result = filterUfaReconciliations(withExtract, 'all')
    expect(result).toHaveLength(6)
    expect(result.map((r) => r.ruleCode)).not.toEqual(
      expect.arrayContaining(['UFA-EXTRACT-001', 'UFA-EXTRACT-002']),
    )
  })

  it('filter="mismatch" includes failed and evaluation_failed', () => {
    const result = filterUfaReconciliations(rows, 'mismatch')
    expect(result.map((r) => r.ruleCode)).toEqual(
      expect.arrayContaining(['R-2', 'R-3']),
    )
  })

  it('filter="mismatch" excludes pass, skipped, match', () => {
    const result = filterUfaReconciliations(rows, 'mismatch')
    const codes = result.map((r) => r.ruleCode)
    expect(codes).not.toContain('R-1')
    expect(codes).not.toContain('R-4')
    expect(codes).not.toContain('R-5')
  })

  it('filter="mismatch" includes rows with unknown/empty status as actionable', () => {
    const result = filterUfaReconciliations(rows, 'mismatch')
    expect(result.map((r) => r.ruleCode)).toContain('R-6')
  })
})

// ---- resolvePanelResourceStatus ----

describe('resolvePanelResourceStatus', () => {
  it('loading=true returns "loading"', () => {
    expect(
      resolvePanelResourceStatus({ loading: true, error: null, total: 0, visible: 0 }),
    ).toBe('loading')
  })

  it('error present returns "error" (even if data exists)', () => {
    expect(
      resolvePanelResourceStatus({ loading: false, error: '请求失败', total: 2, visible: 2 }),
    ).toBe('error')
  })

  it('total=0 returns "empty"', () => {
    expect(
      resolvePanelResourceStatus({ loading: false, error: null, total: 0, visible: 0 }),
    ).toBe('empty')
  })

  it('total>0 but visible=0 returns "filtered-empty"', () => {
    expect(
      resolvePanelResourceStatus({ loading: false, error: null, total: 2, visible: 0 }),
    ).toBe('filtered-empty')
  })

  it('total>0 and visible>0 returns "ready"', () => {
    expect(
      resolvePanelResourceStatus({ loading: false, error: null, total: 2, visible: 2 }),
    ).toBe('ready')
  })
})

// ---- buildAuditPanelModel ----

describe('buildAuditPanelModel', () => {
  it('data issues (info severity) go to issues, NOT to text', () => {
    const dataInfoIssue = issue({ id: 'data-1', severity: 'info', elementType: 'data' })
    const model = buildAuditPanelModel({
      issues: [dataInfoIssue],
      comparisons: [],
      current: [],
      cross: [],
    })
    expect(model.text.some((i) => i.id === 'data-1')).toBe(false)
    expect(model.issues.some((f) => f.id === 'data-1')).toBe(true)
  })

  it('text issues appear in BOTH text and issues lists (dual display)', () => {
    const textIssue = issue({ id: 'text-1', elementType: 'text', severity: 'warning' })
    const model = buildAuditPanelModel({
      issues: [textIssue],
      comparisons: [],
      current: [],
      cross: [],
    })
    expect(model.text.some((i) => i.id === 'text-1')).toBe(true)
    expect(model.issues.some((f) => f.id === 'text-1')).toBe(true)
  })

  it('pass and skipped UFA results are excluded from issues', () => {
    const model = buildAuditPanelModel({
      issues: [],
      comparisons: [],
      current: [
        ufa({ id: 'pass-1', ruleCode: 'UFA-P1', status: 'pass' }),
        ufa({ id: 'skip-1', ruleCode: 'UFA-S1', status: 'skipped' }),
        ufa({ id: 'success-1', ruleCode: 'UFA-OK', status: 'success' }),
      ],
      cross: [],
    })
    expect(model.issues).toHaveLength(0)
    expect(model.tabs.find((t) => t.key === 'current')?.count).toBe(0)
  })

  it('failed UFA result is included in issues and current tab count', () => {
    const model = buildAuditPanelModel({
      issues: [],
      comparisons: [],
      current: [ufa({ id: 'fail-1', ruleCode: 'UFA-F1', status: 'failed' })],
      cross: [],
    })
    expect(model.issues.some((f) => f.stableKey === 'ufa-current:fail-1')).toBe(true)
    expect(model.tabs.find((t) => t.key === 'current')?.count).toBe(1)
  })

  it('mismatch comparison row is included in issues and compare tab count', () => {
    const model = buildAuditPanelModel({
      issues: [],
      comparisons: [
        comparison({ stableKey: 'match-1', matchState: 'match' }),
        comparison({ stableKey: 'mis-1', matchState: 'mismatch' }),
      ],
      current: [],
      cross: [],
    })
    expect(model.issues.some((f) => f.stableKey === 'comparison:mis-1')).toBe(true)
    expect(model.issues.some((f) => f.stableKey === 'comparison:match-1')).toBe(false)
    expect(model.tabs.find((t) => t.key === 'compare')?.count).toBe(1)
  })

  it('malformed and unknown records are kept visible with non-valid dataQuality', () => {
    const model = buildAuditPanelModel({
      issues: [issue({ id: 'unknown-src', issueSource: 'new_source', title: '' })],
      comparisons: [],
      current: [ufa({ id: '', ruleCode: '', status: '' })],
      cross: [],
    })
    expect(model.issues.some((item) => item.dataQuality !== 'valid')).toBe(true)
    expect(model.invalidCount).toBeGreaterThan(0)
  })

  it('unknown source issue has dataQuality=unclassified', () => {
    const model = buildAuditPanelModel({
      issues: [issue({ id: 'u1', issueSource: 'mystery_source' })],
      comparisons: [],
      current: [],
      cross: [],
    })
    const finding = model.issues.find((f) => f.id === 'u1')
    expect(finding?.dataQuality).toBe('unclassified')
  })

  it('keeps current and cross UFA failures with the same rule code separate', () => {
    const model = buildAuditPanelModel({
      issues: [],
      comparisons: [],
      current: [ufa({ id: 'current-g1', ruleCode: 'G-001', status: 'failed' })],
      cross: [
        crossRow({
          stableKey: 'cross-g1',
          source: 'ufa-cross',
          ruleCode: 'G-001',
          status: 'failed',
        }),
      ],
    })

    expect(model.issues.filter((finding) => finding.ruleCode === 'G-001')).toHaveLength(2)
  })

  it('real AuditIssue wins over same-scope G-001 UFA synthetic', () => {
    const realIssue = issue({
      id: 'real-issue-1',
      issueSource: 'data_validator',
      reconDetail: { ruleCode: 'G-001', status: 'failed', scope: 'current' },
    })
    const model = buildAuditPanelModel({
      issues: [realIssue],
      comparisons: [],
      current: [ufa({ id: 'syn-1', ruleCode: 'G-001', status: 'failed' })],
      cross: [],
    })
    const ufaFindings = model.issues.filter((f) => f.ruleCode === 'G-001')
    expect(ufaFindings).toHaveLength(1)
    expect(ufaFindings[0].issueId).toBe('real-issue-1')
  })

  it('detects reciprocal A=B / B=A formulas', () => {
    expect(
      areReciprocalFormulas(
        '中报_基金主代码_（份额二） = 四季报_交易代码_（份额二）',
        '中报_交易代码_（份额二） = 四季报_基金主代码_（份额二）',
      ),
    ).toBe(true)
    expect(areReciprocalFormulas('A = B', 'A = B')).toBe(false)
    expect(areReciprocalFormulas('A = B', 'C = D')).toBe(false)
  })

  it('clusters reciprocal formula findings into one rule-cluster card', () => {
    const model = buildAuditPanelModel({
      issues: [
        issue({
          id: 'iss-708',
          issueSource: 'data_validator',
          elementType: 'data',
          title: '[规则配置错误] 数据稽核：跨期勾稽',
          description: '配置错误',
          reconDetail: {
            ruleCode: 'UFA-708',
            scope: 'cross',
            status: 'formula_parse_failed',
            formula:
              '中报_2.1 基金基本情况_基金主代码_（份额二） = 四季报_2 基金产品概况_下属分级基金的交易代码_（份额二）',
          },
        }),
        issue({
          id: 'iss-712',
          issueSource: 'data_validator',
          elementType: 'data',
          title: '[规则配置错误] 数据稽核：跨期勾稽',
          description: '配置错误',
          reconDetail: {
            ruleCode: 'UFA-712',
            scope: 'cross',
            status: 'formula_parse_failed',
            formula:
              '中报_2.1 基金基本情况_下属分级基金的交易代码_（份额二） = 四季报_2 基金产品概况_基金主代码_（份额二）',
          },
        }),
      ],
      comparisons: [],
      current: [],
      cross: [],
    })

    expect(model.tabs.find((t) => t.key === 'issues')?.count).toBe(1)
    const cluster = model.issues[0]
    expect(cluster.title).toContain('规则簇')
    expect(cluster.clusteredRuleCodes).toEqual(['UFA-708', 'UFA-712'])
    expect(cluster.ruleCode).toBe('UFA-708+UFA-712')
    expect(cluster.issueId).toBeTruthy()
  })

  it('legacy issues without reconDetail still dedupe UFA synthetics by values/message', () => {
    const model = buildAuditPanelModel({
      issues: [
        issue({
          id: 'legacy-extract',
          issueSource: 'data_validator',
          elementType: 'data',
          title: '[系统警示] 数据稽核：UFA 提取过程异常',
          description: 'UFA 提取过程异常；duplicate UFA values ignored: 241',
          reconDetail: null,
          highlightPos: null,
        }),
        issue({
          id: 'legacy-cross',
          issueSource: 'data_validator',
          elementType: 'data',
          title: '数据稽核：跨期勾稽',
          description: '跨期勾稽；左值 1071.000000，右值 13620.000000；差值 -12549.000000',
          reconDetail: null,
          highlightPos: null,
        }),
      ],
      comparisons: [],
      current: [
        ufa({
          id: 'ufa-extract',
          ruleCode: 'UFA-EXTRACT-001',
          ruleName: 'UFA 提取过程异常',
          status: 'evaluation_failed',
          message: 'duplicate UFA values ignored: 241',
        }),
      ],
      cross: [
        crossRow({
          stableKey: 'ufa-cross:708',
          source: 'ufa-cross',
          ruleCode: 'UFA-708',
          field: '跨期勾稽',
          currentValue: '1071.000000',
          previousValue: '13620.000000',
          status: 'failed',
          severity: 'danger',
        }),
        crossRow({
          stableKey: 'ufa-cross:other',
          source: 'ufa-cross',
          ruleCode: 'UFA-999',
          field: '跨期勾稽',
          currentValue: '1',
          previousValue: '2',
          status: 'failed',
          severity: 'danger',
        }),
      ],
    })

    expect(model.tabs.find((t) => t.key === 'issues')?.count).toBe(3)
    expect(model.issues.map((f) => f.issueId).filter(Boolean).sort()).toEqual([
      'legacy-cross',
      'legacy-extract',
    ])
    expect(model.issues.some((f) => f.stableKey === 'ufa-current:ufa-extract')).toBe(false)
    expect(model.issues.some((f) => f.stableKey === 'cross:ufa-cross:708')).toBe(false)
    expect(model.issues.some((f) => f.stableKey === 'cross:ufa-cross:other')).toBe(true)
  })

  it('keeps two real issues with the same scope and rule while removing their synthetic', () => {
    const model = buildAuditPanelModel({
      issues: [
        issue({
          id: 'real-a',
          issueSource: 'data_validator',
          reconDetail: { ruleCode: 'G-001', scope: 'current' },
        }),
        issue({
          id: 'real-b',
          issueSource: 'data_validator',
          reconDetail: { ruleCode: 'G-001', scope: 'current' },
        }),
      ],
      comparisons: [],
      current: [ufa({ id: 'synthetic', ruleCode: 'G-001', status: 'failed' })],
      cross: [],
    })

    const findings = model.issues.filter((finding) => finding.ruleCode === 'G-001')
    expect(findings.map((finding) => finding.issueId)).toEqual(['real-a', 'real-b'])
  })

  it('keeps ordinary issues with the same database rule UUID and exposes UNKNOWN ruleCode', () => {
    const model = buildAuditPanelModel({
      issues: [
        issue({ id: 'issue-a', ruleId: 'same-db-uuid', title: '问题A', section: 'sec1' }),
        issue({ id: 'issue-b', ruleId: 'same-db-uuid', title: '问题B', section: 'sec2' }),
      ],
      comparisons: [],
      current: [],
      cross: [],
    })

    expect(model.issues).toHaveLength(2)
    expect(model.issues.map((finding) => finding.ruleCode)).toEqual(['UNKNOWN', 'UNKNOWN'])
  })

  it('keeps identical malformed rows with deterministic unique occurrence keys', () => {
    const malformed = ufa({
      id: '',
      ruleCode: '',
      ruleName: '',
      formula: '',
      status: '',
      message: null,
    })
    const first = buildAuditPanelModel({
      issues: [],
      comparisons: [],
      current: [malformed, { ...malformed }],
      cross: [],
    })
    const second = buildAuditPanelModel({
      issues: [],
      comparisons: [],
      current: [malformed, { ...malformed }],
      cross: [],
    })

    expect(first.issues).toHaveLength(2)
    expect(new Set(first.issues.map((finding) => finding.stableKey)).size).toBe(2)
    expect(first.issues.map((finding) => finding.stableKey)).toEqual(
      second.issues.map((finding) => finding.stableKey),
    )
  })

  it('creates deterministic content fallback keys for malformed compare and cross rows', () => {
    const build = () =>
      buildAuditPanelModel({
        issues: [],
        comparisons: [
          comparison({
            stableKey: '',
            ruleCode: '',
            field: '',
            reportValue: '',
            sourceValues: { sec3: '', bs: '', eq: '', port: '' },
            matchState: 'mismatch',
          }),
        ],
        current: [],
        cross: [
          crossRow({
            stableKey: '',
            source: 'legacy-cross',
            ruleCode: '',
            field: '',
            currentValue: '',
            previousValue: '',
            status: '',
          }),
        ],
      }).issues.map((finding) => finding.stableKey)

    expect(build()).toEqual(build())
    expect(build().every((key) => key.length > 0)).toBe(true)
  })

  it('marks unknown non-empty UFA status invalid while keeping it actionable and counted', () => {
    const model = buildAuditPanelModel({
      issues: [],
      comparisons: [],
      current: [ufa({ id: 'future-1', ruleCode: 'G-NEW', status: 'future_status' })],
      cross: [],
    })

    expect(model.issues).toHaveLength(1)
    expect(model.issues[0].dataQuality).toBe('invalid')
    expect(model.invalidCount).toBe(1)
    expect(model.tabs.find((tab) => tab.key === 'current')?.count).toBe(1)
  })

  it('marks conflicting elementType and issueSource invalid without changing classification', () => {
    const model = buildAuditPanelModel({
      issues: [
        issue({ id: 'data-conflict', elementType: 'data', issueSource: 'ai_audit' }),
        issue({ id: 'text-conflict', elementType: 'text', issueSource: 'data_validator' }),
      ],
      comparisons: [],
      current: [],
      cross: [],
    })

    expect(model.text.map((item) => item.id)).toEqual(['text-conflict'])
    expect(model.issues.find((item) => item.id === 'data-conflict')?.dataQuality).toBe('invalid')
    expect(model.issues.find((item) => item.id === 'text-conflict')?.dataQuality).toBe('invalid')
    expect(model.invalidCount).toBe(2)
  })

  it('issues tab count equals issues list length (count consistency)', () => {
    const model = buildAuditPanelModel({
      issues: [
        issue({ id: 'data-1', elementType: 'data' }),
        issue({ id: 'text-1', elementType: 'text' }),
      ],
      comparisons: [comparison({ stableKey: 'cmp-1', matchState: 'mismatch' })],
      current: [ufa({ id: 'cur-fail', ruleCode: 'UFA-C1', status: 'failed' })],
      cross: [],
    })
    const issuesTab = model.tabs.find((t) => t.key === 'issues')!
    const textTab = model.tabs.find((t) => t.key === 'text')!
    expect(issuesTab.count).toBe(model.issues.length)
    expect(textTab.count).toBe(model.text.length)
  })

  it('all five tab keys are present in tabs', () => {
    const model = buildAuditPanelModel({
      issues: [],
      comparisons: [],
      current: [],
      cross: [],
    })
    const keys = model.tabs.map((t) => t.key)
    expect(keys).toContain('issues')
    expect(keys).toContain('compare')
    expect(keys).toContain('current')
    expect(keys).toContain('cross')
    expect(keys).toContain('text')
  })

  it('cross actionable results are in issues and cross tab count', () => {
    const model = buildAuditPanelModel({
      issues: [],
      comparisons: [],
      current: [],
      cross: [
        crossRow({ stableKey: 'cx-1', ruleCode: 'CY-F1', status: 'fail' }),
        crossRow({ stableKey: 'cx-2', ruleCode: 'CY-P1', status: 'pass' }),
      ],
    })
    expect(model.issues.some((f) => f.stableKey === 'cross:cx-1')).toBe(true)
    expect(model.issues.some((f) => f.stableKey === 'cross:cx-2')).toBe(false)
    expect(model.tabs.find((t) => t.key === 'cross')?.count).toBe(1)
  })

  it('safe defaults: no undefined values in output findings', () => {
    const model = buildAuditPanelModel({
      issues: [issue({ id: 'bare', title: '', description: '', status: '' })],
      comparisons: [],
      current: [],
      cross: [],
    })
    const f = model.issues.find((x) => x.id === 'bare')!
    expect(f.title).not.toBe(undefined)
    expect(f.description).not.toBe(undefined)
    expect(f.status).not.toBe(undefined)
    expect(f.ruleCode).not.toBe(undefined)
  })
})

// ---- helpers for mapping tests ----

const matrixRow = (overrides: Partial<ReconciliationMatrixRow> = {}): ReconciliationMatrixRow => ({
  ruleCode: 'MATRIX-001',
  field: '净资产',
  left: { source: 'report', field: '净资产', value: 1000 },
  right: { source: '§3', field: '净资产', value: 1001 },
  delta: 1,
  status: 'fail',
  ...overrides,
})

const legacyCross = (overrides: Partial<CrossPeriodRow> = {}): CrossPeriodRow => ({
  field: '总资产',
  currentValue: 5000,
  previousValue: 4500,
  ruleCode: 'CY-001',
  status: 'fail',
  level: 'danger',
  ...overrides,
})

const ufaCrossRow = (overrides: Partial<UfaReconciliationResult> = {}): UfaReconciliationResult => ({
  id: 'ufa-cross-1',
  ruleCode: 'UFA-CROSS-001',
  ruleName: '跨期规则',
  formula: '',
  status: 'failed',
  severity: 'warning',
  leftValue: '100',
  rightValue: '200',
  diffValue: '-100',
  message: '差异超阈值',
  missingFields: [],
  placeholderFields: [],
  valueOrigin: 'real',
  leftItems: [],
  ...overrides,
})

// ---- mapMatrixRowToComparisonPanelRow ----

describe('mapMatrixRowToComparisonPanelRow', () => {
  it('maps status=fail to matchState=mismatch', () => {
    const row = mapMatrixRowToComparisonPanelRow(matrixRow({ status: 'fail' }))
    expect(row.matchState).toBe('mismatch')
  })

  it('maps status=pass to matchState=match', () => {
    const row = mapMatrixRowToComparisonPanelRow(matrixRow({ status: 'pass' }))
    expect(row.matchState).toBe('match')
  })

  it('maps status=skip to matchState=tolerance', () => {
    const row = mapMatrixRowToComparisonPanelRow(matrixRow({ status: 'skip' }))
    expect(row.matchState).toBe('tolerance')
  })

  it('uses left.value as reportValue', () => {
    const row = mapMatrixRowToComparisonPanelRow(matrixRow({ left: { source: 'report', field: '净资产', value: 9999 } }))
    expect(row.reportValue).toBe('9999')
  })

  it('left.value=null gives reportValue="—"', () => {
    const row = mapMatrixRowToComparisonPanelRow(matrixRow({ left: { source: 'report', field: '净资产', value: null } }))
    expect(row.reportValue).toBe('—')
  })

  it('maps right.source="§3" to sourceValues.sec3', () => {
    const row = mapMatrixRowToComparisonPanelRow(
      matrixRow({ right: { source: '§3', field: '净资产', value: 1001 } }),
    )
    expect(row.sourceValues.sec3).toBe('1001')
    expect(row.sourceValues.bs).toBe('—')
    expect(row.sourceValues.eq).toBe('—')
    expect(row.sourceValues.port).toBe('—')
  })

  it('maps right.source="balance_sheet" to sourceValues.bs', () => {
    const row = mapMatrixRowToComparisonPanelRow(
      matrixRow({ right: { source: 'balance_sheet', field: '净资产', value: 500 } }),
    )
    expect(row.sourceValues.bs).toBe('500')
    expect(row.sourceValues.sec3).toBe('—')
  })

  it('maps right.source="equity" to sourceValues.eq', () => {
    const row = mapMatrixRowToComparisonPanelRow(
      matrixRow({ right: { source: 'equity', field: '净资产', value: 300 } }),
    )
    expect(row.sourceValues.eq).toBe('300')
  })

  it('maps right.source="portfolio" to sourceValues.port', () => {
    const row = mapMatrixRowToComparisonPanelRow(
      matrixRow({ right: { source: 'portfolio', field: '净资产', value: 200 } }),
    )
    expect(row.sourceValues.port).toBe('200')
  })

  it('unknown right.source leaves all sourceValues as "—"', () => {
    const row = mapMatrixRowToComparisonPanelRow(
      matrixRow({ right: { source: 'unknown_src', field: '净资产', value: 100 } }),
    )
    expect(Object.values(row.sourceValues).every((v) => v === '—')).toBe(true)
  })

  it('produces a non-empty stableKey containing ruleCode', () => {
    const row = mapMatrixRowToComparisonPanelRow(matrixRow({ ruleCode: 'MATRIX-XYZ' }))
    expect(row.stableKey).toContain('MATRIX-XYZ')
  })

  it('preserves ruleCode and field', () => {
    const row = mapMatrixRowToComparisonPanelRow(matrixRow({ ruleCode: 'R-001', field: '总资产' }))
    expect(row.ruleCode).toBe('R-001')
    expect(row.field).toBe('总资产')
  })
})

// ---- mapLegacyCrossRowToCrossPanelRow ----

describe('mapLegacyCrossRowToCrossPanelRow', () => {
  it('source is always "legacy-cross"', () => {
    const row = mapLegacyCrossRowToCrossPanelRow(legacyCross(), 0)
    expect(row.source).toBe('legacy-cross')
  })

  it('converts currentValue/previousValue to strings', () => {
    const row = mapLegacyCrossRowToCrossPanelRow(legacyCross({ currentValue: 5000, previousValue: 4500 }), 0)
    expect(row.currentValue).toBe('5000')
    expect(row.previousValue).toBe('4500')
  })

  it('null values become "—"', () => {
    const row = mapLegacyCrossRowToCrossPanelRow(legacyCross({ currentValue: null, previousValue: null }), 0)
    expect(row.currentValue).toBe('—')
    expect(row.previousValue).toBe('—')
  })

  it('maps level to severity', () => {
    expect(mapLegacyCrossRowToCrossPanelRow(legacyCross({ level: 'danger' }), 0).severity).toBe('danger')
    expect(mapLegacyCrossRowToCrossPanelRow(legacyCross({ level: 'warning' }), 0).severity).toBe('warning')
    expect(mapLegacyCrossRowToCrossPanelRow(legacyCross({ level: 'info' }), 0).severity).toBe('info')
  })

  it('unknown level defaults to "warning"', () => {
    const row = mapLegacyCrossRowToCrossPanelRow(legacyCross({ level: 'unknown_level' }), 0)
    expect(row.severity).toBe('warning')
  })

  it('preserves status, ruleCode, field', () => {
    const row = mapLegacyCrossRowToCrossPanelRow(
      legacyCross({ status: 'fail', ruleCode: 'CY-TEST', field: '测试字段' }),
      2,
    )
    expect(row.status).toBe('fail')
    expect(row.ruleCode).toBe('CY-TEST')
    expect(row.field).toBe('测试字段')
  })

  it('stableKey contains ruleCode and index for uniqueness', () => {
    const row0 = mapLegacyCrossRowToCrossPanelRow(legacyCross({ ruleCode: 'CY-001' }), 0)
    const row1 = mapLegacyCrossRowToCrossPanelRow(legacyCross({ ruleCode: 'CY-001' }), 1)
    expect(row0.stableKey).not.toBe(row1.stableKey)
    expect(row0.stableKey).toContain('legacy-cross')
  })
})

// ---- mapUfaCrossResultToCrossPanelRow ----

describe('mapUfaCrossResultToCrossPanelRow', () => {
  it('source is always "ufa-cross"', () => {
    const row = mapUfaCrossResultToCrossPanelRow(ufaCrossRow())
    expect(row.source).toBe('ufa-cross')
  })

  it('uses leftValue as currentValue', () => {
    const row = mapUfaCrossResultToCrossPanelRow(ufaCrossRow({ leftValue: '123' }))
    expect(row.currentValue).toBe('123')
  })

  it('uses rightValue as previousValue', () => {
    const row = mapUfaCrossResultToCrossPanelRow(ufaCrossRow({ rightValue: '456' }))
    expect(row.previousValue).toBe('456')
  })

  it('null leftValue/rightValue become "—"', () => {
    const row = mapUfaCrossResultToCrossPanelRow(ufaCrossRow({ leftValue: null, rightValue: null }))
    expect(row.currentValue).toBe('—')
    expect(row.previousValue).toBe('—')
  })

  it('maps UFA severity correctly', () => {
    expect(mapUfaCrossResultToCrossPanelRow(ufaCrossRow({ severity: 'danger' })).severity).toBe('danger')
    expect(mapUfaCrossResultToCrossPanelRow(ufaCrossRow({ severity: 'info' })).severity).toBe('info')
    expect(mapUfaCrossResultToCrossPanelRow(ufaCrossRow({ severity: 'warning' })).severity).toBe('warning')
  })

  it('unknown severity defaults to "warning"', () => {
    const row = mapUfaCrossResultToCrossPanelRow(ufaCrossRow({ severity: 'bogus' }))
    expect(row.severity).toBe('warning')
  })

  it('uses ruleName as field', () => {
    const row = mapUfaCrossResultToCrossPanelRow(ufaCrossRow({ ruleName: '跨期净资产规则' }))
    expect(row.field).toBe('跨期净资产规则')
  })

  it('stableKey contains id when present', () => {
    const row = mapUfaCrossResultToCrossPanelRow(ufaCrossRow({ id: 'my-id-123' }))
    expect(row.stableKey).toContain('my-id-123')
  })

  it('stableKey contains ruleCode when id is empty', () => {
    const row = mapUfaCrossResultToCrossPanelRow(ufaCrossRow({ id: '', ruleCode: 'UFA-CROSS-XYZ' }))
    expect(row.stableKey).toContain('UFA-CROSS-XYZ')
  })

  it('preserves ruleCode and status', () => {
    const row = mapUfaCrossResultToCrossPanelRow(ufaCrossRow({ ruleCode: 'UFA-C999', status: 'failed' }))
    expect(row.ruleCode).toBe('UFA-C999')
    expect(row.status).toBe('failed')
  })
})

// ---- classifyIssue: 新增文字来源（禁用词 / HuaAnWork 合规 / 错别字） ----

describe('classifyIssue – 新增文字来源', () => {
  it.each(['banned_word', 'huaanwork_compliance', 'huaanwork_typo'])(
    'issueSource=%s 缺 elementType 时分类为 text',
    (source) => {
      expect(classifyIssue(issue({ issueSource: source }))).toBe('text')
    },
  )

  it.each(['banned_word', 'huaanwork_compliance', 'huaanwork_typo'])(
    'elementType=data 优先于 issueSource=%s',
    (source) => {
      expect(classifyIssue(issue({ elementType: 'data', issueSource: source }))).toBe('data')
    },
  )
})
