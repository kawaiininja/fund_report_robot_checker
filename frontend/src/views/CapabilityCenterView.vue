<script setup lang="ts">
/**
 * 能力中心
 * 承接自系统管理迁移的「我的能力圈」与「审文SKILLS」两个模块，功能与权限配置不变。
 * 「文字审核」模块自规则引擎页整体迁入（通道 C 配置，对接 /api/text-audit-config）。
 */
import { ref, onMounted, watch, computed } from 'vue'
import { inject } from 'vue'
import { useRoute } from 'vue-router'
import { getActivePinia } from 'pinia'
import { useAppStore } from '@/stores/app'
import { getSystemConfig, updateSystemConfig } from '@/api/admin'
import {
  listSkills, listVersions, importSkillMarkdown, exportSkill, listRuns,
  type ChannelLSkill, type ChannelLRun,
} from '@/api/channelL'
import {
  listTextAuditRules, createTextAuditRule, updateTextAuditRule, deleteTextAuditRule,
  batchImportBannedWords,
  listTextAuditPromptSegments, createTextAuditPromptSegment,
  updateTextAuditPromptSegment, deleteTextAuditPromptSegment,
  listTextAuditExecParams, updateTextAuditExecParams, deleteTextAuditExecParam,
  previewTextAuditPrompt,
  type TextAuditRule, type TextAuditPromptSegment, type TextAuditExecParam,
  type TextAuditPromptPreview,
} from '@/api/textAuditConfig'
import { usePageConfig } from '@/composables/usePageConfig'
import { debounce } from '@/utils/debounce'
import MemoryPanel from './capability-center/MemoryPanel.vue'
import { listMemories } from '@/api/memory'

const toast: any = inject('toast')
const route = useRoute()
const activeTab = ref('channels')

const { isHydrating, loadPageStates, bindStateToConfig } = usePageConfig('capability_center')

// 审核通道开关
const channelU = ref(true)
const channelB = ref(true)
const channelC = ref(true)
const channelL = ref(false)
// 通道 L 按需触发子开关（独立于自动管线；缺省开启，仅显式 'false' 关闭）
const channelLOndemand = ref(true)
const channelLoading = ref(false)

// 审文SKILLS（通道 L 技能治理，最小化 UI）
const skills = ref<ChannelLSkill[]>([])
const skillsLoading = ref(false)
const skillStatusFilter = ref('')
const skillVersionNumbers = ref<Record<string, number>>({})
const importMarkdown = ref('')
const importLoading = ref(false)
const runReportId = ref('')
const runs = ref<ChannelLRun[]>([])
const runsLoading = ref(false)

async function loadChannelConfig() {
  channelLoading.value = true
  try {
    const data = await getSystemConfig()
    const map = Object.fromEntries(
      ((data.items as { key: string; value: string }[]) || []).map((i) => [i.key, i.value]),
    )
    channelU.value = (map.audit_channel_u_enabled || '').trim().toLowerCase() !== 'false'
    channelB.value = (map.audit_channel_b_enabled || '').trim().toLowerCase() !== 'false'
    channelC.value = (map.audit_channel_c_enabled || '').trim().toLowerCase() !== 'false'
    channelL.value = (map.audit_channel_l_enabled || '').trim().toLowerCase() === 'true'
    channelLOndemand.value = (map.audit_channel_l_ondemand_enabled || '').trim().toLowerCase() !== 'false'
  } catch (e) {
    console.error('加载审核通道配置失败', e)
  } finally {
    channelLoading.value = false
  }
}

async function handleSaveChannels() {
  channelLoading.value = true
  try {
    await updateSystemConfig([
      { key: 'audit_channel_u_enabled', value: String(channelU.value), description: '审核通道U：UFA 底稿勾稽（仅 DOCX）' },
      { key: 'audit_channel_b_enabled', value: String(channelB.value), description: '审核通道B：DB 数值验证' },
      { key: 'audit_channel_c_enabled', value: String(channelC.value), description: '审核通道C：文字 AI 审核' },
      { key: 'audit_channel_l_enabled', value: String(channelL.value), description: '审核通道L：LLM 并发复核（全局总闸；关闭时管线文字项只过原文闸门、不做 LLM 复核）' },
      { key: 'audit_channel_l_ondemand_enabled', value: String(channelLOndemand.value), description: '审核通道L：允许审文机器人按需触发（独立于自动管线开关）' },
    ])
    toast?.success?.('审核通道配置已保存，下次审核生效')
  } catch (e) {
    toast?.error?.('保存通道配置失败')
  } finally {
    channelLoading.value = false
  }
}

// ============ 文字审核模块（通道 C 配置，对接 /api/text-audit-config） ============
// 权限：rule_admin 及以上可写，其余角色只读（后端鉴权为最终防线）
// 测试环境无 pinia 实例时按只读处理
const appStore = getActivePinia() ? useAppStore() : null
const TEXT_AUDIT_ROLE_LEVEL: Record<string, number> = { admin: 4, rule_admin: 3, reviewer: 2, auditor: 1, fund_accountant: 1 }
const canEditTextAudit = computed(() => (TEXT_AUDIT_ROLE_LEVEL[appStore?.currentUser?.role ?? ''] ?? 0) >= 3)

// 「我的记忆」tab 角标：待确认数量（spec §5）
const memoryPendingCount = ref(0)
async function loadMemoryPendingCount() {
  try {
    const data = await listMemories('pending')
    memoryPendingCount.value = data.total
  } catch (e) {
    // 角标失败静默，不影响页面
  }
}

const TEXT_AUDIT_REPORT_TYPES = [
  { value: '', label: '全局默认' },
  { value: 'annual', label: '年报' },
  { value: 'semi', label: '半年报' },
  { value: 'quarterly', label: '季报' },
]
const TEXT_AUDIT_SUB_PANELS = [
  { key: 'dimensions', label: '审核维度' },
  { key: 'sections', label: '章节专项要求' },
  { key: 'bannedWords', label: '禁用词库' },
  { key: 'prompts', label: '提示词与参数' },
]
const TEXT_AUDIT_DIMENSION_LABELS: Record<string, string> = {
  disclosure_completeness: '法定披露完整性',
  text_compliance: '文字表述合规性',
  risk_disclosure: '风险提示充分性',
  format_norm: '格式规范性',
  semantic_consistency: '语义一致性',
}
const TEXT_AUDIT_SECTION_LABELS: Record<string, string> = {
  sec1: '重要提示章节',
  sec2: '基金简介章节',
  sec3: '主要财务指标/净值表现章节',
  sec4: '管理人报告章节',
  sec5: '投资组合报告章节',
  sec6: '开放式基金份额变动章节',
  sec7: '其他重要信息',
}
const TEXT_AUDIT_SEGMENT_LABELS: Record<string, string> = {
  role_instruction: '角色指令',
  cross_check_instruction: '交叉审核指令',
  dimension_extra: '维度附加说明',
}
const TEXT_AUDIT_SEGMENT_PLACEHOLDER_HINTS: Record<string, string> = {
  role_instruction: '该片段不允许使用占位符',
  cross_check_instruction: '可用占位符：{section_summaries}',
  dimension_extra: '可用占位符：{dimension_code}、{dimension_name}、{dimension_description}',
}
const TEXT_AUDIT_SEGMENT_MAX_CHARS = 4000
const TEXT_AUDIT_SEVERITIES = [
  { value: 'danger', label: '严重' },
  { value: 'warning', label: '警告' },
  { value: 'info', label: '提示' },
]
// 与后端 EXEC_PARAM_SPECS 对齐的范围约束
const TEXT_AUDIT_EXEC_PARAM_DEFS: { key: string; label: string; min: number; max: number | null; step: number; hint: string }[] = [
  { key: 'confidence_downgrade_threshold', label: '置信度降级阈值', min: 0, max: 1, step: 0.05, hint: '低于该置信度的问题自动降级，取值 (0, 1)' },
  { key: 'section_max_chars', label: '章节最大字符数', min: 1, max: null, step: 100, hint: '单章节送审文本截断上限' },
  { key: 'section_timeout_sec', label: '章节审核超时（秒）', min: 1, max: null, step: 10, hint: '必须大于 LLM 调用超时' },
  { key: 'llm_call_timeout_sec', label: 'LLM 调用超时（秒）', min: 1, max: null, step: 5, hint: '必须小于章节审核超时' },
  { key: 'section_max_retries', label: '章节最大重试次数', min: 0, max: null, step: 1, hint: 'LLM 调用失败后的重试上限' },
  { key: 'cross_check_max_sections', label: '交叉审核最大章节数', min: 1, max: null, step: 1, hint: '参与跨章节一致性审核的章节上限' },
  { key: 'cross_check_excerpt_chars', label: '交叉审核摘要字符数', min: 1, max: null, step: 50, hint: '交叉审核每章节摘要截断长度' },
]
// 与后端 get_builtin_snapshot().exec_params 一致的兜底默认值
const TEXT_AUDIT_BUILTIN_EXEC_PARAMS: Record<string, number> = {
  confidence_downgrade_threshold: 0.6,
  section_max_chars: 6000,
  section_timeout_sec: 120,
  llm_call_timeout_sec: 60,
  section_max_retries: 1,
  cross_check_max_sections: 10,
  cross_check_excerpt_chars: 500,
}

const textAuditReportType = ref('')
const textAuditSubPanel = ref('dimensions')
const textAuditRules = ref<TextAuditRule[]>([])
const textAuditSegments = ref<TextAuditPromptSegment[]>([])
const textAuditExecParams = ref<TextAuditExecParam[]>([])
const textAuditLoading = ref(false)
const textAuditError = ref('')

const textAuditReportTypeLabel = computed(() =>
  TEXT_AUDIT_REPORT_TYPES.find(t => t.value === textAuditReportType.value)?.label || '',
)
const textAuditDimensions = computed(() => textAuditRules.value.filter(r => r.ruleType === 'dimension'))
const textAuditSectionRules = computed(() => textAuditRules.value.filter(r => r.ruleType === 'section_requirement'))
const textAuditBannedWords = computed(() => textAuditRules.value.filter(r => r.ruleType === 'banned_word'))

async function loadTextAudit() {
  textAuditLoading.value = true
  textAuditError.value = ''
  try {
    const [rulesRes, segmentsRes, execRes] = await Promise.all([
      listTextAuditRules(textAuditReportType.value),
      listTextAuditPromptSegments(textAuditReportType.value),
      listTextAuditExecParams(textAuditReportType.value),
    ])
    textAuditRules.value = rulesRes.items
    textAuditSegments.value = segmentsRes.items
    textAuditExecParams.value = execRes.items
    syncTextAuditExecDraft()
  } catch (e: any) {
    textAuditError.value = e?.response?.data?.detail?.message || '加载文字审核配置失败，请稍后重试'
  } finally {
    textAuditLoading.value = false
  }
}

function handleTextAuditReportTypeChange(value: string) {
  if (textAuditReportType.value === value) return
  textAuditReportType.value = value
}

function handleTextAuditSubPanelChange(key: string) {
  textAuditSubPanel.value = key
}

// ---- 通用写操作：reason 弹窗（所有写接口必填非空 reason）+ 409 重载 ----
const showTextAuditReasonModal = ref(false)
const textAuditReason = ref('')
const textAuditReasonTitle = ref('')
const textAuditSubmitting = ref(false)
let textAuditPendingAction: (() => Promise<void>) | null = null

function openTextAuditReasonModal(title: string, action: () => Promise<void>) {
  textAuditReasonTitle.value = title
  textAuditReason.value = ''
  textAuditPendingAction = action
  showTextAuditReasonModal.value = true
}

async function handleTextAuditReasonConfirm() {
  if (!textAuditReason.value.trim() || !textAuditPendingAction) return
  textAuditSubmitting.value = true
  try {
    await textAuditPendingAction()
    showTextAuditReasonModal.value = false
    textAuditPendingAction = null
  } catch {
    // 具体错误已在 action 内 toast（409 会触发重新加载）
  } finally {
    textAuditSubmitting.value = false
  }
}

function handleTextAuditWriteError(e: any, fallback: string) {
  const detail = e?.response?.data?.detail
  // 仅乐观锁版本冲突走重载；DUPLICATE_CODE 等其余 409 与 400 一样展示后端 message
  if (e?.response?.status === 409 && detail?.code === 'VERSION_CONFLICT') {
    // 草稿 version 已过期，保留行内编辑态只会反复 409：退出编辑并加载最新配置
    textAuditEditingRuleId.value = ''
    textAuditEditingSegmentId.value = ''
    toast?.error?.('配置已被他人修改，已加载最新配置，请重新编辑后再保存')
    loadTextAudit()
    return
  }
  toast?.error?.(detail?.message || fallback)
}

// ---- 规则（维度 / 章节专项要求 / 禁用词）编辑 ----
const textAuditEditingRuleId = ref('')
const textAuditRuleDraft = ref({
  name: '',
  content: '',
  defaultSeverity: 'warning',
  enabled: true,
  sortOrder: 0,
  version: 0,
})

function openTextAuditRuleEdit(row: TextAuditRule) {
  textAuditEditingRuleId.value = row.id
  textAuditRuleDraft.value = {
    name: row.name,
    content: row.content,
    defaultSeverity: row.defaultSeverity,
    enabled: row.enabled,
    sortOrder: row.sortOrder,
    version: row.version,
  }
}

function cancelTextAuditRuleEdit() {
  textAuditEditingRuleId.value = ''
}

function handleTextAuditRuleSave(row: TextAuditRule) {
  openTextAuditReasonModal(`保存修改 — ${row.name}`, async () => {
    try {
      await updateTextAuditRule(row.id, {
        name: textAuditRuleDraft.value.name,
        content: textAuditRuleDraft.value.content,
        defaultSeverity: textAuditRuleDraft.value.defaultSeverity,
        enabled: textAuditRuleDraft.value.enabled,
        sortOrder: textAuditRuleDraft.value.sortOrder,
        expectedVersion: textAuditRuleDraft.value.version,
        reason: textAuditReason.value.trim(),
      })
      toast?.success?.('已保存')
      textAuditEditingRuleId.value = ''
      await loadTextAudit()
    } catch (e) {
      handleTextAuditWriteError(e, '保存失败')
      throw e
    }
  })
}

function handleTextAuditRuleOverride(row: TextAuditRule) {
  openTextAuditReasonModal(`覆盖全局配置 — ${row.name}`, async () => {
    try {
      await createTextAuditRule({
        ruleType: row.ruleType,
        code: row.code,
        name: row.name,
        content: row.content,
        defaultSeverity: row.defaultSeverity,
        reportType: textAuditReportType.value,
        enabled: row.enabled,
        sortOrder: row.sortOrder,
        reason: textAuditReason.value.trim(),
      })
      toast?.success?.('已创建当前报告类型的覆盖配置，可直接编辑')
      await loadTextAudit()
    } catch (e) {
      handleTextAuditWriteError(e, '覆盖失败')
      throw e
    }
  })
}

function handleTextAuditRuleRestore(row: TextAuditRule) {
  openTextAuditReasonModal(`恢复继承全局配置 — ${row.name}`, async () => {
    try {
      await deleteTextAuditRule(row.id, textAuditReason.value.trim())
      toast?.success?.('已恢复继承全局配置')
      await loadTextAudit()
    } catch (e) {
      handleTextAuditWriteError(e, '恢复继承失败')
      throw e
    }
  })
}

// ---- 禁用词：单个新增 / 批量导入 ----
const newBannedWord = ref({ word: '', content: '', defaultSeverity: 'warning' })

function handleAddBannedWord() {
  const word = newBannedWord.value.word.trim()
  if (!word) return
  openTextAuditReasonModal(`新增禁用词 — ${word}`, async () => {
    try {
      await createTextAuditRule({
        ruleType: 'banned_word',
        code: word,
        name: word,
        content: newBannedWord.value.content.trim() || '人工添加禁用词',
        defaultSeverity: newBannedWord.value.defaultSeverity,
        reportType: textAuditReportType.value,
        enabled: true,
        sortOrder: 0,
        reason: textAuditReason.value.trim(),
      })
      toast?.success?.('禁用词已添加')
      newBannedWord.value = { word: '', content: '', defaultSeverity: 'warning' }
      await loadTextAudit()
    } catch (e) {
      handleTextAuditWriteError(e, '添加禁用词失败')
      throw e
    }
  })
}

const bannedWordImportText = ref('')

function handleBannedWordBatchImport() {
  if (!bannedWordImportText.value.trim()) return
  openTextAuditReasonModal('批量导入禁用词', async () => {
    try {
      const result = await batchImportBannedWords({
        text: bannedWordImportText.value,
        reportType: textAuditReportType.value,
        reason: textAuditReason.value.trim(),
      })
      toast?.success?.(`导入完成：新建 ${result.created.length} 个，跳过已存在 ${result.skipped.length} 个`)
      bannedWordImportText.value = ''
      await loadTextAudit()
    } catch (e) {
      handleTextAuditWriteError(e, '批量导入失败')
      throw e
    }
  })
}

// ---- Prompt 片段编辑 ----
const textAuditEditingSegmentId = ref('')
const textAuditSegmentDraft = ref({ templateText: '', enabled: true, version: 0 })

// 类型作用域下，全局片段行是否已被同 key 的类型行覆盖
function textAuditSegmentOverridden(seg: TextAuditPromptSegment): boolean {
  if (textAuditReportType.value === '' || seg.reportType !== '') return false
  return textAuditSegments.value.some(s =>
    s.reportType === textAuditReportType.value &&
    s.segmentKey === seg.segmentKey &&
    s.dimensionCode === seg.dimensionCode,
  )
}

function openTextAuditSegmentEdit(seg: TextAuditPromptSegment) {
  textAuditEditingSegmentId.value = seg.id
  textAuditSegmentDraft.value = {
    templateText: seg.templateText,
    enabled: seg.enabled,
    version: seg.version,
  }
}

function cancelTextAuditSegmentEdit() {
  textAuditEditingSegmentId.value = ''
}

function handleTextAuditSegmentSave(seg: TextAuditPromptSegment) {
  const label = TEXT_AUDIT_SEGMENT_LABELS[seg.segmentKey] || seg.segmentKey
  openTextAuditReasonModal(`保存片段 — ${label}`, async () => {
    try {
      await updateTextAuditPromptSegment(seg.id, {
        templateText: textAuditSegmentDraft.value.templateText,
        enabled: textAuditSegmentDraft.value.enabled,
        expectedVersion: textAuditSegmentDraft.value.version,
        reason: textAuditReason.value.trim(),
      })
      toast?.success?.('片段已保存')
      textAuditEditingSegmentId.value = ''
      await loadTextAudit()
      loadTextAuditPreview()
    } catch (e) {
      handleTextAuditWriteError(e, '保存片段失败')
      throw e
    }
  })
}

function handleTextAuditSegmentOverride(seg: TextAuditPromptSegment) {
  openTextAuditReasonModal('覆盖全局片段', async () => {
    try {
      await createTextAuditPromptSegment({
        segmentKey: seg.segmentKey,
        dimensionCode: seg.dimensionCode,
        templateText: seg.templateText,
        reportType: textAuditReportType.value,
        enabled: seg.enabled,
        reason: textAuditReason.value.trim(),
      })
      toast?.success?.('已创建当前报告类型的覆盖片段，可直接编辑')
      await loadTextAudit()
    } catch (e) {
      handleTextAuditWriteError(e, '覆盖失败')
      throw e
    }
  })
}

function handleTextAuditSegmentRestore(seg: TextAuditPromptSegment) {
  openTextAuditReasonModal('恢复继承全局片段', async () => {
    try {
      await deleteTextAuditPromptSegment(seg.id, textAuditReason.value.trim())
      toast?.success?.('已恢复继承全局片段')
      await loadTextAudit()
      loadTextAuditPreview()
    } catch (e) {
      handleTextAuditWriteError(e, '恢复继承失败')
      throw e
    }
  })
}

// ---- 执行参数 ----
const textAuditExecDraft = ref<Record<string, number>>({ ...TEXT_AUDIT_BUILTIN_EXEC_PARAMS })

// 生效值：类型行 → 全局行 → 内置默认
function textAuditExecEffective(key: string): { value: number; source: 'type' | 'global' | 'builtin' } {
  if (textAuditReportType.value !== '') {
    const typeRow = textAuditExecParams.value.find(p => p.key === key && p.reportType === textAuditReportType.value)
    if (typeRow) return { value: Number(typeRow.value), source: 'type' }
  }
  const globalRow = textAuditExecParams.value.find(p => p.key === key && p.reportType === '')
  if (globalRow) return { value: Number(globalRow.value), source: 'global' }
  return { value: TEXT_AUDIT_BUILTIN_EXEC_PARAMS[key], source: 'builtin' }
}

function syncTextAuditExecDraft() {
  const next: Record<string, number> = {}
  for (const def of TEXT_AUDIT_EXEC_PARAM_DEFS) {
    next[def.key] = textAuditExecEffective(def.key).value
  }
  textAuditExecDraft.value = next
}

function textAuditExecDirty(key: string): boolean {
  return textAuditExecDraft.value[key] !== textAuditExecEffective(key).value
}

const textAuditExecAnyDirty = computed(() =>
  TEXT_AUDIT_EXEC_PARAM_DEFS.some(def => textAuditExecDirty(def.key)),
)

function handleTextAuditExecSave() {
  const dirtyDefs = TEXT_AUDIT_EXEC_PARAM_DEFS.filter(def => textAuditExecDirty(def.key))
  if (dirtyDefs.length === 0) return
  // v-model.number 空值会得到 ''，直接提交会被后端 422：保存前阻断并指出具体参数
  const invalidDef = dirtyDefs.find(def => {
    const v = textAuditExecDraft.value[def.key]
    return typeof v !== 'number' || !Number.isFinite(v)
  })
  if (invalidDef) {
    toast?.error?.(`参数「${invalidDef.label}」（${invalidDef.key}）的值无效，请输入数字`)
    return
  }
  const updates = dirtyDefs
    .map(def => {
      // upsert：目标作用域已有行则带乐观锁版本，无行则创建
      const scopeRow = textAuditExecParams.value.find(
        p => p.key === def.key && p.reportType === textAuditReportType.value,
      )
      const item: { key: string; value: number; expectedVersion?: number } = {
        key: def.key,
        value: textAuditExecDraft.value[def.key],
      }
      if (scopeRow) item.expectedVersion = scopeRow.version
      return item
    })
  openTextAuditReasonModal('保存执行参数', async () => {
    try {
      await updateTextAuditExecParams({
        updates,
        reportType: textAuditReportType.value,
        reason: textAuditReason.value.trim(),
      })
      toast?.success?.('执行参数已保存')
      await loadTextAudit()
    } catch (e) {
      handleTextAuditWriteError(e, '保存执行参数失败')
      throw e
    }
  })
}

function handleTextAuditExecRestore(key: string) {
  openTextAuditReasonModal(`恢复继承 — ${key}`, async () => {
    try {
      await deleteTextAuditExecParam(key, textAuditReportType.value, textAuditReason.value.trim())
      toast?.success?.('已恢复继承全局/内置值')
      await loadTextAudit()
    } catch (e) {
      handleTextAuditWriteError(e, '恢复继承失败')
      throw e
    }
  })
}

// ---- Prompt 预览（仅反映已保存配置，500ms 防抖；章节标题/正文为后端占位常量） ----
const textAuditPreviewSection = ref('sec1')
const textAuditPreview = ref<TextAuditPromptPreview | null>(null)
const textAuditPreviewLoading = ref(false)

const loadTextAuditPreview = debounce(async () => {
  if (activeTab.value !== 'textAudit') return
  textAuditPreviewLoading.value = true
  try {
    textAuditPreview.value = await previewTextAuditPrompt(textAuditReportType.value, textAuditPreviewSection.value)
  } catch (e) {
    console.warn('加载 prompt 预览失败', e)
    textAuditPreview.value = null
  } finally {
    textAuditPreviewLoading.value = false
  }
}, 500)

watch(textAuditReportType, () => {
  if (isHydrating.value || activeTab.value !== 'textAudit') return
  loadTextAudit()
})

watch([textAuditReportType, textAuditPreviewSection], () => {
  if (isHydrating.value) return
  if (activeTab.value === 'textAudit' && textAuditSubPanel.value === 'prompts') {
    loadTextAuditPreview()
  }
})

watch(textAuditSubPanel, key => {
  if (isHydrating.value) return
  if (activeTab.value === 'textAudit' && key === 'prompts') {
    loadTextAuditPreview()
  }
})

// 文字审核视图状态持久化（reportType / activeSubPanel，pageKey=capability_center）
const saveTextAuditState = bindStateToConfig('textAudit', {
  reportType: textAuditReportType,
  activeSubPanel: textAuditSubPanel
}, {
  immediateKeys: ['reportType', 'activeSubPanel']
})

// ---- 审文SKILLS（通道 L） ----

function extractErrorMessage(e: any, fallback: string): string {
  const detail = e?.response?.data?.detail
  return (detail && typeof detail === 'object' ? detail.message : detail) || fallback
}

async function loadChannelLSkills() {
  skillsLoading.value = true
  try {
    const res = await listSkills(skillStatusFilter.value || undefined)
    skills.value = res.items
    // 技能列表只带 published_version_id；按需查版本表解析版本号（管理页数据量小，可接受）
    skillVersionNumbers.value = {}
    await Promise.all(
      res.items
        .filter((s) => s.publishedVersionId)
        .map(async (s) => {
          try {
            const versions = await listVersions(s.skillId)
            const published = versions.find((v) => v.versionId === s.publishedVersionId)
            if (published) skillVersionNumbers.value[s.skillId] = published.version
          } catch {
            // 版本号解析失败时该列显示 —，不影响技能列表主流程
          }
        }),
    )
  } catch (e: any) {
    toast?.error?.(extractErrorMessage(e, '加载技能列表失败'))
  } finally {
    skillsLoading.value = false
  }
}

async function handleImportSkill() {
  if (!importMarkdown.value.trim()) {
    toast?.error?.('请粘贴技能 Markdown 内容')
    return
  }
  importLoading.value = true
  try {
    const skill = await importSkillMarkdown(importMarkdown.value)
    toast?.success?.(`技能「${skill.name}」导入成功`)
    importMarkdown.value = ''
    await loadChannelLSkills()
  } catch (e: any) {
    toast?.error?.(extractErrorMessage(e, '导入失败'))
  } finally {
    importLoading.value = false
  }
}

async function handleExportSkill(skill: ChannelLSkill) {
  try {
    const markdown = await exportSkill(skill.skillId)
    const blob = new Blob([markdown], { type: 'text/markdown;charset=utf-8' })
    const url = URL.createObjectURL(blob)
    const a = document.createElement('a')
    a.href = url
    a.download = `${skill.slug || skill.skillId}.md`
    a.click()
    // 延迟回收：同步 revoke 在旧版 Firefox 可能中断下载
    setTimeout(() => URL.revokeObjectURL(url), 0)
  } catch (e: any) {
    toast?.error?.(extractErrorMessage(e, '导出失败'))
  }
}

async function handleListRuns() {
  runsLoading.value = true
  try {
    runs.value = await listRuns(runReportId.value.trim() || undefined)
  } catch (e: any) {
    toast?.error?.(extractErrorMessage(e, '加载运行列表失败'))
  } finally {
    runsLoading.value = false
  }
}

function formatTime(iso: string | null): string {
  return iso ? new Date(iso).toLocaleString('zh-CN') : '—'
}

function skillStatusClass(status: string): string {
  if (status === 'published') return 'tag tag-success'
  if (status === 'archived') return 'tag tag-skip'
  return 'tag tag-info'
}

function runStatusClass(status: string): string {
  if (status === 'succeeded') return 'tag tag-success'
  if (status === 'failed' || status === 'cancelled') return 'tag tag-skip'
  return 'tag tag-info'
}

function formatProgress(progress: Record<string, unknown> | null): string {
  if (!progress) return '—'
  const { done, total } = progress
  if (typeof done === 'number' && typeof total === 'number') return `${done}/${total}`
  return '—'
}

const VALID_TABS = ['channels', 'textAudit', 'skills', 'memory']

onMounted(async () => {
  // 先恢复文字审核视图状态，再按 ?tab= 深链或默认 tab 触发加载
  await loadPageStates({ textAudit: saveTextAuditState })
  loadMemoryPendingCount()
  const queryTab = route?.query?.tab
  if (typeof queryTab === 'string' && VALID_TABS.includes(queryTab)) {
    // 赋新值会触发下方 watch(activeTab)，由各分支完成加载
    activeTab.value = queryTab
  }
  // 默认 tab 未发生变化时 watch 不触发，需主动加载
  if (activeTab.value === 'channels') loadChannelConfig()
})

watch(activeTab, (tab) => {
  if (tab === 'channels') loadChannelConfig()
  if (tab === 'textAudit') {
    loadTextAudit()
    // 直达 textAudit（或视图状态恢复）且子面板为提示词时，补齐首次预览
    if (textAuditSubPanel.value === 'prompts' && !textAuditPreview.value) {
      loadTextAuditPreview()
    }
  }
  if (tab === 'skills') loadChannelLSkills()
})
</script>

<template>
  <div class="admin-page">
    <div class="tab-bar" style="margin-bottom: 20px;">
      <span class="tab-item" :class="{ active: activeTab === 'channels' }" @click="activeTab = 'channels'">🚦 我的能力圈</span>
      <span class="tab-item" :class="{ active: activeTab === 'textAudit' }" @click="activeTab = 'textAudit'">✍️ 文字审核</span>
      <span class="tab-item" :class="{ active: activeTab === 'skills' }" @click="activeTab = 'skills'">🤖 审文SKILLS</span>
      <span class="tab-item" :class="{ active: activeTab === 'memory' }" @click="activeTab = 'memory'">🧠 我的记忆{{ memoryPendingCount ? ` (${memoryPendingCount})` : '' }}</span>
    </div>

    <!-- 我的能力圈 -->
    <div v-if="activeTab === 'channels'" class="card">
      <div class="card-header">
        <span class="card-title">我的能力圈</span>
      </div>
      <div class="form-container" style="padding: 20px;">
        <div class="form-group" style="max-width: 560px;">
          <label style="display: flex; align-items: center; gap: 8px;">
            <input type="checkbox" v-model="channelU"> 通道 U · UFA 底稿勾稽
          </label>
          <div style="font-size: 12px; color: var(--text-sub); margin-top: 4px;">仅 DOCX；提取 UFA 底稿并做确定性数值勾稽，不依赖 LLM。</div>
        </div>
        <div class="form-group" style="max-width: 560px; margin-top: 16px;">
          <label style="display: flex; align-items: center; gap: 8px;">
            <input type="checkbox" v-model="channelB"> 通道 B · DB 数值验证
          </label>
          <div style="font-size: 12px; color: var(--text-sub); margin-top: 4px;">提取数据与库内数据比对，不依赖 LLM。</div>
        </div>
        <div class="form-group" style="max-width: 560px; margin-top: 16px;">
          <label style="display: flex; align-items: center; gap: 8px;">
            <input type="checkbox" v-model="channelC"> 通道 C · 文字 AI 审核
          </label>
          <div style="font-size: 12px; color: var(--text-sub); margin-top: 4px;">LLM 逐章节审查文字表述；未配置 LLM_API_KEY 时自动跳过。</div>
        </div>
        <div class="form-group" style="max-width: 560px; margin-top: 16px;">
          <label style="display: flex; align-items: center; gap: 8px;">
            <input type="checkbox" v-model="channelL"> 通道 L · LLM 并发复核（默认关闭；开启后仍需请求 llm_review=true）
          </label>
          <div style="font-size: 12px; color: var(--text-sub); margin-top: 4px;">对已发现问题做 LLM 二次复核（并发 ≤5、超时 5 分钟）。全局总闸：关闭时管线文字项只过原文闸门、不做 LLM 复核。</div>
          <label style="display: flex; align-items: center; gap: 8px; margin-top: 8px; padding-left: 24px;">
            <input type="checkbox" v-model="channelLOndemand"> 允许审文机器人按需触发通道 L（独立于自动管线开关）
          </label>
          <div style="font-size: 12px; color: var(--text-sub); margin-top: 4px; padding-left: 24px;">
            按需触发须独立运行 <code>channel-l-worker</code>，否则任务会长期排队、无法执行。
            本地开发（方式 A）：<code>cd backend &amp;&amp; python -m app.workers.channel_l_worker</code>（详见 AGENTS.md Quick Reference）。
          </div>
        </div>
        <div style="margin-top: 16px;">
          <button class="btn btn-primary" :disabled="channelLoading" @click="handleSaveChannels">{{ channelLoading ? '保存中...' : '保存' }}</button>
        </div>
        <div style="font-size: 12px; color: var(--text-sub); margin-top: 8px;">开关保存后对下一次审核生效（批量管线与手动触发均受控）；进行中的任务不受影响。</div>
      </div>
    </div>

    <!-- 文字审核（通道 C 配置） -->
    <div v-if="activeTab === 'textAudit'" class="card">
      <div class="card-header rules-header">
        <span class="card-title">文字审核配置（通道 C）</span>
        <div class="rules-toolbar">
          <div class="rules-toolbar-left">
            <span
              v-for="rt in TEXT_AUDIT_REPORT_TYPES"
              :key="rt.value || 'global'"
              class="sub-cat-chip"
              :class="{ active: textAuditReportType === rt.value }"
              @click="handleTextAuditReportTypeChange(rt.value)"
            >{{ rt.label }}</span>
          </div>
          <div class="rules-toolbar-right">
            <span v-if="!canEditTextAudit" class="text-audit-readonly-hint">只读模式（rule_admin 及以上可编辑）</span>
            <span v-else-if="textAuditReportType !== ''" class="text-audit-scope-hint">当前为「{{ textAuditReportTypeLabel }}」覆盖作用域</span>
          </div>
        </div>
      </div>

      <!-- 子面板切换 -->
      <div class="filter-bar text-audit-subbar">
        <span
          v-for="p in TEXT_AUDIT_SUB_PANELS"
          :key="p.key"
          class="sub-cat-chip"
          :class="{ active: textAuditSubPanel === p.key }"
          @click="handleTextAuditSubPanelChange(p.key)"
        >{{ p.label }}</span>
      </div>

      <!-- 加载态 -->
      <div v-if="textAuditLoading" style="text-align: center; padding: 40px; color: var(--text-sub);">
        <div class="rules-spinner"></div>
        <div style="margin-top: 12px;">加载中...</div>
      </div>

      <!-- 错误态 -->
      <div v-else-if="textAuditError" style="text-align: center; padding: 40px; color: var(--text-sub);">
        <div style="font-size: 32px; margin-bottom: 8px;">⚠️</div>
        <div style="margin-bottom: 12px;">{{ textAuditError }}</div>
        <button class="btn btn-sm btn-primary" @click="loadTextAudit">重新加载</button>
      </div>

      <template v-else>
        <!-- ============ 审核维度 ============ -->
        <div v-if="textAuditSubPanel === 'dimensions'" class="table-container ext-table-container">
          <table class="ext-table">
            <thead>
              <tr>
                <th style="width: 150px;">维度</th>
                <th style="width: 160px;">名称</th>
                <th>审核内容描述</th>
                <th style="width: 90px;">默认级别</th>
                <th style="width: 60px;">排序</th>
                <th style="width: 70px;">状态</th>
                <th v-if="canEditTextAudit" style="width: 170px;">操作</th>
              </tr>
            </thead>
            <tbody>
              <tr v-if="textAuditDimensions.length === 0">
                <td :colspan="canEditTextAudit ? 7 : 6" style="text-align: center; color: var(--text-sub); padding: 24px;">暂无维度配置</td>
              </tr>
              <tr
                v-for="row in textAuditDimensions"
                :key="row.id"
                :class="{ 'text-audit-inherited': row.inherited, 'text-audit-overridden': row.inherited && row.effective === false }"
              >
                <td>
                  <span class="mono">{{ TEXT_AUDIT_DIMENSION_LABELS[row.code] || row.code }}</span>
                  <div v-if="row.inherited" class="text-audit-scope-tag">{{ row.effective === false ? '已被覆盖' : '继承自全局' }}</div>
                </td>
                <template v-if="textAuditEditingRuleId === row.id">
                  <td><input v-model="textAuditRuleDraft.name" class="form-input" /></td>
                  <td><textarea v-model="textAuditRuleDraft.content" class="form-textarea" rows="2"></textarea></td>
                  <td>
                    <select v-model="textAuditRuleDraft.defaultSeverity" class="form-select">
                      <option v-for="s in TEXT_AUDIT_SEVERITIES" :key="s.value" :value="s.value">{{ s.label }}</option>
                    </select>
                  </td>
                  <td><input v-model.number="textAuditRuleDraft.sortOrder" type="number" class="form-input text-audit-num-input" /></td>
                  <td><label class="text-audit-enabled-check"><input type="checkbox" v-model="textAuditRuleDraft.enabled" /> 启用</label></td>
                  <td v-if="canEditTextAudit">
                    <div class="action-btns">
                      <button class="btn btn-sm btn-primary" @click="handleTextAuditRuleSave(row)">保存</button>
                      <button class="btn btn-sm" @click="cancelTextAuditRuleEdit">取消</button>
                    </div>
                  </td>
                </template>
                <template v-else>
                  <td><span :title="row.name">{{ row.name }}</span></td>
                  <td><span class="ext-keyword-cell" :title="row.content">{{ row.content || '—' }}</span></td>
                  <td>
                    <span class="tag" :class="'tag-' + row.defaultSeverity">{{ row.defaultSeverity === 'danger' ? '严重' : row.defaultSeverity === 'warning' ? '警告' : '提示' }}</span>
                  </td>
                  <td><span class="mono">{{ row.sortOrder }}</span></td>
                  <td>
                    <span :class="row.enabled ? 'tag tag-success' : 'tag tag-skip'">{{ row.enabled ? '启用' : '停用' }}</span>
                  </td>
                  <td v-if="canEditTextAudit">
                    <div class="action-btns">
                      <template v-if="row.inherited">
                        <button v-if="row.effective !== false" class="btn btn-sm" @click="handleTextAuditRuleOverride(row)">覆盖</button>
                      </template>
                      <template v-else>
                        <button class="btn btn-sm" @click="openTextAuditRuleEdit(row)">编辑</button>
                        <button v-if="row.reportType !== ''" class="btn btn-sm btn-danger-text" @click="handleTextAuditRuleRestore(row)">恢复继承</button>
                      </template>
                    </div>
                  </td>
                </template>
              </tr>
            </tbody>
          </table>
        </div>

        <!-- ============ 章节专项要求 ============ -->
        <div v-if="textAuditSubPanel === 'sections'" class="table-container ext-table-container">
          <table class="ext-table">
            <thead>
              <tr>
                <th style="width: 220px;">章节</th>
                <th style="width: 160px;">名称</th>
                <th>专项要求</th>
                <th style="width: 70px;">状态</th>
                <th v-if="canEditTextAudit" style="width: 170px;">操作</th>
              </tr>
            </thead>
            <tbody>
              <tr v-if="textAuditSectionRules.length === 0">
                <td :colspan="canEditTextAudit ? 5 : 4" style="text-align: center; color: var(--text-sub); padding: 24px;">暂无章节专项要求</td>
              </tr>
              <tr
                v-for="row in textAuditSectionRules"
                :key="row.id"
                :class="{ 'text-audit-inherited': row.inherited, 'text-audit-overridden': row.inherited && row.effective === false }"
              >
                <td>
                  <span class="tag tag-primary">{{ row.code }}</span>
                  <span style="margin-left: 6px;">{{ TEXT_AUDIT_SECTION_LABELS[row.code] || '' }}</span>
                  <div v-if="row.inherited" class="text-audit-scope-tag">{{ row.effective === false ? '已被覆盖' : '继承自全局' }}</div>
                </td>
                <template v-if="textAuditEditingRuleId === row.id">
                  <td><input v-model="textAuditRuleDraft.name" class="form-input" /></td>
                  <td><textarea v-model="textAuditRuleDraft.content" class="form-textarea" rows="2"></textarea></td>
                  <td><label class="text-audit-enabled-check"><input type="checkbox" v-model="textAuditRuleDraft.enabled" /> 启用</label></td>
                  <td v-if="canEditTextAudit">
                    <div class="action-btns">
                      <button class="btn btn-sm btn-primary" @click="handleTextAuditRuleSave(row)">保存</button>
                      <button class="btn btn-sm" @click="cancelTextAuditRuleEdit">取消</button>
                    </div>
                  </td>
                </template>
                <template v-else>
                  <td><span :title="row.name">{{ row.name }}</span></td>
                  <td><span class="ext-keyword-cell" :title="row.content">{{ row.content || '—' }}</span></td>
                  <td>
                    <span :class="row.enabled ? 'tag tag-success' : 'tag tag-skip'">{{ row.enabled ? '启用' : '停用' }}</span>
                  </td>
                  <td v-if="canEditTextAudit">
                    <div class="action-btns">
                      <template v-if="row.inherited">
                        <button v-if="row.effective !== false" class="btn btn-sm" @click="handleTextAuditRuleOverride(row)">覆盖</button>
                      </template>
                      <template v-else>
                        <button class="btn btn-sm" @click="openTextAuditRuleEdit(row)">编辑</button>
                        <button v-if="row.reportType !== ''" class="btn btn-sm btn-danger-text" @click="handleTextAuditRuleRestore(row)">恢复继承</button>
                      </template>
                    </div>
                  </td>
                </template>
              </tr>
            </tbody>
          </table>
        </div>

        <!-- ============ 禁用词库 ============ -->
        <div v-if="textAuditSubPanel === 'bannedWords'">
          <div v-if="canEditTextAudit" class="text-audit-banned-forms">
            <div class="text-audit-banned-add">
              <input v-model="newBannedWord.word" class="form-input" placeholder="禁用词" style="width: 140px;" @keydown.enter="handleAddBannedWord" />
              <input v-model="newBannedWord.content" class="form-input" placeholder="禁用理由" style="flex: 1;" @keydown.enter="handleAddBannedWord" />
              <select v-model="newBannedWord.defaultSeverity" class="form-select">
                <option v-for="s in TEXT_AUDIT_SEVERITIES" :key="s.value" :value="s.value">{{ s.label }}</option>
              </select>
              <button class="btn btn-sm btn-primary" :disabled="!newBannedWord.word.trim()" @click="handleAddBannedWord">＋ 添加</button>
            </div>
            <div class="text-audit-banned-import">
              <textarea
                v-model="bannedWordImportText"
                class="form-textarea"
                rows="3"
                placeholder="批量导入：粘贴禁用词，以换行/逗号/顿号/分号分隔（单次最多 200 个，重复自动跳过）"
              ></textarea>
              <button class="btn btn-sm" :disabled="!bannedWordImportText.trim()" @click="handleBannedWordBatchImport">📥 批量导入</button>
            </div>
          </div>
          <div class="table-container ext-table-container">
            <table class="ext-table">
              <thead>
                <tr>
                  <th style="width: 160px;">词条</th>
                  <th>禁用理由</th>
                  <th style="width: 90px;">级别</th>
                  <th style="width: 70px;">状态</th>
                  <th v-if="canEditTextAudit" style="width: 170px;">操作</th>
                </tr>
              </thead>
              <tbody>
                <tr v-if="textAuditBannedWords.length === 0">
                  <td :colspan="canEditTextAudit ? 5 : 4" style="text-align: center; color: var(--text-sub); padding: 24px;">暂无禁用词</td>
                </tr>
                <tr
                  v-for="row in textAuditBannedWords"
                  :key="row.id"
                  :class="{ 'text-audit-inherited': row.inherited, 'text-audit-overridden': row.inherited && row.effective === false }"
                >
                  <template v-if="textAuditEditingRuleId === row.id">
                    <td><span class="mono">{{ row.code }}</span></td>
                    <td><textarea v-model="textAuditRuleDraft.content" class="form-textarea" rows="2"></textarea></td>
                    <td>
                      <select v-model="textAuditRuleDraft.defaultSeverity" class="form-select">
                        <option v-for="s in TEXT_AUDIT_SEVERITIES" :key="s.value" :value="s.value">{{ s.label }}</option>
                      </select>
                    </td>
                    <td><label class="text-audit-enabled-check"><input type="checkbox" v-model="textAuditRuleDraft.enabled" /> 启用</label></td>
                    <td v-if="canEditTextAudit">
                      <div class="action-btns">
                        <button class="btn btn-sm btn-primary" @click="handleTextAuditRuleSave(row)">保存</button>
                        <button class="btn btn-sm" @click="cancelTextAuditRuleEdit">取消</button>
                      </div>
                    </td>
                  </template>
                  <template v-else>
                    <td>
                      <span class="mono">{{ row.name }}</span>
                      <div v-if="row.inherited" class="text-audit-scope-tag">{{ row.effective === false ? '已被覆盖' : '继承自全局' }}</div>
                    </td>
                    <td><span class="ext-keyword-cell" :title="row.content">{{ row.content || '—' }}</span></td>
                    <td>
                      <span class="tag" :class="'tag-' + row.defaultSeverity">{{ row.defaultSeverity === 'danger' ? '严重' : row.defaultSeverity === 'warning' ? '警告' : '提示' }}</span>
                    </td>
                    <td>
                      <span :class="row.enabled ? 'tag tag-success' : 'tag tag-skip'">{{ row.enabled ? '启用' : '停用' }}</span>
                    </td>
                    <td v-if="canEditTextAudit">
                      <div class="action-btns">
                        <template v-if="row.inherited">
                          <button v-if="row.effective !== false" class="btn btn-sm" @click="handleTextAuditRuleOverride(row)">覆盖</button>
                        </template>
                        <template v-else>
                          <button class="btn btn-sm" @click="openTextAuditRuleEdit(row)">编辑</button>
                          <button v-if="row.reportType !== ''" class="btn btn-sm btn-danger-text" @click="handleTextAuditRuleRestore(row)">删除</button>
                        </template>
                      </div>
                    </td>
                  </template>
                </tr>
              </tbody>
            </table>
          </div>
        </div>

        <!-- ============ 提示词与参数 ============ -->
        <div v-if="textAuditSubPanel === 'prompts'">
          <div class="text-audit-prompt-layout">
            <!-- 左：片段编辑器 -->
            <div class="text-audit-segments">
              <div v-if="textAuditSegments.length === 0" style="text-align: center; color: var(--text-sub); padding: 24px;">暂无提示词片段</div>
              <div
                v-for="seg in textAuditSegments"
                :key="seg.id"
                class="text-audit-segment"
                :class="{ 'text-audit-inherited': seg.reportType === '' && textAuditReportType !== '' }"
              >
                <div class="text-audit-segment-head">
                  <span class="text-audit-segment-title">
                    {{ TEXT_AUDIT_SEGMENT_LABELS[seg.segmentKey] || seg.segmentKey }}
                    <template v-if="seg.dimensionCode">（{{ TEXT_AUDIT_DIMENSION_LABELS[seg.dimensionCode] || seg.dimensionCode }}）</template>
                  </span>
                  <span v-if="seg.reportType !== ''" class="tag tag-primary">类型覆盖</span>
                  <span v-else-if="textAuditReportType !== ''" class="text-audit-scope-tag">{{ textAuditSegmentOverridden(seg) ? '已被覆盖' : '继承自全局' }}</span>
                  <span :class="seg.enabled ? 'tag tag-success' : 'tag tag-skip'">{{ seg.enabled ? '启用' : '停用' }}</span>
                </div>
                <div class="text-audit-placeholder-hint">{{ TEXT_AUDIT_SEGMENT_PLACEHOLDER_HINTS[seg.segmentKey] }}</div>
                <template v-if="textAuditEditingSegmentId === seg.id">
                  <textarea
                    v-model="textAuditSegmentDraft.templateText"
                    class="form-textarea"
                    rows="5"
                    :maxlength="TEXT_AUDIT_SEGMENT_MAX_CHARS"
                  ></textarea>
                  <div class="text-audit-char-count">{{ textAuditSegmentDraft.templateText.length }} / {{ TEXT_AUDIT_SEGMENT_MAX_CHARS }}</div>
                  <label class="text-audit-enabled-check"><input type="checkbox" v-model="textAuditSegmentDraft.enabled" /> 启用该片段</label>
                  <div class="action-btns">
                    <button class="btn btn-sm btn-primary" @click="handleTextAuditSegmentSave(seg)">保存</button>
                    <button class="btn btn-sm" @click="cancelTextAuditSegmentEdit">取消</button>
                  </div>
                </template>
                <template v-else>
                  <pre class="text-audit-segment-text">{{ seg.templateText }}</pre>
                  <div v-if="canEditTextAudit" class="action-btns">
                    <template v-if="seg.reportType === '' && textAuditReportType !== ''">
                      <button v-if="!textAuditSegmentOverridden(seg)" class="btn btn-sm" @click="handleTextAuditSegmentOverride(seg)">覆盖</button>
                    </template>
                    <template v-else>
                      <button class="btn btn-sm" @click="openTextAuditSegmentEdit(seg)">编辑</button>
                      <button v-if="seg.reportType !== ''" class="btn btn-sm btn-danger-text" @click="handleTextAuditSegmentRestore(seg)">恢复继承</button>
                    </template>
                  </div>
                </template>
              </div>
            </div>

            <!-- 右：Prompt 预览（仅反映已保存配置） -->
            <div class="text-audit-preview">
              <div class="text-audit-preview-head">
                <span class="card-title">Prompt 预览</span>
                <select v-model="textAuditPreviewSection" class="form-select" style="width: auto;">
                  <option v-for="(label, code) in TEXT_AUDIT_SECTION_LABELS" :key="code" :value="code">{{ code }} {{ label }}</option>
                </select>
              </div>
              <div class="text-audit-preview-note">仅反映已保存配置；章节标题/正文为示例占位</div>
              <div v-if="textAuditPreviewLoading" style="padding: 20px; text-align: center; color: var(--text-sub);">预览加载中...</div>
              <template v-else-if="textAuditPreview">
                <div class="text-audit-preview-rev">revision: {{ textAuditPreview.revision }}</div>
                <pre class="text-audit-preview-text">{{ textAuditPreview.prompt }}</pre>
              </template>
              <div v-else style="padding: 20px; text-align: center; color: var(--text-sub);">暂无预览</div>
            </div>
          </div>

          <!-- 执行参数 -->
          <div class="text-audit-exec-section">
            <div class="text-audit-exec-head">
              <span class="card-title">执行参数</span>
              <button v-if="canEditTextAudit" class="btn btn-sm btn-primary" :disabled="!textAuditExecAnyDirty" @click="handleTextAuditExecSave">保存修改</button>
            </div>
            <div class="table-container ext-table-container">
              <table class="ext-table">
                <thead>
                  <tr>
                    <th>参数</th>
                    <th style="width: 140px;">当前值</th>
                    <th style="width: 90px;">来源</th>
                    <th>说明</th>
                    <th v-if="canEditTextAudit && textAuditReportType !== ''" style="width: 110px;">操作</th>
                  </tr>
                </thead>
                <tbody>
                  <tr v-for="def in TEXT_AUDIT_EXEC_PARAM_DEFS" :key="def.key">
                    <td>
                      <span class="mono">{{ def.key }}</span>
                      <div class="text-audit-param-label">{{ def.label }}</div>
                    </td>
                    <td>
                      <input
                        v-model.number="textAuditExecDraft[def.key]"
                        type="number"
                        class="form-input text-audit-num-input"
                        :min="def.min"
                        :max="def.max ?? undefined"
                        :step="def.step"
                        :disabled="!canEditTextAudit"
                      />
                    </td>
                    <td>
                      <span
                        class="tag"
                        :class="textAuditExecEffective(def.key).source === 'type' ? 'tag-primary' : textAuditExecEffective(def.key).source === 'global' ? 'tag-success' : 'tag-skip'"
                      >{{ textAuditExecEffective(def.key).source === 'type' ? '类型覆盖' : textAuditExecEffective(def.key).source === 'global' ? '全局' : '内置默认' }}</span>
                    </td>
                    <td><span class="text-audit-param-hint">{{ def.hint }}</span></td>
                    <td v-if="canEditTextAudit && textAuditReportType !== ''">
                      <button
                        v-if="textAuditExecEffective(def.key).source === 'type'"
                        class="btn btn-sm btn-danger-text"
                        @click="handleTextAuditExecRestore(def.key)"
                      >恢复继承</button>
                    </td>
                  </tr>
                </tbody>
              </table>
            </div>
          </div>
        </div>
      </template>
    </div>

    <!-- 审文SKILLS（通道 L 技能治理） -->
    <div v-if="activeTab === 'skills'" class="card">
      <div class="card-header">
        <span class="card-title">审文SKILLS（通道 L）</span>
        <div class="action-btns">
          <select v-model="skillStatusFilter" :disabled="skillsLoading" aria-label="技能状态筛选" @change="loadChannelLSkills" style="padding: 4px 8px; border: 1px solid var(--border); border-radius: 4px; font-size: 12px;">
            <option value="">全部状态</option>
            <option value="published">published</option>
            <option value="draft">draft</option>
            <option value="archived">archived</option>
          </select>
          <button class="btn btn-sm" :disabled="skillsLoading" @click="loadChannelLSkills">🔄 刷新</button>
        </div>
      </div>
      <div v-if="skillsLoading" style="text-align: center; padding: 40px; color: var(--text-sub);">加载中...</div>
      <div v-else class="table-container">
        <table>
          <thead>
            <tr>
              <th>名称</th>
              <th>Slug</th>
              <th>模式</th>
              <th>状态</th>
              <th>已发布版本</th>
              <th>更新时间</th>
              <th>操作</th>
            </tr>
          </thead>
          <tbody>
            <tr v-if="skills.length === 0">
              <td colspan="7" style="text-align: center; color: var(--text-sub); padding: 40px;">暂无技能</td>
            </tr>
            <tr v-for="skill in skills" :key="skill.skillId">
              <td><strong>{{ skill.name }}</strong></td>
              <td><span class="mono">{{ skill.slug }}</span></td>
              <td><span class="tag tag-info">{{ skill.mode }}</span></td>
              <td><span :class="skillStatusClass(skill.status)">{{ skill.status }}</span></td>
              <td>
                <span v-if="skill.publishedVersionId && skillVersionNumbers[skill.skillId]">v{{ skillVersionNumbers[skill.skillId] }}</span>
                <span v-else style="color: var(--text-sub);">—</span>
              </td>
              <td><span class="mono">{{ formatTime(skill.updatedAt) }}</span></td>
              <td><button class="btn btn-sm" @click="handleExportSkill(skill)">导出 Markdown</button></td>
            </tr>
          </tbody>
        </table>
      </div>

      <!-- 导入技能 -->
      <div style="padding: 20px; border-top: 1px solid var(--border);">
        <div style="font-weight: 600; margin-bottom: 8px;">导入技能（Markdown）</div>
        <textarea
          v-model="importMarkdown"
          class="form-textarea"
          aria-label="技能 Markdown 内容"
          style="width: 100%; min-height: 120px; box-sizing: border-box;"
          placeholder="粘贴技能 Markdown 全文；校验失败整包拒绝，不产生部分写入"
        ></textarea>
        <div style="margin-top: 8px;">
          <button class="btn btn-primary" :disabled="importLoading" @click="handleImportSkill">{{ importLoading ? '导入中...' : '导入' }}</button>
        </div>
      </div>

      <!-- 按需运行台账 -->
      <div style="padding: 20px; border-top: 1px solid var(--border);">
        <div style="font-weight: 600; margin-bottom: 8px;">按需运行台账</div>
        <div style="display: flex; gap: 8px; margin-bottom: 12px;">
          <input v-model="runReportId" class="form-input" aria-label="运行台账报告 ID" style="max-width: 360px;" placeholder="报告 ID（留空查询全部可见运行）" />
          <button class="btn btn-sm" :disabled="runsLoading" @click="handleListRuns">{{ runsLoading ? '查询中...' : '查询' }}</button>
        </div>
        <div class="table-container">
          <table>
            <thead>
              <tr>
                <th>Run ID</th>
                <th>技能 ID</th>
                <th>状态</th>
                <th>进度</th>
                <th>触发方式</th>
                <th>创建时间</th>
              </tr>
            </thead>
            <tbody>
              <tr v-if="runs.length === 0">
                <td colspan="6" style="text-align: center; color: var(--text-sub); padding: 30px;">暂无运行记录</td>
              </tr>
              <tr v-for="run in runs" :key="run.runId">
                <td><span class="mono">{{ run.runId.substring(0, 8) }}</span></td>
                <td><span class="mono">{{ run.skillId.substring(0, 8) }}</span></td>
                <td><span :class="runStatusClass(run.status)">{{ run.status }}</span></td>
                <td>{{ formatProgress(run.progress) }}</td>
                <td>{{ run.trigger }}</td>
                <td><span class="mono">{{ formatTime(run.createdAt) }}</span></td>
              </tr>
            </tbody>
          </table>
        </div>
      </div>
    </div>

    <!-- 我的记忆 -->
    <div v-if="activeTab === 'memory'" class="card">
      <MemoryPanel :can-edit="canEditTextAudit" @mutated="loadMemoryPendingCount" />
    </div>

    <!-- 文字审核 变更原因弹窗（所有写操作必填 reason，写入审计日志） -->
    <div v-if="showTextAuditReasonModal" class="modal-overlay active" @click.self="showTextAuditReasonModal = false">
      <div class="modal" style="width: 440px;">
        <div class="modal-header">📝 {{ textAuditReasonTitle || '填写变更原因' }}</div>
        <div class="modal-body">
          <div class="form-row">
            <label class="form-label">变更原因 <span class="required">*</span></label>
            <textarea
              v-model="textAuditReason"
              class="form-textarea"
              rows="3"
              placeholder="必填：说明本次修改原因，将写入审计日志"
            ></textarea>
          </div>
        </div>
        <div class="modal-footer">
          <button class="btn" @click="showTextAuditReasonModal = false">取消</button>
          <button class="btn btn-primary" :disabled="!textAuditReason.trim() || textAuditSubmitting" @click="handleTextAuditReasonConfirm">
            {{ textAuditSubmitting ? '提交中...' : '确认提交' }}
          </button>
        </div>
      </div>
    </div>
  </div>
</template>

<style scoped>
.mono {
  font-family: 'SF Mono', 'Menlo', monospace;
  font-size: 12px;
}

.action-btns {
  display: flex;
  gap: 6px;
}

.form-input,
.form-select {
  padding: 8px 12px;
  border: 1px solid var(--border);
  border-radius: 6px;
  font-size: 13px;
  outline: none;
  font-family: inherit;
  background: white;
}

.form-input:focus,
.form-select:focus {
  border-color: var(--primary);
  box-shadow: 0 0 0 3px rgba(99, 102, 241, 0.1);
}

.form-textarea {
  padding: 8px 12px;
  border: 1px solid var(--border);
  border-radius: 6px;
  font-size: 13px;
  outline: none;
  font-family: inherit;
  resize: vertical;
  min-height: 60px;
}

.form-textarea:focus {
  border-color: var(--primary);
}

.required {
  color: var(--danger);
}

/* ---- 文字审核模块样式（自规则引擎页迁入；rules- 与 ext- 前缀类与 RulesView 共享同名定义，此处为副本） ---- */
.rules-header {
  align-items: flex-start;
  flex-wrap: wrap;
  gap: 12px;
}

.rules-toolbar {
  display: flex;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
  width: 100%;
}

.rules-toolbar-left {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}

.rules-toolbar-right {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  margin-left: auto;
}

.sub-cat-chip {
  display: inline-flex;
  align-items: center;
  padding: 4px 12px;
  border-radius: 14px;
  background: var(--bg-base);
  border: 1px solid var(--border);
  font-size: 12px;
  color: var(--text-sub);
  cursor: pointer;
  transition: all 0.15s;
  user-select: none;
}

.sub-cat-chip:hover {
  border-color: var(--primary);
  color: var(--primary);
}

.sub-cat-chip.active {
  background: var(--primary);
  color: white;
  border-color: var(--primary);
}

.rules-spinner {
  width: 32px;
  height: 32px;
  border: 3px solid var(--border);
  border-top-color: var(--primary);
  border-radius: 50%;
  animation: rules-spin 0.8s linear infinite;
  margin: 0 auto;
}

@keyframes rules-spin {
  to { transform: rotate(360deg); }
}

.ext-table-container {
  overflow-x: auto;
}

.ext-table {
  width: 100%;
  border-collapse: collapse;
  font-size: 12px;
}

.ext-table th {
  background: var(--bg-base);
  padding: 8px 10px;
  text-align: left;
  font-weight: 600;
  color: var(--text-sub);
  border-bottom: 1px solid var(--border);
  white-space: nowrap;
  position: sticky;
  top: 0;
  z-index: 1;
}

.ext-table td {
  padding: 8px 10px;
  border-bottom: 1px solid var(--border);
  vertical-align: top;
}

.ext-table tr:hover td {
  background: #FAFBFC;
}

.ext-keyword-cell {
  display: inline-block;
  max-width: 240px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  vertical-align: top;
  color: var(--text-sub);
  font-size: 11px;
}

.text-audit-subbar {
  gap: 6px;
}

.text-audit-readonly-hint {
  font-size: 12px;
  color: var(--text-sub);
}

.text-audit-scope-hint {
  font-size: 12px;
  color: var(--primary);
}

.text-audit-scope-tag {
  font-size: 11px;
  color: var(--text-sub);
  margin-top: 2px;
}

.text-audit-inherited td {
  background: #F8FAFC;
  color: var(--text-sub);
}

.text-audit-overridden td {
  opacity: 0.6;
}

.text-audit-num-input {
  width: 90px;
}

.text-audit-enabled-check {
  display: flex;
  align-items: center;
  gap: 4px;
  font-size: 12px;
  white-space: nowrap;
}

.text-audit-banned-forms {
  padding: 4px 0 12px;
  border-bottom: 1px solid var(--border);
  margin-bottom: 12px;
}

.text-audit-banned-add {
  display: flex;
  gap: 8px;
  align-items: center;
  margin-bottom: 10px;
}

.text-audit-banned-import {
  display: flex;
  gap: 8px;
  align-items: flex-start;
}

.text-audit-banned-import textarea {
  flex: 1;
}

.text-audit-prompt-layout {
  display: flex;
  gap: 16px;
  align-items: flex-start;
}

.text-audit-segments {
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.text-audit-segment {
  border: 1px solid var(--border);
  border-radius: 8px;
  padding: 12px;
}

.text-audit-segment.text-audit-inherited {
  background: #F8FAFC;
}

.text-audit-segment-head {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 6px;
}

.text-audit-segment-title {
  font-weight: 600;
  font-size: 13px;
}

.text-audit-placeholder-hint {
  font-size: 11px;
  color: var(--text-sub);
  margin-bottom: 6px;
}

.text-audit-segment-text {
  background: var(--bg-base);
  border-radius: 6px;
  padding: 8px 10px;
  font-size: 12px;
  white-space: pre-wrap;
  word-break: break-all;
  max-height: 160px;
  overflow-y: auto;
  margin: 0 0 8px;
  font-family: inherit;
}

.text-audit-char-count {
  font-size: 11px;
  color: var(--text-sub);
  text-align: right;
  margin-top: 4px;
}

.text-audit-preview {
  width: 420px;
  flex-shrink: 0;
  border: 1px solid var(--border);
  border-radius: 8px;
  padding: 12px;
  position: sticky;
  top: 0;
}

.text-audit-preview-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  margin-bottom: 6px;
}

.text-audit-preview-note {
  font-size: 11px;
  color: var(--text-sub);
  margin-bottom: 8px;
}

.text-audit-preview-rev {
  font-size: 11px;
  color: var(--text-sub);
  font-family: 'SF Mono', 'Menlo', monospace;
  margin-bottom: 6px;
}

.text-audit-preview-text {
  background: var(--bg-base);
  border-radius: 6px;
  padding: 10px;
  font-size: 12px;
  white-space: pre-wrap;
  word-break: break-all;
  max-height: 480px;
  overflow-y: auto;
  margin: 0;
  font-family: inherit;
}

.text-audit-exec-section {
  margin-top: 16px;
}

.text-audit-exec-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 8px;
}

.text-audit-param-label {
  font-size: 11px;
  color: var(--text-sub);
}

.text-audit-param-hint {
  font-size: 11px;
  color: var(--text-sub);
}

@media (max-width: 768px) {
  .rules-toolbar {
    flex-direction: column;
    align-items: stretch;
    gap: 8px;
  }

  .rules-toolbar-right {
    margin-left: 0;
  }
}
</style>
