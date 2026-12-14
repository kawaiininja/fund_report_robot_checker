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
  UfaReconciliationLeftItem,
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
  /** Enriched display fields for issue cards (P3). */
  formula?: string
  leftValue?: string | null
  rightValue?: string | null
  diffValue?: string | null
  /** When mirror rules are merged, e.g. ['UFA-708','UFA-712']. */
  clusteredRuleCodes?: string[]
}

export interface ComparisonPanelRow {
  stableKey: string
  ruleCode: string
  field: string
  reportValue: string
  sourceValues: Record<'sec3' | 'bs' | 'eq' | 'port', string>
  matchState: 'match' | 'tolerance' | 'mismatch'
  diffValue?: string | null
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
  diffValue?: string | null
  valueOrigin?: string
  leftItems?: UfaReconciliationLeftItem[]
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
  'fail',
  'invalid',
])

const NON_ACTIONABLE_STATUSES = new Set([
  'pass',
  'passed',
  'skipped',
  'formula_parse_failed', // rule-config block; not an auditor finding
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

/** Channel U 抽取软警告（EXTRACT-001/002），不在当期勾稽列表展示。 */
export function isUfaExtractDiagnostic(ruleCode?: string | null): boolean {
  return Boolean(ruleCode && /^UFA-EXTRACT-\d+/i.test(ruleCode))
}

export function filterUfaReconciliations(
  rows: UfaReconciliationResult[],
  filter: UfaFilter,
): UfaReconciliationResult[] {
  const withoutDiagnostics = rows.filter((row) => !isUfaExtractDiagnostic(row.ruleCode))
  return filter === 'all'
    ? withoutDiagnostics
    : withoutDiagnostics.filter((row) => isActionableStatus(row.status))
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
  // 通道 L 技能发现的是章节文字类合规问题，与 ai_audit 同桶
  if (issue.issueSource === 'channel_l') return 'text'
  // 禁用词 / HuaAnWork 合规 / 错别字同样属于文字类问题
  if (
    issue.issueSource === 'banned_word' ||
    issue.issueSource === 'huaanwork_compliance' ||
    issue.issueSource === 'huaanwork_typo'
  ) return 'text'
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
  const recon = issue.reconDetail || issue.highlightPos?.recon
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
    formula: recon?.formula || undefined,
    leftValue: recon?.leftValue ?? null,
    rightValue: recon?.rightValue ?? null,
    diffValue: issue.diffValue ?? null,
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
  const valueBits = [
    row.leftValue != null && row.leftValue !== '' ? `左值 ${row.leftValue}` : '',
    row.rightValue != null && row.rightValue !== '' ? `右值 ${row.rightValue}` : '',
  ].filter(Boolean)
  const description =
    row.message ||
    (row.formula ? `公式 ${row.formula}` : '') ||
    (valueBits.length ? valueBits.join('，') : '') ||
    '暂无详情'
  return {
    id: row.id || `ufa-${source}-fallback-${fallbackKey}`,
    stableKey: row.id
      ? `ufa-${source}:${row.id}`
      : `ufa-${source}:fallback:${fallbackKey}`,
    issueId: null,
    source: source as PanelTabKey,
    ruleCode: row.ruleCode || 'UNKNOWN',
    title: row.ruleCode
      ? `${row.ruleName || '未命名规则'} · ${row.ruleCode}`
      : row.ruleName || '未命名规则',
    description,
    severity: row.severity === 'danger' ? 'danger' : row.severity === 'info' ? 'info' : 'warning',
    status: row.status || 'invalid',
    dataQuality:
      row.id && row.ruleCode && row.status && KNOWN_STATUSES.has(row.status)
        ? 'valid'
        : 'invalid',
    original: row,
    formula: row.formula || undefined,
    leftValue: row.leftValue ?? null,
    rightValue: row.rightValue ?? null,
    diffValue: row.diffValue ?? null,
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
    diffValue: row.diffValue ?? null,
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
    title: row.ruleCode
      ? `${row.field || '跨期勾稽'} · ${row.ruleCode}`
      : row.field || '未命名跨期规则',
    description: row.formula
      ? `公式 ${row.formula}`
      : `${row.currentValue || '—'} / ${row.previousValue || '—'}`,
    severity: row.severity,
    status: row.status || 'invalid',
    dataQuality:
      row.stableKey && row.ruleCode && row.status && KNOWN_STATUSES.has(row.status)
        ? 'valid'
        : 'invalid',
    original: row,
    formula: row.formula || undefined,
    leftValue: row.currentValue ?? null,
    rightValue: row.previousValue ?? null,
    diffValue: row.diffValue ?? null,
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

/** Normalize numeric recon values so 1071.000000 matches 1071. */
function normalizeReconValue(value: unknown): string {
  if (value == null) return ''
  const text = String(value).trim()
  if (!text || text === '—' || text === '-') return ''
  if (/^-?\d+(\.\d+)?$/.test(text)) {
    const num = Number(text)
    if (Number.isFinite(num)) return String(num)
  }
  return text
}

/** Compute numeric diff (current − previous) when both values are parseable numbers. */
function computeNumericDiff(current: unknown, previous: unknown): string | null {
  const curr = normalizeReconValue(current)
  const prev = normalizeReconValue(previous)
  if (!curr || !prev) return null
  const cn = Number(curr)
  const pn = Number(prev)
  if (!Number.isFinite(cn) || !Number.isFinite(pn)) return null
  return String(cn - pn)
}

function inferIssueScopeFromText(issue: Issue): 'current' | 'cross' | null {
  const blob = `${issue.title || ''} ${issue.description || ''}`
  if (blob.includes('跨期')) return 'cross'
  if (blob.includes('当期')) return 'current'
  if (
    blob.includes('UFA') ||
    blob.includes('提取') ||
    /duplicate ufa values ignored/i.test(blob)
  ) {
    return 'current'
  }
  return null
}

function parseIssueValuePair(issue: Issue): { left: string; right: string } | null {
  const desc = issue.description || ''
  const match = desc.match(/左值\s*([^，,；;]+)[，,]\s*右值\s*([^；;]+)/)
  if (!match) return null
  return {
    left: normalizeReconValue(match[1]),
    right: normalizeReconValue(match[2]),
  }
}

function legacyMessageKey(text: string): string | null {
  const normalized = text.toLowerCase()
  const duplicate = normalized.match(/duplicate ufa values ignored:\s*\d+/)
  if (duplicate) return `msg:${duplicate[0]}`
  return null
}

/**
 * Fallback identity for legacy AuditIssue rows that lost highlight_pos.recon.
 * Matches UFA synthetics by scope + left/right values or shared warning message.
 */
function legacyUfaIdentity(issue: Issue): string | null {
  if (realUfaIdentity(issue)) return null
  const scope = inferIssueScopeFromText(issue)
  if (!scope) return null

  const pair = parseIssueValuePair(issue)
  if (pair && (pair.left !== '' || pair.right !== '')) {
    return `legacy:${scope}:${pair.left}:${pair.right}`
  }

  const messageKey = legacyMessageKey(`${issue.title || ''} ${issue.description || ''}`)
  if (messageKey) return `legacy:${scope}:${messageKey}`
  return null
}

function syntheticLegacyIdentity(finding: PanelFinding): string | null {
  if (finding.source === 'current') {
    const row = finding.original as UfaReconciliationResult
    const left = normalizeReconValue(row.leftValue)
    const right = normalizeReconValue(row.rightValue)
    if (left !== '' || right !== '') {
      return `legacy:current:${left}:${right}`
    }
    const messageKey = legacyMessageKey(row.message || '')
    if (messageKey) return `legacy:current:${messageKey}`
    return null
  }

  if (
    finding.source === 'cross' &&
    (finding.original as CrossPanelRow).source === 'ufa-cross'
  ) {
    const row = finding.original as CrossPanelRow
    const left = normalizeReconValue(row.currentValue)
    const right = normalizeReconValue(row.previousValue)
    if (left !== '' || right !== '') {
      return `legacy:cross:${left}:${right}`
    }
  }
  return null
}

function identitiesForIssue(issue: Issue): string[] {
  const identities: string[] = []
  const real = realUfaIdentity(issue)
  if (real) identities.push(real)
  const legacy = legacyUfaIdentity(issue)
  if (legacy) identities.push(legacy)
  return identities
}

function identitiesForFinding(finding: PanelFinding): string[] {
  const identities: string[] = []
  const synthetic = syntheticUfaIdentity(finding)
  if (synthetic) identities.push(synthetic)
  const legacy = syntheticLegacyIdentity(finding)
  if (legacy) identities.push(legacy)
  return identities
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

function normalizePairValue(value: unknown): string {
  if (value == null) return ''
  const text = String(value).trim()
  if (!text || text === '—' || text === '-') return ''
  if (/^-?\d+(\.\d+)?$/.test(text)) {
    const num = Number(text)
    if (Number.isFinite(num)) return String(num)
  }
  return text
}

function normalizeFormulaSide(side: string): string {
  return side.replace(/\s+/g, ' ').trim()
}

/** Single contiguous edit that turns `a` into `b` (common prefix/suffix stripped). */
function singleTokenSwap(a: string, b: string): { from: string; to: string } | null {
  if (a === b) return null
  let start = 0
  while (start < a.length && start < b.length && a[start] === b[start]) start++
  let endA = a.length - 1
  let endB = b.length - 1
  while (endA >= start && endB >= start && a[endA] === b[endB]) {
    endA--
    endB--
  }
  const from = a.slice(start, endA + 1)
  const to = b.slice(start, endB + 1)
  if (!from || !to || from === to) return null
  return { from, to }
}

/**
 * True for reciprocal formulas:
 * - classic A=B vs B=A
 * - same-period field mirrors (708↔712): left/right keep period shells, field tokens swap
 */
export function areReciprocalFormulas(a?: string, b?: string): boolean {
  if (!a || !b || !a.includes('=') || !b.includes('=')) return false
  const [al, ar] = a.split('=').map(normalizeFormulaSide)
  const [bl, br] = b.split('=').map(normalizeFormulaSide)
  if (!al || !ar || !bl || !br) return false
  if (al === br && ar === bl) return true

  const leftSwap = singleTokenSwap(al, bl)
  const rightSwap = singleTokenSwap(ar, br)
  if (!leftSwap || !rightSwap) return false
  return leftSwap.from === rightSwap.to && leftSwap.to === rightSwap.from
}

function findingScopeKey(finding: PanelFinding): string {
  if (finding.source === 'current' || finding.source === 'cross') return finding.source
  const original = finding.original
  if (original && typeof original === 'object' && 'reportId' in original) {
    return issueScope(original as Issue) || 'issues'
  }
  return finding.source
}

export function areMirrorPairFindings(a: PanelFinding, b: PanelFinding): boolean {
  if (a.clusteredRuleCodes || b.clusteredRuleCodes) return false
  if (findingScopeKey(a) !== findingScopeKey(b)) return false
  if (a.ruleCode === b.ruleCode) return false

  if (areReciprocalFormulas(a.formula, b.formula)) return true

  const aL = normalizePairValue(a.leftValue)
  const aR = normalizePairValue(a.rightValue)
  const bL = normalizePairValue(b.leftValue)
  const bR = normalizePairValue(b.rightValue)
  if (!aL || !aR || !bL || !bR) return false
  if (aL === aR) return false
  return aL === bR && aR === bL
}

function stripTitleDecorators(title: string): string {
  return title
    .replace(/^\[规则簇\]\s*/, '')
    .replace(/^\[规则配置错误\]\s*/, '')
    .replace(/^\[提取缺失\]\s*/, '')
    .replace(/^\[系统警示\]\s*/, '')
    .replace(/\s*·\s*UFA-[\w+-]+/g, '')
    .trim()
}

export function mergeMirrorCluster(a: PanelFinding, b: PanelFinding): PanelFinding {
  const primary = a.issueId ? a : b.issueId ? b : a
  const secondary = primary === a ? b : a
  const codes = [a.ruleCode, b.ruleCode]
    .filter((code) => code && code !== 'UNKNOWN')
    .sort()
  const baseTitle = stripTitleDecorators(primary.title) || '跨期勾稽'
  const formulas = [a.formula, b.formula].filter(Boolean) as string[]
  const formula =
    formulas.length === 2 && formulas[0] !== formulas[1]
      ? `${formulas[0]}\n↔\n${formulas[1]}`
      : formulas[0] || primary.formula

  return {
    ...primary,
    id: `cluster-${codes.join('-')}`,
    stableKey: `cluster:${findingScopeKey(primary)}:${codes.join('+')}`,
    ruleCode: codes.join('+'),
    clusteredRuleCodes: codes,
    title: `[规则簇] ${baseTitle}（${codes.join(' ↔ ')}）`,
    description: [
      `成对规则 ${codes.join(' ↔ ')} 互为镜像，已合并展示`,
      secondary.description && secondary.description !== primary.description
        ? secondary.description
        : '',
      primary.description,
    ]
      .filter(Boolean)
      .join('；'),
    formula,
    leftValue: primary.leftValue ?? secondary.leftValue ?? null,
    rightValue: primary.rightValue ?? secondary.rightValue ?? null,
    diffValue: primary.diffValue ?? secondary.diffValue ?? null,
    // Prefer real issue id when present so actions still work.
    issueId: primary.issueId || secondary.issueId,
    original: primary.original,
  }
}

/** Merge reciprocal / value-swapped recon findings into rule clusters. */
export function clusterMirrorFindings(findings: PanelFinding[]): PanelFinding[] {
  const result: PanelFinding[] = []
  const used = new Set<number>()

  for (let i = 0; i < findings.length; i++) {
    if (used.has(i)) continue
    let partner = -1
    for (let j = i + 1; j < findings.length; j++) {
      if (used.has(j)) continue
      if (areMirrorPairFindings(findings[i], findings[j])) {
        partner = j
        break
      }
    }
    if (partner < 0) {
      result.push(findings[i])
      continue
    }
    used.add(partner)
    result.push(mergeMirrorCluster(findings[i], findings[partner]))
  }
  return result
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
    diffValue: row.delta != null ? String(row.delta) : null,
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
    diffValue: computeNumericDiff(row.currentValue, row.previousValue),
    valueOrigin: 'unknown',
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
    diffValue: row.diffValue ?? null,
    valueOrigin: row.valueOrigin ?? 'real',
    leftItems: row.leftItems,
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
      .filter((row) => !isUfaExtractDiagnostic(row.ruleCode) && isActionableStatus(row.status))
      .map((row) => findingFromUfa(row, 'current')),
    ...input.cross
      .filter((row) => isActionableStatus(row.status))
      .map(findingFromCross),
    ...input.comparisons
      .filter((row) => row.matchState === 'mismatch')
      .map(findingFromComparison),
  ]

  const issueIdentities = new Set(
    input.issues.flatMap((issue) => identitiesForIssue(issue)),
  )
  const retainedSpecialized = specialized.filter((finding) => {
    const findingIdentities = identitiesForFinding(finding)
    return !findingIdentities.some((identity) => issueIdentities.has(identity))
  })
  const issues = addOccurrenceSuffixes(
    clusterMirrorFindings([...retainedSpecialized, ...classifiedIssues]),
  )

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
        count: input.current.filter(
          (row) => !isUfaExtractDiagnostic(row.ruleCode) && isActionableStatus(row.status),
        ).length,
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
