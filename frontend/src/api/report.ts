/**
 * 报告相关接口
 */
import client from './client'

export interface DocNode {
  id: string
  title: string
  level: number
  pageNumber: number
  children: DocNode[]
}

export interface Report {
  id: string
  fund: {
    id: string
    code: string
    name: string
    type: string | null
    manager: string | null
  } | null
  reportType: string
  periodEnd: string
  status: string
  version: string
  fileUrl: string | null
  documentTree: DocNode[]
  issueSummary: {
    danger: number
    warning: number
    info: number
    skip: number
  }
  handler: string | null
  createdAt: string | null
  auditVerdict: string | null
}

export type UfaReconciliationScope = 'current' | 'cross'

/** Shared reconciliation detail, used in Issue.highlightPos.recon and Issue.reconDetail */
export interface ReconciliationDetail {
  formula?: string
  leftValue?: string | null
  rightValue?: string | null
  status?: string
  ruleCode?: string | null
  ruleName?: string | null
  scope?: UfaReconciliationScope
}

export interface IssueHighlightPos {
  type: string
  nodeId: string
  pageNumber?: number
  startOffset?: number
  endOffset?: number
  quote?: string
  externalKey?: string
  recon?: ReconciliationDetail
}

export interface Issue {
  id: string
  reportId: string
  severity: 'danger' | 'warning' | 'info' | 'skip'
  section: string
  sectionTitle: string
  title: string
  description: string
  ruleId: string | null
  highlightPos: IssueHighlightPos | null
  status: string
  handler: string | null
  handledAt: string | null
  createdAt: string | null
  diffValue?: string | null
  aiSuggestion?: string | null
  fundType?: string | null
  issueSource?: string | null
  elementType?: string | null
  reconDetail?: ReconciliationDetail | null
}

export interface IssueListResponse {
  total: number
  page: number
  pageSize: number
  items: Issue[]
}

export interface IssueQuery {
  severity?: string
  status?: string
  sectionId?: string
  page?: number
  pageSize?: number
}

export interface ReportContent {
  reportId: string
  sectionId: string | null
  contentHtml: string
  totalSections: number
  totalChars: number
}

export interface UfaPassedChapterItem {
  chapter: string
  label: string
  count: number
}

export interface UfaSummary {
  available: boolean
  channelUSupported: boolean
  message?: string
  extractionEngine?: string
  fieldsPersisted?: number
  rulesTotal?: number
  rulesFailed?: number
  rulesSkipped?: number
  rulesPassed?: number
  /** 当期比对（scope=current）通过项数 */
  rulesPassedCurrent?: number
  /** 跨期比对（scope=cross）通过项数 */
  rulesPassedCross?: number
  /** 通过项按报告章节（表）的分布 */
  passedChapterDistribution?: UfaPassedChapterItem[]
  reconStatus?: string | null
}

function mapPassedChapterItem(data: any): UfaPassedChapterItem {
  return {
    chapter: String(data.chapter ?? ''),
    label: String(data.label ?? '未分类'),
    count: Number(data.count ?? data.total ?? 0),
  }
}

function mapUfaSummary(data: any): UfaSummary {
  const rawDist =
    data.passed_chapter_distribution ?? data.passedChapterDistribution
  return {
    available: Boolean(data.available),
    channelUSupported: Boolean(data.channel_u_supported ?? data.channelUSupported),
    message: data.message,
    extractionEngine: data.extraction_engine ?? data.extractionEngine,
    fieldsPersisted: data.fields_persisted ?? data.fieldsPersisted,
    rulesTotal: data.rules_total ?? data.rulesTotal,
    rulesFailed: data.rules_failed ?? data.rulesFailed,
    rulesSkipped: data.rules_skipped ?? data.rulesSkipped,
    rulesPassed: data.rules_passed ?? data.rulesPassed,
    rulesPassedCurrent: data.rules_passed_current ?? data.rulesPassedCurrent,
    rulesPassedCross: data.rules_passed_cross ?? data.rulesPassedCross,
    passedChapterDistribution: Array.isArray(rawDist)
      ? rawDist.map(mapPassedChapterItem)
      : [],
    reconStatus: data.recon_status ?? data.reconStatus ?? null,
  }
}

export interface ReportListResponse {
  total: number
  page: number
  pageSize: number
  items: Report[]
}

// 转换后端 snake_case 为前端 camelCase
export function mapReport(data: any): Report {
  return {
    id: data.id,
    fund: data.fund,
    reportType: data.report_type,
    periodEnd: data.period_end,
    status: data.status,
    version: data.version,
    fileUrl: data.file_url ?? null,
    documentTree: data.document_tree || [],
    issueSummary: data.issue_summary || { danger: 0, warning: 0, info: 0, skip: 0 },
    handler: data.handler ?? null,
    createdAt: data.created_at,
    auditVerdict: data.audit_verdict ?? null,
  }
}

function mapIssue(data: any): Issue {
  // 通道 L 只写 evidence_quote（证据定位），公开 API 不改名，此处回退映射为 quote
  const quote = [
    data.highlight_pos?.quote,
    data.highlight_pos?.evidence_quote,
    data.highlight_pos?.evidenceQuote,
  ].find((value): value is string => typeof value === 'string' && value.trim().length > 0)
  return {
    id: data.id,
    reportId: data.report_id,
    severity: data.severity,
    section: data.section,
    sectionTitle: data.section_title || data.section,
    title: data.title,
    description: data.description,
    ruleId: data.rule_id,
    highlightPos: data.highlight_pos
      ? {
          type: data.highlight_pos.type || 'text',
          nodeId: data.highlight_pos.nodeId || data.highlight_pos.node_id || '',
          pageNumber: data.highlight_pos.pageNumber ?? data.highlight_pos.page_number,
          startOffset: data.highlight_pos.startOffset ?? data.highlight_pos.start_offset,
          endOffset: data.highlight_pos.endOffset ?? data.highlight_pos.end_offset,
          quote,
          externalKey: data.highlight_pos.externalKey ?? data.highlight_pos.external_key ?? undefined,
          recon: data.highlight_pos.recon
            ? {
                formula: data.highlight_pos.recon.formula,
                leftValue: data.highlight_pos.recon.leftValue ?? data.highlight_pos.recon.left_value,
                rightValue: data.highlight_pos.recon.rightValue ?? data.highlight_pos.recon.right_value,
                status: data.highlight_pos.recon.status,
                ruleCode: data.highlight_pos.recon.ruleCode ?? data.highlight_pos.recon.rule_code,
                ruleName: data.highlight_pos.recon.ruleName ?? data.highlight_pos.recon.rule_name,
                scope: data.highlight_pos.recon.scope,
              }
            : undefined,
        }
      : null,
    status: data.status,
    handler: data.handler,
    handledAt: data.handled_at,
    createdAt: data.created_at,
    diffValue: data.diff_value,
    aiSuggestion: data.ai_suggestion,
    fundType: data.fund_type ?? null,
    issueSource: data.issue_source ?? null,
    elementType: data.element_type ?? null,
    reconDetail: data.highlight_pos?.recon
      ? {
          formula: data.highlight_pos.recon.formula,
          leftValue: data.highlight_pos.recon.leftValue ?? data.highlight_pos.recon.left_value,
          rightValue: data.highlight_pos.recon.rightValue ?? data.highlight_pos.recon.right_value,
          status: data.highlight_pos.recon.status,
          ruleCode: data.highlight_pos.recon.ruleCode ?? data.highlight_pos.recon.rule_code,
          ruleName: data.highlight_pos.recon.ruleName ?? data.highlight_pos.recon.rule_name,
          scope: data.highlight_pos.recon.scope,
        }
      : null,
  }
}

// ---- 报告列表 ----
export interface CurrentAuditingReport {
  reportId: string | null
  inProgressCount: number
  pendingReviewCount: number
}

export function mapCurrentAuditing(data: any): CurrentAuditingReport {
  return {
    reportId: data.report_id ?? null,
    inProgressCount: data.in_progress_count ?? 0,
    pendingReviewCount: data.pending_review_count ?? 0,
  }
}

export async function getCurrentAuditingReport(): Promise<CurrentAuditingReport> {
  const res = await client.get('/reports/current-auditing')
  return mapCurrentAuditing(res.data)
}

export async function listReports(params?: {
  status?: string
  fundId?: string
  fundCode?: string
  reportType?: string
  fundType?: string
  issueLevel?: string
  period?: string
  page?: number
  pageSize?: number
}): Promise<ReportListResponse> {
  const queryParams: any = {}
  if (params?.status) queryParams.status = params.status
  if (params?.fundId) queryParams.fund_id = params.fundId
  if (params?.fundCode) queryParams.fund_code = params.fundCode
  if (params?.reportType) queryParams.report_type = params.reportType
  if (params?.fundType) queryParams.fund_type = params.fundType
  if (params?.issueLevel) queryParams.issue_level = params.issueLevel
  if (params?.period) queryParams.period = params.period
  if (params?.page) queryParams.page = params.page
  if (params?.pageSize) queryParams.page_size = params.pageSize

  const res = await client.get('/reports', { params: queryParams })
  return {
    total: res.data.total,
    page: res.data.page,
    pageSize: res.data.page_size,
    items: (res.data.items || []).map(mapReport),
  }
}

/** 报告期筛选：库中实际存在的年份（倒序），随数据自动扩展 */
export async function listReportPeriodYears(): Promise<number[]> {
  const res = await client.get('/reports/period-years')
  return (res.data.years || []).map(Number)
}

export async function getReport(id: string): Promise<Report> {
  const res = await client.get(`/reports/${id}`)
  return mapReport(res.data)
}

export async function getReportContent(id: string, sectionId?: string): Promise<ReportContent> {
  const params: any = {}
  if (sectionId) params.section_id = sectionId
  const res = await client.get(`/reports/${id}/content`, { params })
  return {
    reportId: res.data.report_id,
    sectionId: res.data.section_id,
    contentHtml: res.data.content_html,
    totalSections: res.data.total_sections,
    totalChars: res.data.total_chars,
  }
}

export async function getUfaSummary(reportId: string): Promise<UfaSummary> {
  const res = await client.get(`/reports/${reportId}/ufa-summary`)
  return mapUfaSummary(res.data)
}

export async function getIssues(reportId: string, params?: IssueQuery): Promise<IssueListResponse> {
  const queryParams: any = {}
  if (params?.severity) queryParams.severity = params.severity
  if (params?.status) queryParams.status = params.status
  if (params?.sectionId) queryParams.section_id = params.sectionId
  if (params?.page) queryParams.page = params.page
  if (params?.pageSize) queryParams.page_size = params.pageSize

  const res = await client.get(`/reports/${reportId}/issues`, { params: queryParams })
  return {
    total: res.data.total,
    page: res.data.page,
    pageSize: res.data.page_size,
    items: (res.data.items || []).map(mapIssue),
  }
}

/**
 * Fetch all pages of issues, deduplicating by id with last-write-wins.
 * Stops on an empty page or when a page contains no previously unseen ids.
 */
export async function getAllIssues(
  reportId: string,
  params: Omit<IssueQuery, 'page' | 'pageSize'> = {},
  pageSize = 100,
): Promise<IssueListResponse> {
  const itemsById = new Map<string, Issue>()
  let lastReportedTotal = 0
  let page = 1
  const maxPages = 1000

  while (true) {
    if (page > maxPages) {
      throw new Error(`加载问题列表超过最大分页限制（${maxPages} 页）`)
    }

    const res = await getIssues(reportId, { ...params, page, pageSize })
    lastReportedTotal = res.total

    if (res.items.length === 0) break

    let hasNewId = false
    for (const item of res.items) {
      if (!itemsById.has(item.id)) hasNewId = true
      itemsById.set(item.id, item)
    }

    if (!hasNewId) break

    page++
  }

  const items = Array.from(itemsById.values())
  return {
    total: Math.max(lastReportedTotal, items.length),
    page: 1,
    pageSize,
    items,
  }
}

export interface ReconciliationMatrixRow {
  ruleCode: string
  field: string
  left: { source: string; field: string; value: number | null }
  right: { source: string; field: string; value: number | null }
  delta: number | null
  status: 'pass' | 'fail' | 'skip'
}

export interface CrossPeriodRow {
  field: string
  currentValue: string | number | null
  previousValue: string | number | null
  ruleCode: string
  status: string
  level: string
}

export async function getReconciliationMatrix(reportId: string): Promise<ReconciliationMatrixRow[]> {
  const res = await client.get(`/reports/${reportId}/reconciliation-matrix`)
  return (res.data.rows || []).map((r: any) => ({
    ruleCode: r.rule_code,
    field: r.field,
    left: r.left,
    right: r.right,
    delta: r.delta,
    status: r.status,
  }))
}

export async function getCrossPeriod(reportId: string): Promise<{
  previousReportId: string | null
  rows: CrossPeriodRow[]
}> {
  const res = await client.get(`/reports/${reportId}/cross-period`)
  return {
    previousReportId: res.data.previous_report_id,
    rows: (res.data.rows || []).map((r: any) => ({
      field: r.field,
      currentValue: r.current_value,
      previousValue: r.previous_value,
      ruleCode: r.rule_code,
      status: r.status,
      level: r.level,
    })),
  }
}

export async function triggerAudit(reportId: string, options?: {
  forceRerun?: boolean
  ruleScope?: string[]
  llmReview?: boolean
}) {
  const body: any = {}
  if (options?.forceRerun !== undefined) body.force_rerun = options.forceRerun
  if (options?.ruleScope) body.rule_scope = options.ruleScope
  if (options?.llmReview !== undefined) body.llm_review = options.llmReview
  const res = await client.post(`/reports/${reportId}/audit`, body)
  return res.data
}

export async function getTaskProgress(taskId: string) {
  const res = await client.get(`/tasks/${taskId}/progress`)
  return res.data
}

// ---- 报告上传 ----

export interface UploadMeta {
  fundId?: string
  fundCode?: string
  reportType?: string  // annual / semi / q1-q4
  periodEnd?: string   // YYYY-MM-DD
}

export interface UploadItem {
  file: File
  meta?: UploadMeta
}

// 从文件名推断元数据，与后端 DocumentClassifier.classify_by_filename 保持一致
// 支持严格格式 + 中文关键词模糊匹配
const STRICT_FILENAME_RE = /^(\d{4,8})_(annual|semi|q[1-4])_(.*?)\.(pdf|docx?)$/i
const PERIOD_END_MAP: Record<string, string> = {
  annual: '12-31', semi: '06-30', q1: '03-31', q2: '06-30', q3: '09-30', q4: '12-31',
}

// 单一有序交替正则：更具体模式排前面，避免子串误匹配
// 半年度报告/半年报 必须在 年度报告/年报 之前
const FUZZY_REPORT_TYPE_RE = /半年度报告|半年报|中期报告|年度报告|年报|季度报告|季报/i
const FUZZY_REPORT_TYPE_MAP: Record<string, { rtype: string; md: string | null }> = {
  年度报告: { rtype: 'annual', md: '12-31' },
  年报: { rtype: 'annual', md: '12-31' },
  中期报告: { rtype: 'semi', md: '06-30' },
  半年度报告: { rtype: 'semi', md: '06-30' },
  半年报: { rtype: 'semi', md: '06-30' },
  季度报告: { rtype: 'quarterly', md: null },
  季报: { rtype: 'quarterly', md: null },
}

// 季度报告内部具体季度识别规则（优先级降序）
const QUARTER_PATTERNS: Array<{ pattern: RegExp; rtype: string; md: string }> = [
  { pattern: /q4|第4季度|四季度|4季度/i, rtype: 'q4', md: '12-31' },
  { pattern: /q3|第3季度|三季度|3季度/i, rtype: 'q3', md: '09-30' },
  { pattern: /q2|第2季度|二季度|2季度/i, rtype: 'q2', md: '06-30' },
  { pattern: /q1|第1季度|一季度|1季度/i, rtype: 'q1', md: '03-31' },
]

function extractFundCode(filename: string): string | undefined {
  const matches: string[] = []
  const re = /\d{4,8}/g
  let m: RegExpExecArray | null
  while ((m = re.exec(filename)) !== null) {
    matches.push(m[0])
  }
  if (matches.length === 0) return undefined

  // 优先 6 位基金代码，并排除 20XX 年份
  const sixDigit = matches.filter(x => x.length === 6)
  if (sixDigit.length > 0) {
    const nonYearSix = sixDigit.filter(x => !(x.length === 4 && x.startsWith('20')))
    return nonYearSix[0] || sixDigit[0]
  }

  const byLength = [...matches].sort((a, b) => b.length - a.length)
  const nonYear = byLength.filter(x => !(x.length === 4 && x.startsWith('20')))
  return nonYear[0] || matches[0]
}

function inferMetaFromFilename(filename: string): UploadMeta {
  const name = (filename || '').trim()
  if (!name) return {}

  // 1. 先尝试严格正则（向后兼容）
  const strictMatch = name.match(STRICT_FILENAME_RE)
  if (strictMatch) {
    const [, code, rtypeRaw, rest] = strictMatch
    const rtype = rtypeRaw.toLowerCase()
    const yearMatch = rest.match(/(20\d{2})/)
    const year = yearMatch ? yearMatch[1] : String(new Date().getFullYear())
    return {
      fundCode: code,
      reportType: rtype,
      periodEnd: `${year}-${PERIOD_END_MAP[rtype] || '12-31'}`,
    }
  }

  // 2. 严格匹配失败，使用关键词模糊匹配
  const fuzzyMatch = name.match(FUZZY_REPORT_TYPE_RE)
  if (fuzzyMatch) {
    const matched = fuzzyMatch[0]
    const meta = FUZZY_REPORT_TYPE_MAP[matched]
    if (meta) {
      let rtype = meta.rtype
      let md = meta.md

      if (rtype === 'quarterly') {
        // 尝试识别具体季度，无法识别时默认 q1
        const quarter = QUARTER_PATTERNS.find(q => q.pattern.test(name))
        if (quarter) {
          rtype = quarter.rtype
          md = quarter.md
        } else {
          rtype = 'q1'
          md = '03-31'
        }
      }

      const fundCode = extractFundCode(name)
      const yearMatch = name.match(/(20\d{2})/)
      const year = yearMatch ? yearMatch[1] : String(new Date().getFullYear())

      return {
        fundCode,
        reportType: rtype,
        periodEnd: `${year}-${md || '12-31'}`,
      }
    }
  }

  return {}
}

/**
 * 上传报告。每个文件可传入元数据（fundId/fundCode/reportType/periodEnd），
 * 未传时会尝试从文件名《{fund_code}_{report_type}_*.pdf》推断。
 *
 * 后端要求必填三字段：fund_id（或 fund_code）、report_type、period_end。
 */
export async function uploadReports(
  files: File[] | UploadItem[],
  onProgress?: (file: string, status: string) => void,
): Promise<{ success: number; failed: number }> {
  let success = 0
  let failed = 0
  for (const item of files) {
    const file: File = (item as UploadItem).file ?? (item as File)
    const meta: UploadMeta = (item as UploadItem).meta ?? {}
    try {
      onProgress?.(file.name, '上传中')
      const formData = new FormData()
      formData.append('file', file)

      // 补全元数据：优先 meta，其次从文件名推断
      const inferred = inferMetaFromFilename(file.name)
      const fundId = meta.fundId
      const fundCode = meta.fundCode || inferred.fundCode
      const reportType = meta.reportType || inferred.reportType
      const periodEnd = meta.periodEnd || inferred.periodEnd
      if (fundId) formData.append('fund_id', fundId)
      if (fundCode) formData.append('fund_code', fundCode)
      if (reportType) formData.append('report_type', reportType)
      if (periodEnd) formData.append('period_end', periodEnd)

      await client.post('/reports/upload', formData, {
        headers: { 'Content-Type': 'multipart/form-data' },
        timeout: 120000,
      })
      onProgress?.(file.name, '识别成功')
      success++
    } catch (e) {
      onProgress?.(file.name, '识别失败')
      failed++
    }
  }
  return { success, failed }
}

// ---- 提交复核 ----
export async function submitReview(reportId: string, data: {
  reviewer: string
  conclusion: string
  comment?: string
}): Promise<void> {
  await client.post(`/reports/${reportId}/submit-review`, data)
}

// ---- 导出报告列表 ----
export async function exportReports(params?: { status?: string; format?: string }): Promise<Blob> {
  const res = await client.get('/reports/export', {
    params: { status: params?.status, format: params?.format || 'xlsx' },
    responseType: 'blob',
  })
  return res.data
}

// ---- 下载单个报告文件 ----
export async function downloadReport(reportId: string): Promise<Blob> {
  const res = await client.get(`/reports/${reportId}/download`, {
    responseType: 'blob',
  })
  return res.data
}

// ---- 批量导出文档 ----
export async function batchExportDocs(params?: { tab?: string; ids?: string[]; format?: string }): Promise<Blob> {
  const res = await client.post('/reports/batch-export', {
    tab: params?.tab || 'periodic',
    ids: params?.ids || [],
    format: params?.format || 'xlsx',
  }, {
    responseType: 'blob',
  })
  return res.data
}

// ---- 删除单个报告 ----
export interface DeleteReportResult {
  success: boolean
  message: string
  deleted: {
    reportId: string
    issues: number
  }
}

export async function deleteReport(reportId: string): Promise<DeleteReportResult> {
  const res = await client.delete(`/reports/${reportId}`)
  return {
    success: res.data.success,
    message: res.data.message,
    deleted: {
      reportId: res.data.deleted?.report_id ?? reportId,
      issues: res.data.deleted?.issues ?? 0,
    },
  }
}

// ---- 清空全部数据 ----
export interface ClearAllResult {
  success: boolean
  message: string
  deleted: {
    sessions: number
    fileUrlsCleaned: number
  }
}

export async function clearAllData(): Promise<ClearAllResult> {
  const res = await client.delete('/reports/clear-all')
  return {
    success: res.data.success,
    message: res.data.message,
    deleted: {
      sessions: res.data.deleted?.sessions ?? 0,
      fileUrlsCleaned: res.data.deleted?.file_urls_cleaned ?? 0,
    },
  }
}

export interface UfaFieldValue {
  category: string
  ufaAddress: string
  label: string
  rawValue: string
  numericValue: number | null
  sourceTableIndex: number | null
  sourceRow: number | null
  sourceCol: number | null
}

export interface UfaFieldsResponse {
  reportId: string
  runId: string | null
  fields: UfaFieldValue[]
}

export async function getUfaFields(reportId: string): Promise<UfaFieldsResponse> {
  const res = await client.get(`/reports/${reportId}/ufa-fields`)
  return {
    reportId: res.data.report_id,
    runId: res.data.run_id,
    fields: (res.data.fields || []).map((f: any) => ({
      category: f.category,
      ufaAddress: f.ufa_address,
      label: f.label,
      rawValue: f.raw_value,
      numericValue: f.numeric_value,
      sourceTableIndex: f.source_table_index,
      sourceRow: f.source_row,
      sourceCol: f.source_col,
    })),
  }
}

export interface UfaReconciliationLeftItem {
  ufaKey: string
  tableIndex: number | null
  row: number | null
  col: number | null
  cellText: string
}

export interface UfaReconciliationResult {
  id: string
  ruleCode: string
  ruleName: string
  formula: string
  status: string
  severity: string
  leftValue: string | null
  rightValue: string | null
  diffValue: string | null
  message: string | null
  missingFields: string[]
  placeholderFields: string[]
  valueOrigin: string
  leftItems: UfaReconciliationLeftItem[]
}

export interface UfaReconciliationsResponse {
  reportId: string
  runId: string | null
  scope: UfaReconciliationScope
  results: UfaReconciliationResult[]
}

export async function getUfaReconciliations(
  reportId: string,
  scope: UfaReconciliationScope = 'current',
): Promise<UfaReconciliationsResponse> {
  const res = await client.get(`/reports/${reportId}/ufa-reconciliations`, { params: { scope } })
  const responseScope = res.data.scope
  const rawResults = Array.isArray(res.data.results) ? res.data.results : []
  return {
    reportId: String(res.data.report_id ?? reportId),
    runId: res.data.run_id == null ? null : String(res.data.run_id),
    scope: responseScope === 'current' || responseScope === 'cross' ? responseScope : scope,
    results: rawResults.map((r: any) => ({
      id: String(r.id ?? ''),
      ruleCode: String(r.rule_code ?? 'UNKNOWN'),
      ruleName: String(r.rule_name ?? '未命名规则'),
      formula: String(r.formula ?? ''),
      status: String(r.status ?? 'invalid'),
      severity: String(r.severity ?? 'warning'),
      leftValue: r.left_value == null ? null : String(r.left_value),
      rightValue: r.right_value == null ? null : String(r.right_value),
      diffValue: r.diff_value == null ? null : String(r.diff_value),
      message: r.message == null ? null : String(r.message),
      missingFields: Array.isArray(r.missing_fields) ? r.missing_fields.map(String) : [],
      placeholderFields: Array.isArray(r.placeholder_fields) ? r.placeholder_fields.map(String) : [],
      valueOrigin: String(r.value_origin ?? 'real'),
      leftItems: Array.isArray(r.left_items)
        ? r.left_items.map((it: any) => ({
            ufaKey: String(it.ufa_key ?? ''),
            tableIndex: it.table_index == null ? null : Number(it.table_index),
            row: it.row == null ? null : Number(it.row),
            col: it.col == null ? null : Number(it.col),
            cellText: String(it.cell_text ?? ''),
          }))
        : [],
    })),
  }
}
