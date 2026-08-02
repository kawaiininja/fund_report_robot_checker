<script setup lang="ts">
/**
 * 系统管理
 * 增强版：4个Tab + 数据源配置 + 操作日志 + 模板管理 + 新增用户弹窗 + 数据源测试/配置弹窗
 * 已对接真实 API（用户列表 + 操作日志）
 */
import { ref, onMounted, watch } from 'vue'
import { listUsers, updateUser, listAuditLogs, getSystemConfig, updateSystemConfig } from '@/api/admin'
import {
  listDictionary, createDictionary, updateDictionary, deleteDictionary,
  type DictionaryItem,
} from '@/api/dictionary'
import { getScannerStatus, configureScanner, startScanner, stopScanner, scanNow, resetScanner } from '@/api/scanner'
import type { ScannerStatus as ScannerStatusType } from '@/api/scanner'
import { listModules, createModule, updateModule, deleteModule, reorderModules } from '@/api/pageConfig'
import {
  listSkills, listVersions, importSkillMarkdown, exportSkill, listRuns,
  type ChannelLSkill, type ChannelLRun,
} from '@/api/channelL'
import { inject } from 'vue'

const toast: any = inject('toast')
const activeTab = ref('users')

const users = ref<any[]>([])
const auditLogs = ref<any[]>([])
const loading = ref(false)

// 分页
const userPage = ref(1)
const logPage = ref(1)
const userTotal = ref(0)
const logTotal = ref(0)

// 操作日志筛选
const logFilter = ref({
  action: '',
  search: '',
})

// 新增用户弹窗
const showAddUserModal = ref(false)
const newUser = ref({ username: '', name: '', role: 'auditor', password: '' })
const addingUser = ref(false)

// 编辑用户弹窗
const showEditUserModal = ref(false)
const editingUser = ref<any>(null)
const editingUserSaving = ref(false)
const editingUserErrors = ref<Record<string, string>>({})

// 角色选项（与后端 RBAC 五角色对齐）
const ROLE_OPTIONS = [
  { value: 'admin', label: '管理员' },
  { value: 'rule_admin', label: '规则管理员' },
  { value: 'reviewer', label: '复核员' },
  { value: 'auditor', label: '审核员' },
  { value: 'fund_accountant', label: '基金会计' },
]

// 数据源配置弹窗
const showDsConfigModal = ref(false)
const editingDs = ref<any>(null)
const testingDs = ref(false)
const dsTestResult = ref('')

// 文件夹扫描
const scannerStatus = ref<ScannerStatusType>({ running: false, watchDir: null, processedCount: 0 })
const scannerConfig = ref({ watchDir: '', targetDir: '', intervalSeconds: 60 })
const scannerLoading = ref(false)
const scanNowResult = ref<any>(null)
const showScannerConfigModal = ref(false)

// 系统配置
const ufaTolerance = ref('0.01')
const analyticsManualHours = ref('1.54')
const analyticsHourlyRate = ref('550')
const configLoading = ref(false)

// 审核通道开关
const channelU = ref(true)
const channelB = ref(true)
const channelC = ref(true)
const channelL = ref(false)
// 通道 L 按需触发子开关（独立于自动管线；缺省开启，仅显式 'false' 关闭）
const channelLOndemand = ref(true)
const channelLoading = ref(false)

// 审文技能（通道 L 技能治理，最小化 UI）
const skills = ref<ChannelLSkill[]>([])
const skillsLoading = ref(false)
const skillStatusFilter = ref('')
const skillVersionNumbers = ref<Record<string, number>>({})
const importMarkdown = ref('')
const importLoading = ref(false)
const runReportId = ref('')
const runs = ref<ChannelLRun[]>([])
const runsLoading = ref(false)

// 页面配置管理
const pageModules = ref<any[]>([])
const pageConfigPageKey = ref<'rules_engine' | 'analytics'>('rules_engine')
const loadingPageModules = ref(false)
const showAddModuleModal = ref(false)
const newModule = ref({ moduleKey: '', displayName: '', parentKey: '', icon: '', ruleKind: '', sortOrder: 0 })
const showEditModuleModal = ref(false)
const editingModule = ref<any>(null)
const pageConfigError = ref('')

// 字典维护弹窗
const showDictModal = ref(false)
const dictActiveTab = ref<'role' | 'data_scope'>('role')
const dictItems = ref<DictionaryItem[]>([])
const dictLoading = ref(false)
const dictEditing = ref<DictionaryItem | null>(null)
const dictIsEditing = ref(false)
const dictForm = ref({ code: '', label: '', sort_order: 0, is_active: true })
const dictErrors = ref<Record<string, string>>({})
const dictDeleteTarget = ref<DictionaryItem | null>(null)
const dictSaving = ref(false)

// 数据源配置
const dataSources = ref([
  { id: 'val', name: '估值系统', type: 'REST API', status: 'connected', lastSync: '—', endpoint: 'https://val.internal/api/v2', apiKey: '••••••••', syncInterval: '5min' },
  { id: 'ta', name: 'TA系统', type: 'REST API', status: 'connected', lastSync: '—', endpoint: 'https://ta.internal/api/v1', apiKey: '••••••••', syncInterval: '10min' },
  { id: 'idx', name: '指数行情系统', type: 'REST API', status: 'delayed', lastSync: '—', endpoint: 'https://idx.internal/api/v1', apiKey: '••••••••', syncInterval: '1min' },
  { id: 'doc', name: '文档存储', type: 'S3', status: 'connected', lastSync: '—', endpoint: 's3://audit-docs', apiKey: '••••••••', syncInterval: '实时' },
  { id: 'master', name: '产品主数据', type: 'REST API', status: 'connected', lastSync: '—', endpoint: 'https://master.internal/api/v1', apiKey: '••••••••', syncInterval: '30min' },
])

async function loadUsers() {
  loading.value = true
  try {
    const data = await listUsers({ page: userPage.value, pageSize: 20 })
    users.value = (data.items || []).map((u: any) => ({
      id: u.id,
      username: u.username,
      name: u.display_name || u.username,
      role: u.role,
      status: u.is_active ? '活跃' : '未激活',
      lastLogin: u.last_login || '—',
      dataScope: '全部基金',
      selected: false,
    }))
    userTotal.value = data.total || 0
  } catch (e) {
    console.error('加载用户列表失败', e)
  } finally {
    loading.value = false
  }
}

async function loadAuditLogs() {
  loading.value = true
  try {
    const params: any = { page: logPage.value, pageSize: 20 }
    if (logFilter.value.action) params.action = logFilter.value.action
    const data = await listAuditLogs(params)
    auditLogs.value = (data.items || []).map((l: any) => ({
      id: l.id,
      time: l.created_at ? new Date(l.created_at).toLocaleString('zh-CN') : '—',
      user: l.user_id ? l.user_id.substring(0, 8) : '系统',
      action: l.action,
      target: l.target_type && l.target_id ? `${l.target_type}: ${l.target_id.substring(0, 8)}` : '—',
      detail: l.new_value ? JSON.stringify(l.new_value) : '',
    }))
    logTotal.value = data.total || 0
  } catch (e) {
    console.error('加载操作日志失败', e)
  } finally {
    loading.value = false
  }
}

async function loadSystemConfig() {
  configLoading.value = true
  try {
    const data = await getSystemConfig()
    const map = Object.fromEntries(
      ((data.items as { key: string; value: string }[]) || []).map((i) => [i.key, i.value]),
    )
    ufaTolerance.value = map.ufa_reconciliation_tolerance ?? '0.01'
    analyticsManualHours.value = map.analytics_manual_hours_per_report ?? '1.54'
    analyticsHourlyRate.value = map.analytics_hourly_rate ?? '550'
  } catch (e) {
    console.error('加载系统配置失败', e)
  } finally {
    configLoading.value = false
  }
}

async function handleSaveConfig() {
  configLoading.value = true
  try {
    await updateSystemConfig([
      { key: 'ufa_reconciliation_tolerance', value: String(ufaTolerance.value), description: 'UFA 勾稽容差' },
      {
        key: 'analytics_manual_hours_per_report',
        value: String(analyticsManualHours.value),
        description: '统计分析：单份报告等效人工工时（小时）',
      },
      {
        key: 'analytics_hourly_rate',
        value: String(analyticsHourlyRate.value),
        description: '统计分析：人工时薪（元/小时）',
      },
    ])
    toast?.success?.('系统配置已保存')
  } catch (e) {
    toast?.error?.('保存配置失败')
  } finally {
    configLoading.value = false
  }
}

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
      { key: 'audit_channel_l_enabled', value: String(channelL.value), description: '审核通道L：LLM 并发复核（全局总闸）' },
      { key: 'audit_channel_l_ondemand_enabled', value: String(channelLOndemand.value), description: '审核通道L：允许审文机器人按需触发（独立于自动管线开关）' },
    ])
    toast?.success?.('审核通道配置已保存，下次审核生效')
  } catch (e) {
    toast?.error?.('保存通道配置失败')
  } finally {
    channelLoading.value = false
  }
}

// ---- 审文技能（通道 L） ----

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

// 新增用户
async function handleAddUser() {
  if (!newUser.value.username || !newUser.value.name || !newUser.value.password) {
    toast?.error?.('请填写完整信息')
    return
  }
  addingUser.value = true
  try {
    // Mock: 直接添加到列表
    users.value.unshift({
      id: `u-${Date.now()}`,
      username: newUser.value.username,
      name: newUser.value.name,
      role: newUser.value.role,
      status: '活跃',
      lastLogin: '—',
      dataScope: '全部基金',
      selected: false,
    })
    userTotal.value++
    toast?.success?.('用户新增成功')
    showAddUserModal.value = false
    newUser.value = { username: '', name: '', role: 'auditor', password: '' }
  } catch (e) {
    toast?.error?.('新增用户失败')
  } finally {
    addingUser.value = false
  }
}

// 编辑用户
function openEditUser(user: any) {
  editingUser.value = { ...user }
  editingUserErrors.value = {}
  showEditUserModal.value = true
}

function validateEditUser(): boolean {
  const errors: Record<string, string> = {}
  const u = editingUser.value
  if (!u) return false

  const username = (u.username || '').trim()
  if (!username) {
    errors.username = '用户名不能为空'
  } else if (username.length < 3 || username.length > 50) {
    errors.username = '用户名长度须为 3-50 个字符'
  }

  const name = (u.name || '').trim()
  if (!name) {
    errors.name = '姓名不能为空'
  } else if (name.length > 50) {
    errors.name = '姓名长度不能超过 50 个字符'
  }

  if (!u.role) {
    errors.role = '请选择角色'
  }

  editingUserErrors.value = errors
  return Object.keys(errors).length === 0
}

async function handleEditUser() {
  if (!editingUser.value) return
  if (!validateEditUser()) {
    toast?.error?.('请检查表单输入')
    return
  }

  editingUserSaving.value = true
  try {
    const updated = await updateUser(editingUser.value.id, {
      username: editingUser.value.username.trim(),
      display_name: editingUser.value.name.trim(),
      role: editingUser.value.role,
      is_active: editingUser.value.status === '活跃',
    })

    // 同步更新本地列表
    const idx = users.value.findIndex(u => u.id === editingUser.value.id)
    if (idx !== -1) {
      users.value[idx] = {
        ...users.value[idx],
        username: updated.username,
        name: updated.display_name,
        role: updated.role,
        status: updated.is_active ? '活跃' : '未激活',
      }
    }
    toast?.success?.('用户信息已更新')
    showEditUserModal.value = false
  } catch (e: any) {
    const detail = e?.response?.data?.detail
    const msg = (detail && typeof detail === 'object' ? detail.message : detail) || '更新用户失败'
    toast?.error?.(msg)
  } finally {
    editingUserSaving.value = false
  }
}

// 数据源测试
async function testDatasource(_ds: any) {
  testingDs.value = true
  dsTestResult.value = ''
  try {
    await new Promise(r => setTimeout(r, 1500))
    const success = Math.random() > 0.2
    dsTestResult.value = success ? `✅ 连接成功，延迟 ${Math.floor(Math.random() * 50 + 10)}ms` : '❌ 连接失败，请检查配置'
  } finally {
    testingDs.value = false
  }
}

function handleTestDs(ds: any) {
  editingDs.value = { ...ds }
  dsTestResult.value = ''
  testDatasource(ds)
}

function openNewDsModal() {
  editingDs.value = { id: `new-${Date.now()}`, name: '', type: 'REST API', status: 'disconnected', lastSync: '—', endpoint: '', apiKey: '', syncInterval: '5min' }
  dsTestResult.value = ''
  showDsConfigModal.value = true
}

// 数据源配置
function openDsConfig(ds: any) {
  editingDs.value = { ...ds }
  dsTestResult.value = ''
  showDsConfigModal.value = true
}

function saveDsConfig() {
  if (!editingDs.value) return
  const idx = dataSources.value.findIndex(d => d.id === editingDs.value.id)
  if (idx !== -1) {
    dataSources.value[idx] = { ...editingDs.value }
    toast?.success?.('数据源配置已保存')
  }
  showDsConfigModal.value = false
}

onMounted(() => {
  loadUsers()
})

async function loadPageModules() {
  loadingPageModules.value = true
  pageConfigError.value = ''
  try {
    const res = await listModules({ pageKey: pageConfigPageKey.value, includeInactive: true })
    pageModules.value = res.modules
  } catch (e: any) {
    pageConfigError.value = e?.message || '加载模块失败'
  } finally {
    loadingPageModules.value = false
  }
}

async function moveModule(index: number, direction: number) {
  const targetIndex = index + direction
  if (targetIndex < 0 || targetIndex >= pageModules.value.length) return
  
  const list = [...pageModules.value]
  const temp = list[index]
  list[index] = list[targetIndex]
  list[targetIndex] = temp
  
  const items = list.map((m, idx) => ({
    moduleKey: m.moduleKey,
    sortOrder: (idx + 1) * 10
  }))
  
  try {
    const res = await reorderModules(pageConfigPageKey.value, items)
    pageModules.value = res.modules
    toast?.success?.('排序已更新')
  } catch (e: any) {
    toast?.error?.(e?.response?.data?.detail?.message || e?.message || '更新排序失败')
  }
}

async function handleAddModule() {
  if (!newModule.value.moduleKey || !newModule.value.displayName) return
  try {
    await createModule({
      pageKey: pageConfigPageKey.value,
      moduleKey: newModule.value.moduleKey,
      displayName: newModule.value.displayName,
      parentKey: newModule.value.parentKey || undefined,
      icon: newModule.value.icon || undefined,
      ruleKind: newModule.value.ruleKind || undefined,
      sortOrder: Number(newModule.value.sortOrder) || 0,
    })
    toast?.success?.('模块新增成功')
    showAddModuleModal.value = false
    newModule.value = { moduleKey: '', displayName: '', parentKey: '', icon: '', ruleKind: '', sortOrder: 0 }
    loadPageModules()
  } catch (e: any) {
    toast?.error?.('新增模块失败: ' + (e?.response?.data?.detail?.message || e?.response?.data?.detail || e.message))
  }
}

function openEditModule(mod: any) {
  editingModule.value = { ...mod }
  showEditModuleModal.value = true
}

async function handleEditModule() {
  if (!editingModule.value) return
  try {
    await updateModule(editingModule.value.id, {
      displayName: editingModule.value.displayName,
      icon: editingModule.value.icon || undefined,
      ruleKind: editingModule.value.ruleKind || undefined,
      sortOrder: Number(editingModule.value.sortOrder) || 0,
      isActive: editingModule.value.isActive,
      version: editingModule.value.version,
    })
    toast?.success?.('模块更新成功')
    showEditModuleModal.value = false
    loadPageModules()
  } catch (e: any) {
    toast?.error?.('更新模块失败: ' + (e?.response?.data?.detail?.message || e?.response?.data?.detail || e.message))
  }
}

async function handleDeleteModule(mod: any) {
  if (!confirm(`确定要删除模块 "${mod.displayName}" 吗？此操作将连带删除相关草稿与状态且不可恢复！`)) return
  try {
    await deleteModule(mod.id)
    toast?.success?.('模块删除成功')
    loadPageModules()
  } catch (e: any) {
    toast?.error?.('删除模块失败: ' + (e?.response?.data?.detail?.message || e?.response?.data?.detail || e.message))
  }
}

watch(activeTab, (tab) => {
  if (tab === 'users' && users.value.length === 0) loadUsers()
  if (tab === 'logs' && auditLogs.value.length === 0) loadAuditLogs()
  if (tab === 'scanner') loadScannerStatus()
  if (tab === 'sysconfig') loadSystemConfig()
  if (tab === 'channels') loadChannelConfig()
  if (tab === 'skills') loadChannelLSkills()
  if (tab === 'pageconfig' && pageModules.value.length === 0) loadPageModules()
})

// ---- 文件夹扫描 ----

async function loadScannerStatus() {
  scannerLoading.value = true
  try {
    scannerStatus.value = await getScannerStatus()
    if (scannerStatus.value.watchDir && !scannerConfig.value.watchDir) {
      scannerConfig.value.watchDir = scannerStatus.value.watchDir
    }
  } catch (e: any) {
    console.error('刷新扫描器状态失败', e)
    toast?.error?.(e?.response?.data?.detail?.message || '刷新状态失败')
  } finally {
    scannerLoading.value = false
  }
}

async function handleConfigureScanner() {
  if (!scannerConfig.value.watchDir) {
    toast?.error?.('请填写监控目录路径')
    return
  }
  if (!scannerConfig.value.targetDir) {
    toast?.error?.('请填写目标目录路径')
    return
  }
  scannerLoading.value = true
  try {
    await configureScanner({
      watchDir: scannerConfig.value.watchDir,
      targetDir: scannerConfig.value.targetDir,
      intervalSeconds: scannerConfig.value.intervalSeconds,
    })
    toast?.success?.('扫描器配置已保存')
    showScannerConfigModal.value = false
    await loadScannerStatus()
  } catch (e: any) {
    toast?.error?.(e?.response?.data?.detail?.message || '配置失败')
  } finally {
    scannerLoading.value = false
  }
}

async function handleStartScanner() {
  scannerLoading.value = true
  try {
    await startScanner()
    toast?.success?.('扫描器已启动')
    await loadScannerStatus()
  } catch (e: any) {
    toast?.error?.(e?.response?.data?.detail?.message || '启动失败')
  } finally {
    scannerLoading.value = false
  }
}

async function handleStopScanner() {
  scannerLoading.value = true
  try {
    await stopScanner()
    toast?.success?.('扫描器已停止')
    await loadScannerStatus()
  } catch (e: any) {
    toast?.error?.(e?.response?.data?.detail?.message || '停止失败')
  } finally {
    scannerLoading.value = false
  }
}

async function handleScanNow() {
  scannerLoading.value = true
  scanNowResult.value = null
  try {
    scanNowResult.value = await scanNow()
    toast?.success?.(`发现 ${scanNowResult.value.discovered_files} 个新文件`)
    await loadScannerStatus()
  } catch (e: any) {
    toast?.error?.(e?.response?.data?.detail?.message || '扫描失败')
  } finally {
    scannerLoading.value = false
  }
}

async function handleResetScanner() {
  scannerLoading.value = true
  try {
    const result = await resetScanner()
    toast?.success?.(result.message || '已重置已处理记录')
    scanNowResult.value = null
    await loadScannerStatus()
  } catch (e: any) {
    toast?.error?.(e?.response?.data?.detail?.message || '重置失败')
  } finally {
    scannerLoading.value = false
  }
}

// ============ 字典维护 ============
const DICT_TYPE_LABELS: Record<string, string> = {
  role: '角色',
  data_scope: '数据权限范围',
}

async function loadDictItems() {
  dictLoading.value = true
  try {
    dictItems.value = await listDictionary({ dictType: dictActiveTab.value })
  } catch (e: any) {
    toast?.error?.(e?.message || '加载字典失败')
  } finally {
    dictLoading.value = false
  }
}

function openDictModal() {
  showDictModal.value = true
  dictActiveTab.value = 'role'
  dictEditing.value = null
  dictIsEditing.value = false
  loadDictItems()
}

function switchDictTab(tab: 'role' | 'data_scope') {
  dictActiveTab.value = tab
  dictEditing.value = null
  dictIsEditing.value = false
  dictErrors.value = {}
  loadDictItems()
}

function startAddDict() {
  dictIsEditing.value = false
  dictEditing.value = null
  dictForm.value = { code: '', label: '', sort_order: dictItems.value.length + 1, is_active: true }
  dictErrors.value = {}
}

function startEditDict(item: DictionaryItem) {
  dictIsEditing.value = true
  dictEditing.value = item
  dictForm.value = {
    code: item.code,
    label: item.label,
    sort_order: item.sort_order,
    is_active: item.is_active,
  }
  dictErrors.value = {}
}

function cancelDictForm() {
  dictEditing.value = null
  dictIsEditing.value = false
  dictErrors.value = {}
}

function validateDictForm(): boolean {
  const errors: Record<string, string> = {}
  const code = (dictForm.value.code || '').trim()
  if (!code) {
    errors.code = '编码不能为空'
  } else if (code.length > 64) {
    errors.code = '编码长度不能超过 64 个字符'
  }
  const label = (dictForm.value.label || '').trim()
  if (!label) {
    errors.label = '标签不能为空'
  } else if (label.length > 64) {
    errors.label = '标签长度不能超过 64 个字符'
  }
  dictErrors.value = errors
  return Object.keys(errors).length === 0
}

async function handleSaveDict() {
  if (!validateDictForm()) {
    toast?.error?.('请检查表单输入')
    return
  }
  dictSaving.value = true
  try {
    const payload = {
      code: dictForm.value.code.trim(),
      label: dictForm.value.label.trim(),
      sort_order: dictForm.value.sort_order,
      is_active: dictForm.value.is_active,
    }
    if (dictIsEditing.value && dictEditing.value) {
      await updateDictionary(dictEditing.value.id, payload)
      toast?.success?.('字典项已更新')
    } else {
      await createDictionary({ ...payload, dict_type: dictActiveTab.value })
      toast?.success?.('字典项已新增')
    }
    dictEditing.value = null
    dictIsEditing.value = false
    await loadDictItems()
  } catch (e: any) {
    const detail = e?.response?.data?.detail
    const msg = (detail && typeof detail === 'object' ? detail.message : detail) || '保存失败'
    toast?.error?.(msg)
  } finally {
    dictSaving.value = false
  }
}

async function handleDeleteDict() {
  if (!dictDeleteTarget.value) return
  try {
    await deleteDictionary(dictDeleteTarget.value.id)
    toast?.success?.('字典项已删除')
    dictDeleteTarget.value = null
    await loadDictItems()
  } catch (e: any) {
    const detail = e?.response?.data?.detail
    const msg = (detail && typeof detail === 'object' ? detail.message : detail) || '删除失败'
    toast?.error?.(msg)
  }
}
</script>

<template>
  <div class="admin-page">
    <div class="tab-bar" style="margin-bottom: 20px;">
      <span class="tab-item" :class="{ active: activeTab === 'users' }" @click="activeTab = 'users'">👥 用户管理</span>
      <span class="tab-item" :class="{ active: activeTab === 'datasource' }" @click="activeTab = 'datasource'">🔌 数据源配置</span>
      <span class="tab-item" :class="{ active: activeTab === 'logs' }" @click="activeTab = 'logs'">📜 操作日志</span>
      <span class="tab-item" :class="{ active: activeTab === 'scanner' }" @click="activeTab = 'scanner'">📂 文件夹扫描</span>
      <span class="tab-item" :class="{ active: activeTab === 'sysconfig' }" @click="activeTab = 'sysconfig'">⚙️ 全局配置</span>
      <span class="tab-item" :class="{ active: activeTab === 'pageconfig' }" @click="activeTab = 'pageconfig'">🛠️ 页面配置管理</span>
      <span class="tab-item" :class="{ active: activeTab === 'channels' }" @click="activeTab = 'channels'">🚦 审核通道</span>
      <span class="tab-item" :class="{ active: activeTab === 'skills' }" @click="activeTab = 'skills'">🤖 审文技能</span>
    </div>

    <!-- 用户管理 -->
    <div v-if="activeTab === 'users'" class="card">
      <div class="card-header">
        <span class="card-title">用户列表 ({{ userTotal }})</span>
        <div style="display: flex; gap: 8px;">
          <button class="btn" @click="openDictModal">📚 字典维护</button>
          <button class="btn btn-primary" @click="showAddUserModal = true">+ 新增用户</button>
        </div>
      </div>
      <div v-if="loading" style="text-align: center; padding: 40px; color: var(--text-sub);">加载中...</div>
      <div v-else class="table-container">
        <table>
          <thead>
            <tr>
              <th>用户名</th>
              <th>姓名</th>
              <th>角色</th>
              <th>数据权限范围</th>
              <th>状态</th>
              <th>操作</th>
            </tr>
          </thead>
          <tbody>
            <tr v-if="users.length === 0">
              <td colspan="6" style="text-align: center; color: var(--text-sub); padding: 40px;">暂无用户数据</td>
            </tr>
            <tr v-for="user in users" :key="user.id">
              <td><span class="mono">{{ user.username }}</span></td>
              <td>{{ user.name }}</td>
              <td><span class="tag tag-primary">{{ user.role }}</span></td>
              <td>{{ user.dataScope }}</td>
              <td><span :class="user.status === '活跃' ? 'tag tag-success' : 'tag tag-skip'">{{ user.status }}</span></td>
              <td><button class="btn btn-sm" @click="openEditUser(user)">编辑</button></td>
            </tr>
          </tbody>
        </table>
      </div>
    </div>

    <!-- 数据源配置 -->
    <div v-if="activeTab === 'datasource'" class="card">
      <div class="card-header">
        <span class="card-title">数据源配置</span>
        <button class="btn btn-primary" @click="openNewDsModal">+ 新增数据源</button>
      </div>
      <div class="table-container">
        <table>
          <thead>
            <tr>
              <th>名称</th>
              <th>类型</th>
              <th>接入地址</th>
              <th>状态</th>
              <th>同步频率</th>
              <th>操作</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="ds in dataSources" :key="ds.id">
              <td><strong>{{ ds.name }}</strong></td>
              <td><span class="tag tag-info">{{ ds.type }}</span></td>
              <td><span class="mono" style="font-size: 11px;">{{ ds.endpoint }}</span></td>
              <td>
                <span class="ds-status" :class="ds.status">
                  <span class="status-dot" :class="ds.status === 'connected' ? 'success' : 'warning'"></span>
                  {{ ds.status === 'connected' ? '已连接' : ds.status === 'delayed' ? '延迟' : '未连接' }}
                </span>
              </td>
              <td>{{ ds.syncInterval }}</td>
              <td>
                <div class="action-btns">
                  <button class="btn btn-sm" @click="handleTestDs(ds)">测试</button>
                  <button class="btn btn-sm" @click="openDsConfig(ds)">配置</button>
                </div>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
    </div>

    <!-- 操作日志 -->
    <div v-if="activeTab === 'logs'" class="card">
      <div class="card-header">
        <span class="card-title">操作日志 ({{ logTotal }})</span>
        <div class="action-btns">
          <select v-model="logFilter.action" @change="loadAuditLogs" style="padding: 4px 8px; border: 1px solid var(--border); border-radius: 4px; font-size: 12px;">
            <option value="">全部操作</option><option>trigger_audit</option><option>upload_report</option><option>update_issue_status</option><option>create_rule</option><option>toggle_rule</option>
          </select>
          <button class="btn btn-sm" @click="loadAuditLogs">🔄 刷新</button>
        </div>
      </div>
      <div v-if="loading" style="text-align: center; padding: 40px; color: var(--text-sub);">加载中...</div>
      <div v-else class="table-container">
        <table>
          <thead>
            <tr>
              <th>时间</th>
              <th>操作人</th>
              <th>操作类型</th>
              <th>操作对象</th>
              <th>详情</th>
            </tr>
          </thead>
          <tbody>
            <tr v-if="auditLogs.length === 0">
              <td colspan="5" style="text-align: center; color: var(--text-sub); padding: 40px;">暂无操作日志</td>
            </tr>
            <tr v-for="log in auditLogs" :key="log.id">
              <td><span class="mono">{{ log.time }}</span></td>
              <td>{{ log.user }}</td>
              <td><span class="tag tag-primary">{{ log.action }}</span></td>
              <td>{{ log.target }}</td>
              <td>{{ log.detail }}</td>
            </tr>
          </tbody>
        </table>
      </div>
      <div class="pagination" style="display: flex; justify-content: space-between; padding-top: 12px; border-top: 1px solid var(--border); margin-top: 8px;">
        <div style="font-size: 12px; color: var(--text-sub);">共 {{ logTotal }} 条</div>
        <div style="display: flex; gap: 4px;">
          <button class="btn btn-sm" :disabled="logPage <= 1" @click="logPage--; loadAuditLogs()">上一页</button>
          <button class="btn btn-sm active" style="background: var(--primary); color: white; border-color: var(--primary);">{{ logPage }}</button>
          <button class="btn btn-sm" @click="logPage++; loadAuditLogs()">下一页</button>
        </div>
      </div>
    </div>

    <!-- 文件夹扫描 -->
    <div v-if="activeTab === 'scanner'" class="card">
      <div class="card-header">
        <span class="card-title">文件夹扫描</span>
        <div class="action-btns">
          <button class="btn btn-sm" :disabled="scannerLoading" @click="loadScannerStatus">{{ scannerLoading ? '刷新中...' : '🔄 刷新状态' }}</button>
          <button class="btn btn-sm btn-danger-text" :disabled="scannerLoading" @click="handleResetScanner">🗑️ 重置已处理记录</button>
        </div>
      </div>
      <!-- 状态概览 -->
      <div class="scanner-status-bar">
        <div class="scanner-stat">
          <span class="scanner-stat-label">运行状态</span>
          <span class="scanner-stat-value">
            <span class="status-dot" :class="scannerStatus.running ? 'success' : 'idle'"></span>
            {{ scannerStatus.running ? '运行中' : '未启动' }}
          </span>
        </div>
        <div class="scanner-stat">
          <span class="scanner-stat-label">监控目录</span>
          <span class="scanner-stat-value mono">{{ scannerStatus.watchDir || '—' }}</span>
        </div>
        <div class="scanner-stat">
          <span class="scanner-stat-label">已处理文件</span>
          <span class="scanner-stat-value">{{ scannerStatus.processedCount }}</span>
        </div>
      </div>
      <!-- 操作按钮 -->
      <div class="scanner-actions">
        <button class="btn btn-primary" @click="showScannerConfigModal = true">⚙️ 配置扫描器</button>
        <button v-if="!scannerStatus.running" class="btn btn-success" :disabled="!scannerStatus.watchDir || scannerLoading" @click="handleStartScanner">▶ 启动扫描</button>
        <button v-else class="btn btn-danger" :disabled="scannerLoading" @click="handleStopScanner">⏹ 停止扫描</button>
        <button class="btn" :disabled="!scannerStatus.watchDir || scannerLoading" @click="handleScanNow">🔍 立即扫描一次</button>
      </div>
      <!-- 扫描结果 -->
      <div v-if="scanNowResult" class="scanner-result">
        <div style="font-weight: 600; margin-bottom: 8px;">扫描结果：发现 {{ scanNowResult.discovered_files }} 个新文件</div>
        <div v-if="scanNowResult.files && scanNowResult.files.length > 0" class="table-container">
          <table>
            <thead>
              <tr><th>文件名</th><th>类型</th><th>分类</th></tr>
            </thead>
            <tbody>
              <tr v-for="(f, i) in scanNowResult.files" :key="i">
                <td><span class="mono">{{ f.filename }}</span></td>
                <td><span class="tag tag-info">{{ f.file_type }}</span></td>
                <td>{{ f.classification?.report_type_label || '未识别' }}</td>
              </tr>
            </tbody>
          </table>
        </div>
        <div v-else style="color: var(--text-sub); font-size: 13px;">未发现符合条件的新文件（文件名需包含“年度报告”“中期报告”或“季度报告”任一关键词）</div>
      </div>
      <!-- 使用说明 -->
      <div class="scanner-help">
        <div style="font-weight: 600; margin-bottom: 6px;">使用说明</div>
        <ul>
          <li>文件名只需包含 <code>年度报告</code>、<code>中期报告</code> 或 <code>季度报告</code> 任一关键词即可被识别，例如 <code class="mono">华夏成长000001_2025年年度报告.docx</code>、<code class="mono">2026年中期报告_040008.pdf</code></li>
          <li>系统会自动提取文件名中的基金代码（4-8位数字）与年份（20XX）；季度报告未标明具体季度时默认按一季度处理</li>
          <li>基金代码需在系统中已登记，否则文件会被跳过</li>
          <li>已处理文件不会重复触发审核</li>
        </ul>
      </div>
    </div>

    <!-- 全局配置 -->
    <div v-if="activeTab === 'sysconfig'" class="card">
      <div class="card-header">
        <span class="card-title">全局配置</span>
      </div>
      <div class="form-container" style="padding: 20px;">
        <div class="form-group" style="max-width: 400px;">
          <label>UFA 勾稽容差</label>
          <input type="number" step="0.01" class="form-control" v-model="ufaTolerance" placeholder="默认 0.01">
          <div style="font-size: 12px; color: var(--text-sub); margin-top: 8px;">控制数值稽核比对时的最大允许误差范围。</div>
        </div>
        <div class="form-group" style="max-width: 400px; margin-top: 16px;">
          <label>统计分析 · 单份报告人工工时（小时）</label>
          <input type="number" step="0.01" min="0.01" class="form-control" v-model="analyticsManualHours" placeholder="默认 1.54">
          <div style="font-size: 12px; color: var(--text-sub); margin-top: 8px;">用于「节省工时 / 成本」测算；留空或非法值时回退默认 1.54。</div>
        </div>
        <div class="form-group" style="max-width: 400px; margin-top: 16px;">
          <label>统计分析 · 人工时薪（元/小时）</label>
          <input type="number" step="1" min="1" class="form-control" v-model="analyticsHourlyRate" placeholder="默认 550">
          <div style="font-size: 12px; color: var(--text-sub); margin-top: 8px;">用于折合金额；修改后统计分析页成本卡立即按新值计算。</div>
        </div>
        <div style="margin-top: 16px;">
          <button class="btn btn-primary" :disabled="configLoading" @click="handleSaveConfig">{{ configLoading ? '保存中...' : '保存' }}</button>
        </div>
      </div>
    </div>

    <!-- 审核通道 -->
    <div v-if="activeTab === 'channels'" class="card">
      <div class="card-header">
        <span class="card-title">审核通道</span>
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
          <div style="font-size: 12px; color: var(--text-sub); margin-top: 4px;">对已发现问题做 LLM 二次复核（并发 ≤5、超时 5 分钟）。全局总闸：关闭时任何审核都不做 LLM 复核。</div>
          <label style="display: flex; align-items: center; gap: 8px; margin-top: 8px; padding-left: 24px;">
            <input type="checkbox" v-model="channelLOndemand"> 允许审文机器人按需触发通道 L（独立于自动管线开关）
          </label>
        </div>
        <div style="margin-top: 16px;">
          <button class="btn btn-primary" :disabled="channelLoading" @click="handleSaveChannels">{{ channelLoading ? '保存中...' : '保存' }}</button>
        </div>
        <div style="font-size: 12px; color: var(--text-sub); margin-top: 8px;">开关保存后对下一次审核生效（批量管线与手动触发均受控）；进行中的任务不受影响。</div>
      </div>
    </div>

    <!-- 审文技能（通道 L 技能治理） -->
    <div v-if="activeTab === 'skills'" class="card">
      <div class="card-header">
        <span class="card-title">审文技能（通道 L）</span>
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

    <!-- 新增用户弹窗 -->
    <div v-if="showAddUserModal" class="modal-overlay active" @click.self="showAddUserModal = false">
      <div class="modal" style="width: 480px;">
        <div class="modal-header">👤 新增用户</div>
        <div class="modal-body">
          <div class="form-row">
            <label class="form-label">用户名</label>
            <input v-model="newUser.username" class="form-input" placeholder="登录用户名" />
          </div>
          <div class="form-row">
            <label class="form-label">姓名</label>
            <input v-model="newUser.name" class="form-input" placeholder="真实姓名" />
          </div>
          <div class="form-row">
            <label class="form-label">角色</label>
            <select v-model="newUser.role" class="form-select">
              <option value="admin">管理员</option>
              <option value="reviewer">复核人</option>
              <option value="submitter">提交人</option>
              <option value="auditor">审核人</option>
              <option value="observer">观察者</option>
            </select>
          </div>
          <div class="form-row">
            <label class="form-label">初始密码</label>
            <input v-model="newUser.password" type="password" class="form-input" placeholder="至少6位" />
          </div>
        </div>
        <div class="modal-footer">
          <button class="btn" @click="showAddUserModal = false">取消</button>
          <button class="btn btn-primary" :disabled="addingUser" @click="handleAddUser">{{ addingUser ? '创建中...' : '确认创建' }}</button>
        </div>
      </div>
    </div>

    <!-- 编辑用户弹窗 -->
    <div v-if="showEditUserModal" class="modal-overlay active" @click.self="showEditUserModal = false">
      <div class="modal" style="width: 480px;">
        <div class="modal-header">✏️ 编辑用户</div>
        <div class="modal-body" v-if="editingUser">
          <div class="form-row">
            <label class="form-label">用户名 <span class="required">*</span></label>
            <input
              v-model="editingUser.username"
              class="form-input"
              :class="{ 'input-error': editingUserErrors.username }"
              placeholder="3-50 个字符"
              maxlength="50"
            />
            <span v-if="editingUserErrors.username" class="form-error">{{ editingUserErrors.username }}</span>
          </div>
          <div class="form-row">
            <label class="form-label">姓名 <span class="required">*</span></label>
            <input
              v-model="editingUser.name"
              class="form-input"
              :class="{ 'input-error': editingUserErrors.name }"
              maxlength="50"
            />
            <span v-if="editingUserErrors.name" class="form-error">{{ editingUserErrors.name }}</span>
          </div>
          <div class="form-row">
            <label class="form-label">角色 <span class="required">*</span></label>
            <select v-model="editingUser.role" class="form-select">
              <option v-for="opt in ROLE_OPTIONS" :key="opt.value" :value="opt.value">{{ opt.label }}</option>
            </select>
          </div>
          <div class="form-row">
            <label class="form-label">状态</label>
            <select v-model="editingUser.status" class="form-select">
              <option>活跃</option>
              <option>未激活</option>
            </select>
          </div>
        </div>
        <div class="modal-footer">
          <button class="btn" @click="showEditUserModal = false" :disabled="editingUserSaving">取消</button>
          <button class="btn btn-primary" @click="handleEditUser" :disabled="editingUserSaving">
            {{ editingUserSaving ? '保存中...' : '保存' }}
          </button>
        </div>
      </div>
    </div>

    <!-- 数据源配置弹窗 -->
    <div v-if="showDsConfigModal" class="modal-overlay active" @click.self="showDsConfigModal = false">
      <div class="modal" style="width: 560px;">
        <div class="modal-header">🔌 数据源配置</div>
        <div class="modal-body" v-if="editingDs">
          <div class="form-row">
            <label class="form-label">名称</label>
            <input v-model="editingDs.name" class="form-input" placeholder="数据源名称" />
          </div>
          <div class="form-row">
            <label class="form-label">类型</label>
            <select v-model="editingDs.type" class="form-select">
              <option>REST API</option>
              <option>S3</option>
              <option>数据库</option>
              <option>消息队列</option>
            </select>
          </div>
          <div class="form-row">
            <label class="form-label">接入地址</label>
            <input v-model="editingDs.endpoint" class="form-input" placeholder="https://..." />
          </div>
          <div class="form-row">
            <label class="form-label">API Key</label>
            <input v-model="editingDs.apiKey" type="password" class="form-input" placeholder="sk-..." />
          </div>
          <div class="form-row">
            <label class="form-label">同步频率</label>
            <select v-model="editingDs.syncInterval" class="form-select">
              <option>实时</option>
              <option>1min</option>
              <option>5min</option>
              <option>10min</option>
              <option>30min</option>
              <option>1h</option>
            </select>
          </div>
          <div v-if="dsTestResult" class="ds-test-result" :class="dsTestResult.startsWith('✅') ? 'test-success' : 'test-fail'">
            {{ dsTestResult }}
          </div>
        </div>
        <div class="modal-footer">
          <button class="btn" @click="testDatasource(editingDs)" :disabled="testingDs">{{ testingDs ? '测试中...' : '🔍 测试连接' }}</button>
          <div style="flex:1"></div>
          <button class="btn" @click="showDsConfigModal = false">取消</button>
          <button class="btn btn-primary" @click="saveDsConfig">保存配置</button>
        </div>
      </div>
    </div>

    <!-- 文件夹扫描配置弹窗 -->
    <div v-if="showScannerConfigModal" class="modal-overlay active" @click.self="showScannerConfigModal = false">
      <div class="modal" style="width: 560px;">
        <div class="modal-header">⚙️ 配置扫描器</div>
        <div class="modal-body">
          <div class="form-row">
            <label class="form-label">监控目录 <span style="color: #EF4444;">*</span></label>
            <input v-model="scannerConfig.watchDir" class="form-input" placeholder="/path/to/watch" />
            <span style="font-size: 11px; color: var(--text-sub);">扫描器将监控此目录下的 Word/PDF 文件</span>
          </div>
          <div class="form-row">
            <label class="form-label">目标目录 <span style="color: #EF4444;">*</span></label>
            <input v-model="scannerConfig.targetDir" class="form-input" placeholder="/path/to/target" />
            <span style="font-size: 11px; color: var(--text-sub);">扫描到的文件将搬运至此目录，搬运成功后自动删除监控目录中的源文件</span>
          </div>
          <div class="form-row">
            <label class="form-label">扫描间隔（秒）</label>
            <select v-model.number="scannerConfig.intervalSeconds" class="form-select">
              <option :value="30">30秒</option>
              <option :value="60">60秒</option>
              <option :value="120">2分钟</option>
              <option :value="300">5分钟</option>
              <option :value="600">10分钟</option>
            </select>
          </div>
        </div>
        <div class="modal-footer">
          <button class="btn" @click="showScannerConfigModal = false">取消</button>
          <button class="btn btn-primary" :disabled="scannerLoading" @click="handleConfigureScanner">{{ scannerLoading ? '保存中...' : '保存配置' }}</button>
        </div>
      </div>
    </div>

    <!-- 页面配置管理 -->
    <div v-if="activeTab === 'pageconfig'" class="card">
      <div class="card-header" style="display: flex; justify-content: space-between; align-items: center; gap: 12px;">
        <span class="card-title">页面配置管理</span>
        <div style="display: flex; gap: 8px; align-items: center;">
          <select
            v-model="pageConfigPageKey"
            class="form-select"
            style="width: auto; min-width: 160px;"
            @change="loadPageModules"
          >
            <option value="rules_engine">规则引擎</option>
            <option value="analytics">统计分析</option>
          </select>
          <button class="btn btn-primary" @click="showAddModuleModal = true">➕ 新增模块</button>
        </div>
      </div>

      <div v-if="loadingPageModules" class="loading" style="padding: 40px; text-align: center;">正在加载模块配置...</div>
      <div v-else-if="pageConfigError" class="error-msg" style="padding: 20px; color: var(--danger-color); text-align: center;">{{ pageConfigError }}</div>
      <div v-else class="table-container">
        <table class="data-table">
          <thead>
            <tr>
              <th>显示名称</th>
              <th>模块 Key</th>
              <th>父级 Key</th>
              <th>图标</th>
              <th>规则类型</th>
              <th>排序号</th>
              <th>状态</th>
              <th width="220">操作</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="(mod, index) in pageModules" :key="mod.id">
              <td>{{ mod.displayName }}</td>
              <td><code>{{ mod.moduleKey }}</code></td>
              <td><code v-if="mod.parentKey">{{ mod.parentKey }}</code><span v-else class="text-sub">—</span></td>
              <td>{{ mod.icon || '—' }}</td>
              <td><span v-if="mod.ruleKind" class="badge">{{ mod.ruleKind }}</span><span v-else class="text-sub">—</span></td>
              <td>{{ mod.sortOrder }}</td>
              <td>
                <span class="status-badge" :class="mod.isActive ? 'success' : 'inactive'">
                  {{ mod.isActive ? '启用' : '停用' }}
                </span>
              </td>
              <td>
                <button class="btn btn-sm" @click="openEditModule(mod)">编辑</button>
                <button class="btn btn-sm btn-danger" style="margin-left: 8px;" @click="handleDeleteModule(mod)">删除</button>
                <button class="btn btn-sm" style="margin-left: 8px;" :disabled="index === 0" @click="moveModule(index, -1)">▲</button>
                <button class="btn btn-sm" style="margin-left: 4px;" :disabled="index === pageModules.length - 1" @click="moveModule(index, 1)">▼</button>
              </td>
            </tr>
            <tr v-if="pageModules.length === 0">
              <td colspan="8" style="text-align: center; padding: 20px; color: var(--text-sub);">暂无模块配置</td>
            </tr>
          </tbody>
        </table>
      </div>
    </div>

    <!-- 新增模块弹窗 -->
    <div v-if="showAddModuleModal" class="modal-overlay active" @click.self="showAddModuleModal = false">
      <div class="modal" style="width: 500px;">
        <div class="modal-header">➕ 新增页面模块</div>
        <div class="modal-body">
          <div class="form-row">
            <label class="form-label">模块 Key <span class="required">*</span></label>
            <input v-model="newModule.moduleKey" class="form-input" placeholder="如: extraction" />
          </div>
          <div class="form-row">
            <label class="form-label">显示名称 <span class="required">*</span></label>
            <input v-model="newModule.displayName" class="form-input" placeholder="如: 数据提取" />
          </div>
          <div class="form-row">
            <label class="form-label">父级 Key</label>
            <input v-model="newModule.parentKey" class="form-input" placeholder="选填，子模块对应的父级" />
          </div>
          <div class="form-row">
            <label class="form-label">图标</label>
            <input v-model="newModule.icon" class="form-input" placeholder="如: 📊" />
          </div>
          <div class="form-row">
            <label class="form-label">规则类型 (ruleKind)</label>
            <input v-model="newModule.ruleKind" class="form-input" placeholder="如: extraction_rule" />
          </div>
          <div class="form-row">
            <label class="form-label">排序号</label>
            <input type="number" v-model="newModule.sortOrder" class="form-input" />
          </div>
        </div>
        <div class="modal-footer">
          <button class="btn" @click="showAddModuleModal = false">取消</button>
          <button class="btn btn-primary" :disabled="!newModule.moduleKey || !newModule.displayName" @click="handleAddModule">保存</button>
        </div>
      </div>
    </div>

    <!-- 编辑模块弹窗 -->
    <div v-if="showEditModuleModal" class="modal-overlay active" @click.self="showEditModuleModal = false">
      <div class="modal" style="width: 500px;">
        <div class="modal-header">✏️ 编辑模块</div>
        <div class="modal-body" v-if="editingModule">
          <div class="form-row">
            <label class="form-label">模块 Key</label>
            <input :value="editingModule.moduleKey" class="form-input" disabled />
          </div>
          <div class="form-row">
            <label class="form-label">显示名称 <span class="required">*</span></label>
            <input v-model="editingModule.displayName" class="form-input" />
          </div>
          <div class="form-row">
            <label class="form-label">图标</label>
            <input v-model="editingModule.icon" class="form-input" />
          </div>
          <div class="form-row">
            <label class="form-label">规则类型 (ruleKind)</label>
            <input v-model="editingModule.ruleKind" class="form-input" />
          </div>
          <div class="form-row">
            <label class="form-label">排序号</label>
            <input type="number" v-model="editingModule.sortOrder" class="form-input" />
          </div>
          <div class="form-row" style="display: flex; align-items: center; margin-top: 10px;">
            <input type="checkbox" v-model="editingModule.isActive" id="mod-active" />
            <label for="mod-active" style="margin-left: 8px;">启用模块</label>
          </div>
        </div>
        <div class="modal-footer">
          <button class="btn" @click="showEditModuleModal = false">取消</button>
          <button class="btn btn-primary" @click="handleEditModule">更新</button>
        </div>
      </div>
    </div>

    <!-- 字典维护弹窗 -->
    <div v-if="showDictModal" class="modal-overlay active" @click.self="showDictModal = false">
      <div class="modal" style="width: 720px;">
        <div class="modal-header">📚 字典维护</div>
        <div class="modal-body">
          <!-- 字典类型切换 -->
          <div class="dict-tabs">
            <button
              class="dict-tab"
              :class="{ active: dictActiveTab === 'role' }"
              @click="switchDictTab('role')"
            >角色</button>
            <button
              class="dict-tab"
              :class="{ active: dictActiveTab === 'data_scope' }"
              @click="switchDictTab('data_scope')"
            >数据权限范围</button>
          </div>

          <!-- 新增/编辑表单 -->
          <div v-if="dictEditing || !dictIsEditing" class="dict-form-card">
            <div class="dict-form-title">{{ dictIsEditing ? '✏️ 编辑字典项' : '➕ 新增字典项' }} — {{ DICT_TYPE_LABELS[dictActiveTab] }}</div>
            <div class="form-row">
              <label class="form-label">编码 <span class="required">*</span></label>
              <input
                v-model="dictForm.code"
                class="form-input"
                :class="{ 'input-error': dictErrors.code }"
                placeholder="存储值，如 admin / all"
                maxlength="64"
              />
              <span v-if="dictErrors.code" class="form-error">{{ dictErrors.code }}</span>
            </div>
            <div class="form-row">
              <label class="form-label">标签 <span class="required">*</span></label>
              <input
                v-model="dictForm.label"
                class="form-input"
                :class="{ 'input-error': dictErrors.label }"
                placeholder="显示文本，如 管理员 / 全部基金"
                maxlength="64"
              />
              <span v-if="dictErrors.label" class="form-error">{{ dictErrors.label }}</span>
            </div>
            <div class="form-row">
              <label class="form-label">排序号</label>
              <input type="number" v-model="dictForm.sort_order" class="form-input" />
            </div>
            <div class="form-row" style="display: flex; align-items: center;">
              <input type="checkbox" v-model="dictForm.is_active" id="dict-active" />
              <label for="dict-active" style="margin-left: 8px;">启用</label>
            </div>
            <div class="form-row" style="display: flex; gap: 8px; margin-top: 10px;">
              <button class="btn" @click="cancelDictForm" :disabled="dictSaving">取消</button>
              <button class="btn btn-primary" @click="handleSaveDict" :disabled="dictSaving">
                {{ dictSaving ? '保存中...' : '保存' }}
              </button>
            </div>
          </div>

          <!-- 新增按钮（列表模式） -->
          <div v-if="!dictEditing && dictIsEditing" style="margin-bottom: 12px;">
            <button class="btn btn-primary" @click="startAddDict">+ 新增字典项</button>
          </div>

          <!-- 字典列表 -->
          <div v-if="dictLoading" style="text-align: center; padding: 30px; color: var(--text-sub);">加载中...</div>
          <div v-else class="table-container">
            <table>
              <thead>
                <tr>
                  <th style="width: 50px;">排序</th>
                  <th>编码</th>
                  <th>标签</th>
                  <th style="width: 80px;">状态</th>
                  <th style="width: 140px;">操作</th>
                </tr>
              </thead>
              <tbody>
                <tr v-if="dictItems.length === 0">
                  <td colspan="5" style="text-align: center; color: var(--text-sub); padding: 30px;">暂无字典数据</td>
                </tr>
                <tr v-for="item in dictItems" :key="item.id">
                  <td>{{ item.sort_order }}</td>
                  <td><span class="mono">{{ item.code }}</span></td>
                  <td>{{ item.label }}</td>
                  <td>
                    <span :class="item.is_active ? 'tag tag-success' : 'tag tag-skip'">
                      {{ item.is_active ? '启用' : '停用' }}
                    </span>
                  </td>
                  <td>
                    <button class="btn btn-sm" @click="startEditDict(item)" :disabled="!!dictEditing">编辑</button>
                    <button class="btn btn-sm" style="margin-left: 4px; color: var(--danger, #EF4444);" @click="dictDeleteTarget = item" :disabled="!!dictEditing">删除</button>
                  </td>
                </tr>
              </tbody>
            </table>
          </div>
        </div>
        <div class="modal-footer">
          <button class="btn" @click="showDictModal = false">关闭</button>
        </div>
      </div>
    </div>

    <!-- 字典删除确认弹窗 -->
    <div v-if="dictDeleteTarget" class="modal-overlay active" @click.self="dictDeleteTarget = null">
      <div class="modal" style="width: 400px;">
        <div class="modal-header">⚠️ 确认删除</div>
        <div class="modal-body">
          <p>确定要删除字典项 <strong>{{ dictDeleteTarget.label }}</strong>（编码：{{ dictDeleteTarget.code }}）吗？</p>
          <p style="color: var(--text-sub); font-size: 13px; margin-top: 8px;">删除后不可恢复，已使用该字典值的记录不受影响。</p>
        </div>
        <div class="modal-footer">
          <button class="btn" @click="dictDeleteTarget = null">取消</button>
          <button class="btn btn-primary" style="background: var(--danger, #EF4444);" @click="handleDeleteDict">确认删除</button>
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

.ds-status {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 12px;
}

.form-row {
  display: flex;
  flex-direction: column;
  gap: 4px;
  margin-bottom: 12px;
}

.form-label {
  font-size: 12px;
  font-weight: 500;
  color: var(--text-sub);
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

.ds-test-result {
  padding: 8px 12px;
  border-radius: 6px;
  font-size: 12px;
  font-weight: 500;
  margin-top: 4px;
}

.test-success {
  background: #F0FDF4;
  color: #15803D;
}

.test-fail {
  background: #FEF2F2;
  color: #B91C1C;
}

.scanner-status-bar {
  display: flex;
  gap: 24px;
  padding: 16px;
  background: #F8FAFC;
  border-radius: 8px;
  margin-bottom: 16px;
}

.scanner-stat {
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.scanner-stat-label {
  font-size: 11px;
  color: var(--text-sub);
  font-weight: 500;
}

.scanner-stat-value {
  font-size: 14px;
  font-weight: 600;
  display: flex;
  align-items: center;
  gap: 6px;
}

.status-dot.idle {
  width: 8px;
  height: 8px;
  border-radius: 50%;
  background: #D1D5DB;
  display: inline-block;
}

.scanner-actions {
  display: flex;
  gap: 8px;
  margin-bottom: 16px;
}

.btn-success {
  background: #10B981;
  color: white;
  border-color: #10B981;
}

.btn-success:hover:not(:disabled) {
  background: #059669;
  border-color: #059669;
}

.btn-danger {
  background: #EF4444;
  color: white;
  border-color: #EF4444;
}

.btn-danger:hover:not(:disabled) {
  background: #DC2626;
  border-color: #DC2626;
}

.btn-danger-text {
  color: #EF4444;
}

.btn-danger-text:hover:not(:disabled) {
  color: #DC2626;
  background: #FEF2F2;
}

.scanner-result {
  padding: 12px 16px;
  background: #F0FDF4;
  border: 1px solid #BBF7D0;
  border-radius: 8px;
  margin-bottom: 16px;
}

.scanner-help {
  padding: 12px 16px;
  background: #FFFBEB;
  border: 1px solid #FDE68A;
  border-radius: 8px;
  font-size: 13px;
  color: #92400E;
}

.scanner-help ul {
  margin: 4px 0 0 0;
  padding-left: 20px;
}

.scanner-help li {
  margin-bottom: 4px;
}

.scanner-help code {
  background: #FEF3C7;
  padding: 1px 4px;
  border-radius: 3px;
  font-size: 12px;
}

.required {
  color: var(--danger, #EF4444);
  margin-left: 2px;
}

.input-error {
  border-color: var(--danger, #EF4444) !important;
  background-color: #FEF2F2;
}

.form-error {
  display: block;
  margin-top: 4px;
  color: var(--danger, #EF4444);
  font-size: 12px;
}

.dict-tabs {
  display: flex;
  gap: 4px;
  margin-bottom: 16px;
  border-bottom: 1px solid var(--border, #E5E7EB);
}

.dict-tab {
  padding: 8px 16px;
  border: none;
  background: none;
  cursor: pointer;
  font-size: 14px;
  color: var(--text-sub, #6B7280);
  border-bottom: 2px solid transparent;
  transition: all 0.2s;
}

.dict-tab.active {
  color: var(--primary, #3B82F6);
  border-bottom-color: var(--primary, #3B82F6);
  font-weight: 500;
}

.dict-form-card {
  background: var(--bg-secondary, #F9FAFB);
  border: 1px solid var(--border, #E5E7EB);
  border-radius: 8px;
  padding: 16px;
  margin-bottom: 16px;
}

.dict-form-title {
  font-size: 14px;
  font-weight: 500;
  margin-bottom: 12px;
  color: var(--text-main, #1F2937);
}

</style>
