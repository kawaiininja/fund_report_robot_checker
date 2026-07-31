/**
 * 通道 C（文字 AI 审核）规则配置接口
 * 对接后端 /api/text-audit-config（12+2 端点）
 * 响应 snake_case → 前端 camelCase（mapXxx 系列），模板层禁止直接消费 snake_case
 * 所有写接口必须携带非空 reason；PUT 更新携带 expected_version 乐观锁
 */
import client from './client'

// ---- 类型 ----

export interface TextAuditRule {
  id: string
  ruleType: string // dimension | section_requirement | banned_word
  code: string
  name: string
  content: string
  defaultSeverity: string // danger | warning | info
  reportType: string // '' | annual | semi | quarterly
  enabled: boolean
  sortOrder: number
  version: number
  effective: boolean | null
  inherited: boolean | null
}

export interface TextAuditRuleList {
  reportType: string
  items: TextAuditRule[]
}

export interface TextAuditPromptSegment {
  id: string
  segmentKey: string // role_instruction | cross_check_instruction | dimension_extra
  dimensionCode: string
  templateText: string
  reportType: string
  enabled: boolean
  version: number
}

export interface TextAuditSegmentList {
  reportType: string
  items: TextAuditPromptSegment[]
}

export interface TextAuditExecParam {
  id: string
  key: string
  value: string
  reportType: string
  version: number
  description: string | null
}

export interface TextAuditExecParamList {
  reportType: string
  items: TextAuditExecParam[]
}

export interface TextAuditPromptPreview {
  prompt: string
  reportType: string
  sectionId: string
  revision: number
}

export interface TextAuditBatchImportResult {
  created: string[]
  skipped: string[]
}

export interface TextAuditReloadResult {
  reloaded: boolean
  revision: number
  broadcastOk: boolean
}

// ---- mapXxx ----

export function mapTextAuditRule(data: any): TextAuditRule {
  return {
    id: data.id,
    ruleType: data.rule_type,
    code: data.code,
    name: data.name,
    content: data.content,
    defaultSeverity: data.default_severity,
    reportType: data.report_type,
    enabled: data.enabled,
    sortOrder: data.sort_order,
    version: data.version,
    effective: data.effective ?? null,
    inherited: data.inherited ?? null,
  }
}

export function mapTextAuditPromptSegment(data: any): TextAuditPromptSegment {
  return {
    id: data.id,
    segmentKey: data.segment_key,
    dimensionCode: data.dimension_code,
    templateText: data.template_text,
    reportType: data.report_type,
    enabled: data.enabled,
    version: data.version,
  }
}

export function mapTextAuditExecParams(data: any): TextAuditExecParam {
  return {
    id: data.id,
    key: data.key,
    value: data.value,
    reportType: data.report_type,
    version: data.version,
    description: data.description ?? null,
  }
}

export function mapPromptPreview(data: any): TextAuditPromptPreview {
  return {
    prompt: data.prompt,
    reportType: data.report_type,
    sectionId: data.section_id,
    revision: data.revision,
  }
}

// ---- 规则 ----

export async function listTextAuditRules(reportType: string = ''): Promise<TextAuditRuleList> {
  const res = await client.get('/text-audit-config/rules', {
    params: { report_type: reportType },
  })
  return {
    reportType: res.data.report_type,
    items: (res.data.items || []).map(mapTextAuditRule),
  }
}

export async function createTextAuditRule(data: {
  ruleType: string
  code: string
  name: string
  content: string
  defaultSeverity?: string
  reportType?: string
  enabled?: boolean
  sortOrder?: number
  reason: string
}): Promise<TextAuditRule> {
  const res = await client.post('/text-audit-config/rules', {
    rule_type: data.ruleType,
    code: data.code,
    name: data.name,
    content: data.content,
    default_severity: data.defaultSeverity ?? 'warning',
    report_type: data.reportType ?? '',
    enabled: data.enabled ?? true,
    sort_order: data.sortOrder ?? 0,
    reason: data.reason,
  })
  return mapTextAuditRule(res.data)
}

export async function updateTextAuditRule(
  ruleId: string,
  data: {
    code?: string
    name?: string
    content?: string
    defaultSeverity?: string
    enabled?: boolean
    sortOrder?: number
    expectedVersion?: number
    reason: string
  },
): Promise<TextAuditRule> {
  const body: any = { reason: data.reason }
  if (data.code !== undefined) body.code = data.code
  if (data.name !== undefined) body.name = data.name
  if (data.content !== undefined) body.content = data.content
  if (data.defaultSeverity !== undefined) body.default_severity = data.defaultSeverity
  if (data.enabled !== undefined) body.enabled = data.enabled
  if (data.sortOrder !== undefined) body.sort_order = data.sortOrder
  if (data.expectedVersion !== undefined) body.expected_version = data.expectedVersion
  const res = await client.put(`/text-audit-config/rules/${ruleId}`, body)
  return mapTextAuditRule(res.data)
}

export async function deleteTextAuditRule(
  ruleId: string,
  reason: string,
): Promise<{ success: boolean; id: string }> {
  const res = await client.delete(`/text-audit-config/rules/${ruleId}`, {
    params: { reason },
  })
  return res.data
}

export async function batchImportBannedWords(data: {
  text: string
  reportType?: string
  reason: string
}): Promise<TextAuditBatchImportResult> {
  const res = await client.post('/text-audit-config/rules/batch-import', {
    text: data.text,
    report_type: data.reportType ?? '',
    reason: data.reason,
  })
  return res.data
}

// ---- Prompt 片段 ----

export async function listTextAuditPromptSegments(reportType: string = ''): Promise<TextAuditSegmentList> {
  const res = await client.get('/text-audit-config/prompt-segments', {
    params: { report_type: reportType },
  })
  return {
    reportType: res.data.report_type,
    items: (res.data.items || []).map(mapTextAuditPromptSegment),
  }
}

export async function createTextAuditPromptSegment(data: {
  segmentKey: string
  dimensionCode?: string
  templateText: string
  reportType?: string
  enabled?: boolean
  reason: string
}): Promise<TextAuditPromptSegment> {
  const res = await client.post('/text-audit-config/prompt-segments', {
    segment_key: data.segmentKey,
    dimension_code: data.dimensionCode ?? '',
    template_text: data.templateText,
    report_type: data.reportType ?? '',
    enabled: data.enabled ?? true,
    reason: data.reason,
  })
  return mapTextAuditPromptSegment(res.data)
}

export async function updateTextAuditPromptSegment(
  segmentId: string,
  data: {
    templateText?: string
    enabled?: boolean
    expectedVersion?: number
    reason: string
  },
): Promise<TextAuditPromptSegment> {
  const body: any = { reason: data.reason }
  if (data.templateText !== undefined) body.template_text = data.templateText
  if (data.enabled !== undefined) body.enabled = data.enabled
  if (data.expectedVersion !== undefined) body.expected_version = data.expectedVersion
  const res = await client.put(`/text-audit-config/prompt-segments/${segmentId}`, body)
  return mapTextAuditPromptSegment(res.data)
}

export async function deleteTextAuditPromptSegment(
  segmentId: string,
  reason: string,
): Promise<{ success: boolean; id: string }> {
  const res = await client.delete(`/text-audit-config/prompt-segments/${segmentId}`, {
    params: { reason },
  })
  return res.data
}

// ---- 执行参数 ----

export async function listTextAuditExecParams(reportType: string = ''): Promise<TextAuditExecParamList> {
  const res = await client.get('/text-audit-config/exec-params', {
    params: { report_type: reportType },
  })
  return {
    reportType: res.data.report_type,
    items: (res.data.items || []).map(mapTextAuditExecParams),
  }
}

export async function updateTextAuditExecParams(data: {
  updates: { key: string; value: number; expectedVersion?: number }[]
  reportType?: string
  reason: string
}): Promise<TextAuditExecParamList> {
  const res = await client.put('/text-audit-config/exec-params', {
    updates: data.updates.map(u => {
      const item: any = { key: u.key, value: u.value }
      if (u.expectedVersion !== undefined) item.expected_version = u.expectedVersion
      return item
    }),
    report_type: data.reportType ?? '',
    reason: data.reason,
  })
  return {
    reportType: res.data.report_type,
    items: (res.data.items || []).map(mapTextAuditExecParams),
  }
}

export async function deleteTextAuditExecParam(
  key: string,
  reportType: string,
  reason: string,
): Promise<{ success: boolean; key: string; reportType: string }> {
  const res = await client.delete(`/text-audit-config/exec-params/${key}`, {
    params: { report_type: reportType, reason },
  })
  return res.data
}

// ---- 预览 / reload ----

export async function previewTextAuditPrompt(
  reportType: string = '',
  sectionId: string = 'sec1',
): Promise<TextAuditPromptPreview> {
  const res = await client.get('/text-audit-config/preview-prompt', {
    params: { report_type: reportType, section_id: sectionId },
  })
  return mapPromptPreview(res.data)
}

export async function reloadTextAuditConfig(): Promise<TextAuditReloadResult> {
  const res = await client.post('/text-audit-config/reload')
  return {
    reloaded: res.data.reloaded,
    revision: res.data.revision,
    broadcastOk: res.data.broadcast_ok,
  }
}
