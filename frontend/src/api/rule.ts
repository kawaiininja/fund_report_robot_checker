/**
 * 规则相关接口
 */
import client from './client'

export interface Rule {
  id: string
  parentId: string | null
  category: string
  code: string
  name: string
  description: string | null
  expression: string | null
  severity: string
  enabled: boolean
  createdAt: string | null
  scope?: string
  hits?: number
  version?: string
  hitRate?: string
  status?: string
}

export interface RuleListResponse {
  total: number
  page: number
  pageSize: number
  items: Rule[]
}

function mapRule(data: any): Rule {
  return {
    id: data.id,
    parentId: data.parent_id,
    category: data.category,
    code: data.code,
    name: data.name,
    description: data.description,
    expression: data.expression,
    severity: data.severity,
    enabled: data.enabled,
    createdAt: data.created_at,
    scope: data.scope,
    hits: data.hits,
    version: data.version,
    hitRate: data.hit_rate,
    status: data.status,
  }
}

export async function listRules(params?: {
  category?: string
  enabled?: boolean
  page?: number
  pageSize?: number
}): Promise<RuleListResponse> {
  const queryParams: any = {}
  if (params?.category) queryParams.category = params.category
  if (params?.enabled !== undefined) queryParams.enabled = params.enabled
  if (params?.page) queryParams.page = params.page
  if (params?.pageSize) queryParams.page_size = params.pageSize

  const res = await client.get('/rules', { params: queryParams })
  return {
    total: res.data.total,
    page: res.data.page,
    pageSize: res.data.page_size,
    items: (res.data.items || []).map(mapRule),
  }
}

export async function getRule(ruleId: string): Promise<Rule> {
  const res = await client.get(`/rules/${ruleId}`)
  return mapRule(res.data)
}

export async function createRule(data: {
  category: string
  code: string
  name: string
  description?: string
  expression?: string
  severity?: string
  parentId?: string
}): Promise<Rule> {
  const body: any = {
    category: data.category,
    code: data.code,
    name: data.name,
  }
  if (data.description) body.description = data.description
  if (data.expression) body.expression = data.expression
  if (data.severity) body.severity = data.severity
  if (data.parentId) body.parent_id = data.parentId

  const res = await client.post('/rules', body)
  return mapRule(res.data)
}

export async function toggleRule(ruleId: string): Promise<{ id: string; enabled: boolean }> {
  const res = await client.patch(`/rules/${ruleId}/toggle`)
  return res.data
}

// ---- 导出规则 ----
export async function exportRules(params?: { category?: string; enabled?: boolean }): Promise<Blob> {
  const res = await client.get('/rules/export', {
    params: { category: params?.category, enabled: params?.enabled },
    responseType: 'blob',
  })
  return res.data
}

// ---- 导入规则 ----
export async function importRules(file: File): Promise<{ imported: number; skipped: number }> {
  const formData = new FormData()
  formData.append('file', file)
  const res = await client.post('/rules/import', formData, {
    headers: { 'Content-Type': 'multipart/form-data' },
  })
  return res.data
}

// ---- UFA Excel 规则热重载 ----

export interface UfaRuleParseError {
  ruleSheet?: string
  ruleNo: string
  formula?: string
  message: string
}

export interface UfaRulesStatus {
  loaded: boolean
  loadedAt?: string
  rulesDir?: string | null
  reconciliationCurrent: number
  reconciliationCross: number
  extractionTables: number
  fundCount: number
  formulasCached: number
  parseErrors: UfaRuleParseError[]
  warnings: string[]
  success: boolean
}

export class UfaRulesReloadError extends Error {
  parseErrors: UfaRuleParseError[]
  warnings: string[]
  partialResult?: UfaRulesStatus

  constructor(message: string, options: {
    parseErrors: UfaRuleParseError[]
    warnings?: string[]
    partialResult?: UfaRulesStatus
  }) {
    super(message)
    this.name = 'UfaRulesReloadError'
    this.parseErrors = options.parseErrors
    this.warnings = options.warnings ?? []
    this.partialResult = options.partialResult
  }
}

function mapUfaParseError(data: any): UfaRuleParseError {
  return {
    ruleSheet: data.rule_sheet,
    ruleNo: data.rule_no,
    formula: data.formula,
    message: data.message,
  }
}

function mapUfaRulesStatus(data: any): UfaRulesStatus {
  return {
    loaded: data.loaded,
    loadedAt: data.loaded_at,
    rulesDir: data.rules_dir,
    reconciliationCurrent: data.reconciliation_current ?? 0,
    reconciliationCross: data.reconciliation_cross ?? 0,
    extractionTables: data.extraction_tables ?? 0,
    fundCount: data.fund_count ?? 0,
    formulasCached: data.formulas_cached ?? 0,
    parseErrors: (data.parse_errors ?? []).map(mapUfaParseError),
    warnings: data.warnings ?? [],
    success: data.success ?? false,
  }
}

export async function getUfaRulesStatus(): Promise<UfaRulesStatus> {
  const res = await client.get('/rules/ufa/status')
  return mapUfaRulesStatus(res.data)
}

export async function reloadUfaRules(): Promise<UfaRulesStatus> {
  try {
    const res = await client.post('/rules/ufa-reload')
    return mapUfaRulesStatus(res.data)
  } catch (error: any) {
    const detail = error?.response?.data?.detail
    if (detail?.code === 'UFA_RULES_RELOAD_PARTIAL' && detail?.result) {
      const partialResult = mapUfaRulesStatus(detail.result)
      throw new UfaRulesReloadError(detail.message || 'UFA 规则重载存在错误', {
        parseErrors: partialResult.parseErrors,
        warnings: partialResult.warnings,
        partialResult,
      })
    }
    throw error
  }
}

// ============================================================
// 统一规则治理（策略 A）阶段一：统一规则 + 动态分类树
// ============================================================

/** 统一规则 —— 聚合四来源的公共视图 */
export interface UnifiedRule {
  id: string
  categoryId: string | null
  categoryCode: string | null
  ruleKind: string
  code: string
  name: string
  description: string | null
  severity: string
  enabled: boolean
  status: string
  source: string
  engineType: string
  engineRef: string | null
  priority: number
  sourceFingerprint: string | null
  currentVersionId: string | null
  createdAt: string | null
}

export interface UnifiedRuleListResponse {
  total: number
  page: number
  pageSize: number
  items: UnifiedRule[]
}

function mapUnifiedRule(data: any): UnifiedRule {
  return {
    id: data.id,
    categoryId: data.category_id,
    categoryCode: data.category_code,
    ruleKind: data.rule_kind,
    code: data.code,
    name: data.name,
    description: data.description,
    severity: data.severity,
    enabled: data.enabled,
    status: data.status,
    source: data.source,
    engineType: data.engine_type,
    engineRef: data.engine_ref,
    priority: data.priority ?? 0,
    sourceFingerprint: data.source_fingerprint,
    currentVersionId: data.current_version_id,
    createdAt: data.created_at,
  }
}

/** 分类树节点 —— 含真实规则计数 */
export interface RuleCategoryNode {
  id: string
  code: string
  name: string
  icon: string | null
  ruleKind: string | null
  sortOrder: number
  count: number
  children: RuleCategoryNode[]
}

export interface RuleCategoryTreeResponse {
  total: number
  nodes: RuleCategoryNode[]
}

function mapRuleCategoryNode(data: any): RuleCategoryNode {
  return {
    id: data.id,
    code: data.code,
    name: data.name,
    icon: data.icon,
    ruleKind: data.rule_kind,
    sortOrder: data.sort_order ?? 0,
    count: data.count ?? 0,
    children: (data.children ?? []).map(mapRuleCategoryNode),
  }
}

/** 统一规则列表 —— 聚合四来源 */
export async function listUnifiedRules(params?: {
  categoryCode?: string
  ruleKind?: string
  source?: string
  enabled?: boolean
  search?: string
  page?: number
  pageSize?: number
}): Promise<UnifiedRuleListResponse> {
  const queryParams: any = {}
  if (params?.categoryCode) queryParams.category_code = params.categoryCode
  if (params?.ruleKind) queryParams.rule_kind = params.ruleKind
  if (params?.source) queryParams.source = params.source
  if (params?.enabled !== undefined) queryParams.enabled = params.enabled
  if (params?.search) queryParams.search = params.search
  if (params?.page) queryParams.page = params.page
  if (params?.pageSize) queryParams.page_size = params.pageSize

  const res = await client.get('/rules/unified', { params: queryParams })
  return {
    total: res.data.total,
    page: res.data.page,
    pageSize: res.data.page_size,
    items: (res.data.items || []).map(mapUnifiedRule),
  }
}

/** 动态分类树 —— 含各节点真实规则计数 */
export async function getRuleCategories(): Promise<RuleCategoryTreeResponse> {
  const res = await client.get('/rule-categories')
  return {
    total: res.data.total,
    nodes: (res.data.nodes || []).map(mapRuleCategoryNode),
  }
}

// ============================================================
// 统一规则详情（含子表扩展字段）
// ============================================================

export interface ExtractionRuleDetail {
  reportType: string | null
  tableName: string | null
  totalCols: string | null
  itemCol: string | null
  dataStartCol: string | null
  itemStartRow: number | null
  columnNames: string[]
  splitCol: string | null
  splitKeyword: string | null
  shareCount: number | null
}

export interface ClassificationRuleDetail {
  classifyTarget: string | null
  keywords: string[]
  outputValue: string | null
  priority: number
  productionEnabled: boolean
}

export interface UnifiedRuleDetail extends UnifiedRule {
  extractionDetail: ExtractionRuleDetail | null
  classificationDetail: ClassificationRuleDetail | null
}

function mapExtractionDetail(data: any): ExtractionRuleDetail | null {
  if (!data) return null
  return {
    reportType: data.report_type,
    tableName: data.table_name,
    totalCols: data.total_cols,
    itemCol: data.item_col,
    dataStartCol: data.data_start_col,
    itemStartRow: data.item_start_row,
    columnNames: data.column_names ?? [],
    splitCol: data.split_col,
    splitKeyword: data.split_keyword,
    shareCount: data.share_count,
  }
}

function mapClassificationDetail(data: any): ClassificationRuleDetail | null {
  if (!data) return null
  return {
    classifyTarget: data.classify_target,
    keywords: data.keywords ?? [],
    outputValue: data.output_value,
    priority: data.priority ?? 0,
    productionEnabled: data.production_enabled ?? false,
  }
}

/** 获取统一规则详情（含子表扩展字段） */
export async function getUnifiedRuleDetail(ruleId: string): Promise<UnifiedRuleDetail> {
  const res = await client.get(`/rules/unified/${ruleId}`)
  return {
    ...mapUnifiedRule(res.data),
    extractionDetail: mapExtractionDetail(res.data.extraction_detail),
    classificationDetail: mapClassificationDetail(res.data.classification_detail),
  }
}

// ============================================================
// 版本管理 API
// ============================================================

export interface ReconciliationRuleDetail {
  reconScope: string | null
  formula: string | null
  rawFormula: string | null
  problemType: string | null
  ruleSheet: string | null
  ruleNo: string | null
  remark: string | null
}

export interface RuleVersion {
  id: string
  ruleId: string
  versionNo: number
  snapshot: Record<string, any> | null
  changeSummary: string | null
  changedFields: string[] | null
  createdAt: string | null
  createdBy: string | null
}

export interface RuleVersionListResponse {
  ruleId: string
  versions: RuleVersion[]
}

export interface RuleApproval {
  id: string
  ruleId: string
  targetVersionId: string | null
  action: string
  status: string
  requestedBy: string | null
  approvedBy: string | null
  reason: string | null
  createdAt: string | null
  decidedAt: string | null
}

function mapRuleVersion(data: any): RuleVersion {
  return {
    id: data.id,
    ruleId: data.rule_id,
    versionNo: data.version_no,
    snapshot: data.snapshot,
    changeSummary: data.change_summary,
    changedFields: data.changed_fields,
    createdAt: data.created_at,
    createdBy: data.created_by,
  }
}

function mapRuleApproval(data: any): RuleApproval {
  return {
    id: data.id,
    ruleId: data.rule_id,
    targetVersionId: data.target_version_id,
    action: data.action,
    status: data.status,
    requestedBy: data.requested_by,
    approvedBy: data.approved_by,
    reason: data.reason,
    createdAt: data.created_at,
    decidedAt: data.decided_at,
  }
}

/** 获取规则版本历史 */
export async function listRuleVersions(ruleId: string): Promise<RuleVersionListResponse> {
  const res = await client.get(`/rules/${ruleId}/versions`)
  return {
    ruleId: res.data.rule_id,
    versions: (res.data.versions || []).map(mapRuleVersion),
  }
}

/** 回滚到指定版本（admin） */
export async function rollbackRule(ruleId: string, versionId: string, reason: string): Promise<{
  ruleId: string
  newVersionId: string
  versionNo: number
  approvalId: string
}> {
  const res = await client.post(`/rules/${ruleId}/versions/${versionId}/rollback`, { reason })
  return res.data
}

/** 获取规则审批记录 */
export async function listRuleApprovals(ruleId: string): Promise<RuleApproval[]> {
  const res = await client.get(`/rules/${ruleId}/approvals`)
  return (res.data || []).map(mapRuleApproval)
}

// ============================================================
// 单规则测试 + dry-run API
// ============================================================

export interface RuleTestResult {
  ruleId: string
  ruleCode: string
  status: string
  issueCandidates: Array<{
    ruleCode: string
    severity: string
    sectionId: string
    title: string
    description: string
  }>
  durationMs: number
  resultHash: string
  errorCode: string | null
  errorMessage: string | null
}

export interface DryRunResult extends RuleTestResult {
  reportId: string
}

/** 单规则测试（传样例数据） */
export async function testRule(ruleId: string, sampleInput: {
  sections?: Array<{ id: string; content: string }>
  reportType?: string
}): Promise<RuleTestResult> {
  const res = await client.post(`/rules/${ruleId}/test`, { sample_input: sampleInput })
  return {
    ruleId: res.data.rule_id,
    ruleCode: res.data.rule_code,
    status: res.data.status,
    issueCandidates: res.data.issue_candidates || [],
    durationMs: res.data.duration_ms,
    resultHash: res.data.result_hash,
    errorCode: res.data.error_code,
    errorMessage: res.data.error_message,
  }
}

/** 对指定报告 dry-run */
export async function dryRunRule(ruleId: string, reportId: string): Promise<DryRunResult> {
  const res = await client.post(`/rules/${ruleId}/dry-run`, { report_id: reportId })
  return {
    ruleId: res.data.rule_id,
    ruleCode: res.data.rule_code,
    reportId: res.data.report_id,
    status: res.data.status,
    issueCandidates: res.data.issue_candidates || [],
    durationMs: res.data.duration_ms,
    resultHash: res.data.result_hash,
    errorCode: res.data.error_code,
    errorMessage: res.data.error_message,
  }
}
