/**
 * 审核面板统一分类器
 *
 * 纯函数模块，无副作用，集中完成：
 * - 问题类型识别（结构化字段优先）
 * - 状态规范化与 actionable 判断
 * - 失败项汇总与去重
 * - 稳定键生成
 * - 标签角标统计
 */
import type {
  Issue,
  UfaReconciliationResult,
  ReconciliationMatrixRow,
  CrossPeriodRow,
} from '@/api/report'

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
  formula?: string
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

const KNOWN_STATUSES = new Set([...ACTIONABLE_STATUSES, ...NON_ACTIONABLE_STATUSES])

export function isActionableStatus(status?: string | null): boolean {
  if (!status) return true
  if (ACTIONABLE_STATUSES.has(status)) return true
  return !NON_ACTIONABLE_STATUSES.has(status)
}

export function filterUfaReconciliations(
  rows: UfaReconciliationResult[],
  filter: UfaFilter,
): UfaReconciliationResult[] {
  return filter === 'all' ? rows : rows.filter((row) => isActionableStatus(row.status))
}

/** DB ruleId 是 UUID；业务 ruleCode 只存在于 reconciliation detail。 */
function resolveIssueRuleCode(issue: Issue): string {
  return (
    issue.reconDetail?.ruleCode ||
    (issue.highlightPos?.recon as { ruleCode?: string } | null | undefined)?.ruleCode ||
    ''
  )
}

/**
 * 按结构化字段优先的顺序分类 issue：
 * 1. elementType（优先于冲突的 issueSource）
 * 2. issueSource
 * 3. ruleCode 前缀（TEXT-/UFA-/DB-/CY-）
 * 4. 标题关键词（最后兜底）
 * 5. 无任何元数据 => general（历史兼容）
 * 6. 有未知元数据 => unknown
 *
 * severity 绝不参与分类。
 */
export function classifyIssue(issue: Issue): 'text' | 'data' | 'general' | 'unknown' {
  if (issue.elementType === 'text') return 'text'
  if (issue.elementType === 'data') return 'data'
  if (issue.issueSource === 'ai_audit') return 'text'
  if (issue.issueSource === 'data_validator') return 'data'

  const ruleCode = resolveIssueRuleCode(issue)
  if (ruleCode.startsWith('TEXT-')) return 'text'
  if (/^(UFA-|DB-|CY-)/.test(ruleCode)) return 'data'

  if (/文字|披露|模板|用词/.test(issue.title ?? '')) return 'text'
  if (!issue.issueSource && !issue.elementType) return 'general'
  return 'unknown'
}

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

function normalizeSeverity(s: string | undefined | null): 'danger' | 'warning' | 'info' | 'skip' {
  if (s === 'danger' || s === 'warning' || s === 'info' || s === 'skip') return s
  return 'warning'
}

function hasProvenanceConflict(issue: Issue): boolean {
  return (
    (issue.elementType === 'data' && issue.issueSource === 'ai_audit') ||
    (issue.elementType === 'text' && issue.issueSource === 'data_validator')
  )
}

/** Small deterministic content hash for stable fallback keys (FNV-1a, 32-bit). */
function contentHash(parts: unknown[]): string {
  const value = JSON.stringify(parts)
  let hash = 0x811c9dc5
  for (let index = 0; index < value.length; index += 1) {
    hash ^= value.charCodeAt(index)
    hash = Math.imul(hash, 0x01000193)
  }
  return (hash >>> 0).toString(16).padStart(8, '0')
}

function issueScope(issue: Issue): 'current' | 'cross' | null {
  const scope = issue.reconDetail?.scope || issue.highlightPos?.recon?.scope
  return scope === 'current' || scope === 'cross' ? scope : null
}

function findingFromIssue(issue: Issue): PanelFinding {
  const classification = classifyIssue(issue)
  const ruleCode = resolveIssueRuleCode(issue) || 'UNKNOWN'
  const issueId = issue.id || null
  const fallbackKey = contentHash([
    'issue',
    issue.issueSource || '',
    issue.elementType || '',
    issueScope(issue) || '',
    ruleCode,
    issue.section || '',
    issue.title || '',
    issue.description || '',
    issue.status || '',
  ])
  const invalid =
    hasProvenanceConflict(issue) ||
    !issue.title ||
    !issue.status
  return {
    id: issue.id || `issue-fallback-${fallbackKey}`,
    stableKey: issue.id ? `issue:${issue.id}` : `issue:fallback:${fallbackKey}`,
    issueId,
    source: classification === 'text' ? 'text' : 'issues',
    ruleCode,
    title: issue.title || '未命名问题',
    description: issue.description || '暂无详情',
    severity: normalizeSeverity(issue.severity),
    status: issue.status || 'invalid',
    dataQuality:
      invalid
        ? 'invalid'
        : classification === 'unknown'
        ? 'unclassified'
        : 'valid',
    original: issue,
  }
}

function findingFromUfa(row: UfaReconciliationResult, source: 'current' | 'cross'): PanelFinding {
  const fallbackKey = contentHash([
    'ufa',
    source,
    row.ruleCode || '',
    row.ruleName || '',
    row.formula || '',
    row.status || '',
    row.leftValue,
    row.rightValue,
    row.diffValue,
    row.message,
  ])
  return {
    id: row.id || `ufa-${source}-fallback-${fallbackKey}`,
    stableKey: row.id
      ? `ufa-${source}:${row.id}`
      : `ufa-${source}:fallback:${fallbackKey}`,
    issueId: null,
    source: source as PanelTabKey,
    ruleCode: row.ruleCode || 'UNKNOWN',
    title: row.ruleName || '未命名规则',
    description: row.message || '暂无详情',
    severity: row.severity === 'danger' ? 'danger' : row.severity === 'info' ? 'info' : 'warning',
    status: row.status || 'invalid',
    dataQuality:
      row.id && row.ruleCode && row.status && KNOWN_STATUSES.has(row.status)
        ? 'valid'
        : 'invalid',
    original: row,
  }
}

function findingFromComparison(row: ComparisonPanelRow): PanelFinding {
  const fallbackKey = contentHash([
    'comparison',
    row.ruleCode || '',
    row.field || '',
    row.reportValue || '',
    row.sourceValues?.sec3 || '',
    row.sourceValues?.bs || '',
    row.sourceValues?.eq || '',
    row.sourceValues?.port || '',
    row.matchState || '',
  ])
  return {
    id: row.stableKey || `comparison-fallback-${fallbackKey}`,
    stableKey: row.stableKey
      ? `comparison:${row.stableKey}`
      : `comparison:fallback:${fallbackKey}`,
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
  const fallbackKey = contentHash([
    'cross',
    row.source || '',
    row.ruleCode || '',
    row.field || '',
    row.currentValue || '',
    row.previousValue || '',
    row.status || '',
    row.severity || '',
  ])
  return {
    id: row.stableKey || `cross-fallback-${fallbackKey}`,
    stableKey: row.stableKey
      ? `cross:${row.stableKey}`
      : `cross:fallback:${fallbackKey}`,
    issueId: null,
    source: 'cross',
    ruleCode: row.ruleCode || 'UNKNOWN',
    title: row.field || '未命名跨期规则',
    description: `${row.currentValue || '—'} / ${row.previousValue || '—'}`,
    severity: row.severity,
    status: row.status || 'invalid',
    dataQuality:
      row.stableKey && row.ruleCode && row.status && KNOWN_STATUSES.has(row.status)
        ? 'valid'
        : 'invalid',
    original: row,
  }
}

function syntheticUfaIdentity(finding: PanelFinding): string | null {
  if (!finding.ruleCode || finding.ruleCode === 'UNKNOWN') return null
  if (finding.source === 'current') return `current:${finding.ruleCode}`
  if (
    finding.source === 'cross' &&
    (finding.original as CrossPanelRow).source === 'ufa-cross'
  ) {
    return `cross:${finding.ruleCode}`
  }
  return null
}

function realUfaIdentity(issue: Issue): string | null {
  const scope = issueScope(issue)
  const ruleCode = resolveIssueRuleCode(issue)
  return scope && ruleCode ? `${scope}:${ruleCode}` : null
}

/** Preserve every row while making duplicate keys deterministic and unique. */
function addOccurrenceSuffixes(findings: PanelFinding[]): PanelFinding[] {
  const occurrences = new Map<string, number>()
  return findings.map((finding) => {
    const occurrence = (occurrences.get(finding.stableKey) || 0) + 1
    occurrences.set(finding.stableKey, occurrence)
    if (occurrence === 1) return finding
    return {
      ...finding,
      stableKey: `${finding.stableKey}:duplicate:${occurrence}`,
    }
  })
}

// ---- Pure row mapping functions ----

/**
 * Maps right.source string from backend to ComparisonPanelRow sourceValues key.
 * Backend sources: '§3', 'balance_sheet', 'equity'/'equity_change', 'portfolio'
 */
const SOURCE_KEY_MAP: Record<string, 'sec3' | 'bs' | 'eq' | 'port'> = {
  '§3': 'sec3',
  sec3: 'sec3',
  section3: 'sec3',
  balance_sheet: 'bs',
  bs: 'bs',
  equity: 'eq',
  equity_change: 'eq',
  eq: 'eq',
  portfolio: 'port',
  portfolio_details: 'port',
  port: 'port',
}

/** Maps a ReconciliationMatrixRow from the backend to a ComparisonPanelRow. */
export function mapMatrixRowToComparisonPanelRow(row: ReconciliationMatrixRow): ComparisonPanelRow {
  const sourceValues: Record<'sec3' | 'bs' | 'eq' | 'port', string> = {
    sec3: '—',
    bs: '—',
    eq: '—',
    port: '—',
  }
  const sourceKey = row.right?.source ? SOURCE_KEY_MAP[row.right.source] : undefined
  if (sourceKey) {
    sourceValues[sourceKey] = row.right?.value != null ? String(row.right.value) : '—'
  }
  const matchState: ComparisonPanelRow['matchState'] =
    row.status === 'pass' ? 'match' : row.status === 'fail' ? 'mismatch' : 'tolerance'
  return {
    stableKey: `matrix:${row.ruleCode}:${row.field}`,
    ruleCode: row.ruleCode,
    field: row.field,
    reportValue: row.left?.value != null ? String(row.left.value) : '—',
    sourceValues,
    matchState,
  }
}

/** Maps a legacy CrossPeriodRow to a CrossPanelRow (source='legacy-cross'). */
export function mapLegacyCrossRowToCrossPanelRow(row: CrossPeriodRow, index: number): CrossPanelRow {
  const severityMap: Record<string, CrossPanelRow['severity']> = {
    danger: 'danger',
    warning: 'warning',
    info: 'info',
  }
  return {
    stableKey: `legacy-cross:${row.ruleCode}:${index}`,
    source: 'legacy-cross',
    ruleCode: row.ruleCode,
    field: row.field,
    currentValue: row.currentValue != null ? String(row.currentValue) : '—',
    previousValue: row.previousValue != null ? String(row.previousValue) : '—',
    formula: (row as any).formula,
    status: row.status,
    severity: severityMap[row.level] ?? 'warning',
  }
}

/** Maps a UfaReconciliationResult (cross scope) to a CrossPanelRow (source='ufa-cross'). */
export function mapUfaCrossResultToCrossPanelRow(row: UfaReconciliationResult): CrossPanelRow {
  const severityMap: Record<string, CrossPanelRow['severity']> = {
    danger: 'danger',
    warning: 'warning',
    info: 'info',
  }
  const stableKey = row.id
    ? `ufa-cross:${row.id}`
    : `ufa-cross:${row.ruleCode}`
  return {
    stableKey,
    source: 'ufa-cross',
    ruleCode: row.ruleCode,
    field: row.ruleName,
    currentValue: row.leftValue ?? '—',
    previousValue: row.rightValue ?? '—',
    formula: row.formula,
    status: row.status,
    severity: severityMap[row.severity] ?? 'warning',
  }
}

/**
 * 构建审核面板统一模型。
 *
 * 去重策略：
 * - real issue 的 scope+business ruleCode 只移除对应的 UFA synthetic。
 * - real issue 始终按自身稳定键保留，real-real 永不按 ruleCode 合并。
 * - 文字类 issue 同时出现在 text 专属列表和 issues 汇总（双显）。
 * - pass/skipped UFA 结果不进入 issues。
 */
export function buildAuditPanelModel(input: AuditPanelInput): AuditPanelModel {
  const text = input.issues.filter((issue) => classifyIssue(issue) === 'text')
  const classifiedIssues = input.issues.map(findingFromIssue)

  const specialized: PanelFinding[] = [
    ...input.current
      .filter((row) => isActionableStatus(row.status))
      .map((row) => findingFromUfa(row, 'current')),
    ...input.cross
      .filter((row) => isActionableStatus(row.status))
      .map(findingFromCross),
    ...input.comparisons
      .filter((row) => row.matchState === 'mismatch')
      .map(findingFromComparison),
  ]

  let retainedSpecialized = specialized
  for (const issue of input.issues) {
    const identity = realUfaIdentity(issue)
    if (!identity) continue
    retainedSpecialized = retainedSpecialized.filter(
      (finding) => syntheticUfaIdentity(finding) !== identity,
    )
  }
  const issues = addOccurrenceSuffixes([...retainedSpecialized, ...classifiedIssues])

  return {
    issues,
    text,
    tabs: [
      { key: 'issues', label: '问题清单', count: issues.length },
      {
        key: 'compare',
        label: '多源比对',
        count: input.comparisons.filter((row) => row.matchState === 'mismatch').length,
      },
      {
        key: 'current',
        label: '当期比对',
        count: input.current.filter((row) => isActionableStatus(row.status)).length,
      },
      {
        key: 'cross',
        label: '跨期比对',
        count: input.cross.filter((row) => isActionableStatus(row.status)).length,
      },
      { key: 'text', label: '文字校验', count: text.length },
    ],
    invalidCount: issues.filter((item) => item.dataQuality !== 'valid').length,
  }
}
