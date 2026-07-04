/**
 * 规则引擎页面配置持久化 — API 层
 *
 * 对接后端 /api/page-config，含模块注册、视图状态、表单草稿三类接口。
 * 遵循项目约定：后端返回 snake_case，前端通过 mapXxx() 转换为 camelCase。
 */
import client from './client'

// ---- 类型定义 ----

export interface PageModule {
  id: string
  pageKey: string
  moduleKey: string
  parentKey: string | null
  displayName: string
  icon: string | null
  ruleKind: string | null
  sortOrder: number
  isActive: boolean
  configSchema: Record<string, unknown> | null
  schemaVersion: number
  meta: Record<string, unknown> | null
  version: number
  createdAt: string | null
  updatedAt: string | null
}

export interface ModuleListResult {
  pageKey: string
  modules: PageModule[]
}

export interface ViewState {
  id: string
  pageKey: string
  moduleKey: string
  stateData: Record<string, unknown>
  version: number
  updatedAt: string | null
}

export interface StateBatchResult {
  pageKey: string
  states: ViewState[]
}

export interface FormDraft {
  id: string
  pageKey: string
  moduleKey: string
  draftType: string
  targetId: string | null
  draftData: Record<string, unknown>
  version: number
  expiresAt: string | null
  updatedAt: string | null
}

export interface VersionConflictError {
  code: 'VERSION_CONFLICT'
  message: string
  currentVersion: number
  yourVersion: number
}

// ---- snake_case → camelCase 映射 ----

function mapModule(raw: any): PageModule {
  return {
    id: raw.id,
    pageKey: raw.page_key,
    moduleKey: raw.module_key,
    parentKey: raw.parent_key,
    displayName: raw.display_name,
    icon: raw.icon,
    ruleKind: raw.rule_kind,
    sortOrder: raw.sort_order,
    isActive: raw.is_active,
    configSchema: raw.config_schema,
    schemaVersion: raw.schema_version,
    meta: raw.meta,
    version: raw.version,
    createdAt: raw.created_at,
    updatedAt: raw.updated_at,
  }
}

function mapState(raw: any): ViewState {
  return {
    id: raw.id,
    pageKey: raw.page_key,
    moduleKey: raw.module_key,
    stateData: raw.state_data,
    version: raw.version,
    updatedAt: raw.updated_at,
  }
}

function mapDraft(raw: any): FormDraft {
  return {
    id: raw.id,
    pageKey: raw.page_key,
    moduleKey: raw.module_key,
    draftType: raw.draft_type,
    targetId: raw.target_id,
    draftData: raw.draft_data,
    version: raw.version,
    expiresAt: raw.expires_at,
    updatedAt: raw.updated_at,
  }
}

// ---- 模块注册接口 ----

export async function listModules(params?: {
  pageKey?: string
  includeInactive?: boolean
}): Promise<ModuleListResult> {
  const res = await client.get('/page-config/modules', { params: {
    page_key: params?.pageKey ?? 'rules_engine',
    include_inactive: params?.includeInactive ?? false,
  }})
  return {
    pageKey: res.data.page_key,
    modules: (res.data.modules || []).map(mapModule),
  }
}

export async function createModule(data: {
  pageKey: string
  moduleKey: string
  displayName: string
  parentKey?: string
  icon?: string
  ruleKind?: string
  sortOrder?: number
  configSchema?: Record<string, unknown>
  meta?: Record<string, unknown>
}): Promise<PageModule> {
  const res = await client.post('/page-config/modules', {
    page_key: data.pageKey,
    module_key: data.moduleKey,
    display_name: data.displayName,
    parent_key: data.parentKey,
    icon: data.icon,
    rule_kind: data.ruleKind,
    sort_order: data.sortOrder,
    config_schema: data.configSchema,
    meta: data.meta,
  })
  return mapModule(res.data)
}

export async function updateModule(moduleId: string, data: {
  displayName?: string
  icon?: string
  ruleKind?: string
  sortOrder?: number
  isActive?: boolean
  configSchema?: Record<string, unknown>
  meta?: Record<string, unknown>
  version: number
}): Promise<PageModule> {
  const res = await client.put(`/page-config/modules/${moduleId}`, {
    display_name: data.displayName,
    icon: data.icon,
    rule_kind: data.ruleKind,
    sort_order: data.sortOrder,
    is_active: data.isActive,
    config_schema: data.configSchema,
    meta: data.meta,
    version: data.version,
  })
  return mapModule(res.data)
}

export async function deleteModule(moduleId: string): Promise<void> {
  await client.delete(`/page-config/modules/${moduleId}`)
}

export async function reorderModules(pageKey: string, items: Array<{ moduleKey: string; sortOrder: number }>): Promise<ModuleListResult> {
  const res = await client.put('/page-config/modules/reorder', {
    page_key: pageKey,
    items: items.map(i => ({ module_key: i.moduleKey, sort_order: i.sortOrder })),
  })
  return {
    pageKey: res.data.page_key,
    modules: (res.data.modules || []).map(mapModule),
  }
}

// ---- 视图状态接口 ----

export async function listStates(pageKey: string = 'rules_engine'): Promise<StateBatchResult> {
  const res = await client.get('/page-config/state', { params: { page_key: pageKey } })
  return {
    pageKey: res.data.page_key,
    states: (res.data.states || []).map(mapState),
  }
}

export async function getState(moduleKey: string, pageKey: string = 'rules_engine'): Promise<ViewState | null> {
  try {
    const res = await client.get(`/page-config/state/${moduleKey}`, { params: { page_key: pageKey } })
    return mapState(res.data)
  } catch (e: any) {
    if (e?.response?.status === 404) return null
    throw e
  }
}

export async function putState(moduleKey: string, data: {
  stateData: Record<string, unknown>
  version: number
  changeType?: string
}, pageKey: string = 'rules_engine'): Promise<ViewState> {
  const res = await client.put(`/page-config/state/${moduleKey}`, {
    state_data: data.stateData,
    version: data.version,
    change_type: data.changeType ?? 'explicit',
  }, { params: { page_key: pageKey } })
  return mapState(res.data)
}

export async function patchState(moduleKey: string, data: {
  stateData: Record<string, unknown>
  version: number
  changeType?: string
}, pageKey: string = 'rules_engine'): Promise<ViewState> {
  const res = await client.patch(`/page-config/state/${moduleKey}`, {
    state_data: data.stateData,
    version: data.version,
    change_type: data.changeType ?? 'explicit',
  }, { params: { page_key: pageKey } })
  return mapState(res.data)
}

export async function deleteState(moduleKey: string, pageKey: string = 'rules_engine'): Promise<void> {
  await client.delete(`/page-config/state/${moduleKey}`, { params: { page_key: pageKey } })
}

// ---- 表单草稿接口 ----

export async function getDraft(moduleKey: string, params: {
  draftType: string
  targetId?: string
  pageKey?: string
}): Promise<FormDraft | null> {
  try {
    const res = await client.get(`/page-config/drafts/${moduleKey}`, { params: {
      page_key: params.pageKey ?? 'rules_engine',
      draft_type: params.draftType,
      target_id: params.targetId,
    }})
    return mapDraft(res.data)
  } catch (e: any) {
    if (e?.response?.status === 404) return null
    throw e
  }
}

export async function upsertDraft(moduleKey: string, data: {
  pageKey: string
  draftType: string
  targetId?: string
  draftData: Record<string, unknown>
  version: number
}): Promise<FormDraft> {
  const res = await client.put(`/page-config/drafts/${moduleKey}`, {
    page_key: data.pageKey,
    module_key: moduleKey,
    draft_type: data.draftType,
    target_id: data.targetId,
    draft_data: data.draftData,
    version: data.version,
  })
  return mapDraft(res.data)
}

export async function deleteDraft(moduleKey: string, params: {
  draftType: string
  targetId?: string
  pageKey?: string
}): Promise<void> {
  await client.delete(`/page-config/drafts/${moduleKey}`, { params: {
    page_key: params.pageKey ?? 'rules_engine',
    draft_type: params.draftType,
    target_id: params.targetId,
  }})
}

// ---- 工具：从 409 错误中提取冲突信息 ----

export function extractConflictError(error: any): VersionConflictError | null {
  if (error?.response?.status === 409) {
    const detail = error.response.data?.detail
    if (detail?.code === 'VERSION_CONFLICT') {
      return {
        code: 'VERSION_CONFLICT',
        message: detail.message,
        currentVersion: detail.current_version,
        yourVersion: detail.your_version,
      }
    }
  }
  return null
}
