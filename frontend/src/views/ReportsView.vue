<script setup lang="ts">
/**
 * 报告中心
 * 增强版：完整筛选栏 + 表格多列 + 分页 + 批量上传弹窗（含拖拽+上传队列+进度）
 * 已对接真实 API
 */
import { ref, onMounted, watch } from 'vue'
import { useRouter } from 'vue-router'
import { listReports, listReportPeriodYears, uploadReports, exportReports, downloadReport, triggerAudit, getTaskProgress, clearAllData, deleteReport } from '@/api/report'
import { uploadAccountFiles, listAccountFields, clearAccountFields } from '@/api/accountData'
import { uploadAuditFiles, listAuditFields, clearAuditFields, downloadAuditExport } from '@/api/auditData'
import { useAuditStore } from '@/stores/audit'
import { useAppStore } from '@/stores/app'
import { useQuickPagination } from '@/composables/useQuickPagination'
import { inject } from 'vue'

const router = useRouter()
const toast: any = inject('toast')
const appStore = useAppStore()

const showAccountModal = ref(false)
const accountReport = ref<any>(null)
const accountFiles = ref<File[]>([])
const accountFields = ref<{ key: string; raw_value: string; numeric_value: number | null }[]>([])
const accountUploading = ref(false)
const accountFileInputRef = ref<HTMLInputElement | null>(null)

const showAuditModal = ref(false)
const auditReport = ref<any>(null)
const auditFiles = ref<File[]>([])
const auditFileResults = ref<{ filename: string; fund_code: string; fund_matched: boolean | null; ambiguous_alerts: string[]; unmatched_sheets: string[] }[]>([])
const auditFields = ref<{ key: string; raw_value: string; numeric_value: number | null }[]>([])
const auditUploading = ref(false)
const auditFileInputRef = ref<HTMLInputElement | null>(null)

const showUploadModal = ref(false)
const currentPage = ref(1)
const pageSize = ref(10)
const loading = ref(false)

const filters = ref({
  type: '',
  status: '',
  fundCode: '',
  period: '',
  fundType: '',
  issueLevel: '',
})

const reports = ref<any[]>([])
const total = ref(0)

// 报告期筛选：年份选项由后端按库中实际数据动态生成，随数据增加自动扩展
const periodYears = ref<number[]>([])

async function loadPeriodYears() {
  try {
    periodYears.value = await listReportPeriodYears()
  } catch {
    // 获取失败回退到当前支持的年份范围，不影响列表主流程
    periodYears.value = [2026, 2025, 2024, 2023]
  }
}

const selectAll = ref(false)

// 版本链展示
const versionChain = ref<any[]>([])

function toggleVersionChain(reportId: string) {
  if (versionChain.value.includes(reportId)) {
    versionChain.value = versionChain.value.filter(id => id !== reportId)
  } else {
    versionChain.value.push(reportId)
  }
}

function toggleSelectAll() {
  reports.value.forEach(r => r.selected = selectAll.value)
  selectedCount.value = reports.value.filter(r => r.selected).length
}

const selectedCount = ref(0)
function checkSelection() {
  selectedCount.value = reports.value.filter(r => r.selected).length
}

function statusClass(status: string) {
  const map: Record<string, string> = {
    '待审核': 'tag-info',
    '待提取': 'tag-info',
    '审核中': 'tag-warning',
    '待复核': 'tag-warning',
    '审核完成': 'tag-success',
    '已完成': 'tag-success',
    '已归档': 'tag-skip',
  }
  return map[status] || 'tag-skip'
}

function reportTypeLabel(type: string) {
  const map: Record<string, string> = {
    annual: '年报',
    semi: '中报',
    q1: '季报',
    q2: '季报',
    q3: '季报',
    q4: '季报',
  }
  return map[type] || type
}

function versionClass(version: string) {
  const map: Record<string, string> = {
    '初稿': 'tag-info',
    '修改稿': 'tag-warning',
    '终稿': 'tag-success',
  }
  return map[version] || 'tag-skip'
}

async function loadReports() {
  loading.value = true
  // 并行刷新年份选项：报告增删后筛选选项自动同步（不阻塞列表加载）
  loadPeriodYears()
  try {
    const params: any = {
      page: currentPage.value,
      pageSize: pageSize.value,
    }
    if (filters.value.status) params.status = filters.value.status
    if (filters.value.type) params.reportType = filters.value.type
    if (filters.value.fundCode) params.fundCode = filters.value.fundCode
    if (filters.value.fundType) params.fundType = filters.value.fundType
    if (filters.value.issueLevel) params.issueLevel = filters.value.issueLevel
    if (filters.value.period) params.period = filters.value.period
    const data = await listReports(params)
    reports.value = data.items.map(r => ({
      ...r,
      fundName: r.fund?.name || '未知基金',
      fundCode: r.fund?.code || '—',
      issues: r.issueSummary || { danger: 0, warning: 0, info: 0 },
      progress: ['审核完成', '已完成'].includes(r.status) ? 100
        : r.status === '待复核' ? 90
        : r.status === '审核中' ? 70
        : r.status === '待提取' ? 40
        : 0,
      handler: r.handler || '—',
      selected: false,
    }))
    total.value = data.total
    selectedCount.value = 0
  } catch (e) {
    console.error('加载报告列表失败', e)
  } finally {
    loading.value = false
  }
}

onMounted(() => {
  loadPeriodYears()
  loadReports()
})

// 下拉筛选统一监听：任一变化重置到第一页并重新查询（fundCode 输入框由 查询/回车 触发）
watch(
  () => [
    filters.value.status,
    filters.value.type,
    filters.value.fundType,
    filters.value.issueLevel,
    filters.value.period,
  ],
  () => {
    currentPage.value = 1
    loadReports()
  },
)

function goToAudit(reportId: string) {
  router.push(`/audit?reportId=${reportId}`)
}

function changePage(page: number) {
  reportPagination.goToPage(page)
}

// 快捷分页：9 个连续页码按钮 + 可点击省略号
const reportPagination = useQuickPagination({
  total,
  currentPage,
  pageSize,
  loading,
  onLoad: () => loadReports(),
})
const { totalPages: reportTotalPages, pageNumbers: reportPageNumbers, handleGap: handleReportGap } = reportPagination

// ---- 上传功能 ----
interface UploadItem {
  file: File
  status: 'pending' | '上传中' | '识别成功' | '识别失败'
}

const uploadQueue = ref<UploadItem[]>([])
const uploading = ref(false)
const fileInputRef = ref<HTMLInputElement | null>(null)

function handleFileDrop(e: DragEvent) {
  e.preventDefault()
  const files = e.dataTransfer?.files
  if (files) addFilesToQueue(files)
}

function handleFileSelect(e: Event) {
  const input = e.target as HTMLInputElement
  if (input.files) addFilesToQueue(input.files)
  input.value = ''
}

function addFilesToQueue(fileList: FileList) {
  for (let i = 0; i < fileList.length; i++) {
    const file = fileList[i]
    if (file.size > 50 * 1024 * 1024) {
      toast?.error?.(`${file.name} 超过50MB限制`)
      continue
    }
    if (!file.name.endsWith('.pdf') && !file.name.endsWith('.docx') && !file.name.endsWith('.xlsx')) {
      toast?.error?.(`${file.name} 格式不支持，仅支持 PDF/DOCX/XLSX`)
      continue
    }
    if (uploadQueue.value.some(u => u.file.name === file.name)) continue
    uploadQueue.value.push({ file, status: 'pending' })
  }
}

function removeFromQueue(index: number) {
  uploadQueue.value.splice(index, 1)
}

async function startUpload() {
  if (uploadQueue.value.length === 0) return
  uploading.value = true
  try {
    const files = uploadQueue.value.map(u => u.file)
    await uploadReports(files, (fileName, status) => {
      const item = uploadQueue.value.find(u => u.file.name === fileName)
      if (item) item.status = status as any
    })
    const successCount = uploadQueue.value.filter(u => u.status === '识别成功').length
    const failCount = uploadQueue.value.filter(u => u.status === '识别失败').length
    if (successCount > 0) toast?.success?.(`成功上传 ${successCount} 份报告`)
    if (failCount > 0) toast?.error?.(`${failCount} 份报告上传失败`)
    uploadQueue.value = []
    showUploadModal.value = false
    loadReports()
  } catch (e) {
    toast?.error?.('上传失败，请重试')
  } finally {
    uploading.value = false
  }
}

// ---- 导出功能 ----
const exporting = ref(false)
async function handleExport() {
  exporting.value = true
  try {
    const blob = await exportReports({
      status: filters.value.status || undefined,
      format: 'xlsx',
    })
    const url = URL.createObjectURL(blob)
    const a = document.createElement('a')
    a.href = url
    a.download = `报告列表_${new Date().toISOString().slice(0, 10)}.xlsx`
    a.click()
    URL.revokeObjectURL(url)
    toast?.success?.('导出成功')
  } catch (e) {
    toast?.error?.('导出失败')
  } finally {
    exporting.value = false
  }
}

// ---- 下载单个报告 ----
const downloadingId = ref('')
async function handleDownload(reportId: string, fundName: string) {
  downloadingId.value = reportId
  try {
    const blob = await downloadReport(reportId)
    const url = URL.createObjectURL(blob)
    const a = document.createElement('a')
    a.href = url
    a.download = `${fundName}_审核报告.pdf`
    a.click()
    URL.revokeObjectURL(url)
    toast?.success?.('下载已开始')
  } catch (e) {
    toast?.error?.('下载失败，请稍后重试')
  } finally {
    downloadingId.value = ''
  }
}

// ---- 触发审核 ----
const auditingIds = ref<string[]>([])

async function handleTriggerAudit(reportId: string) {
  auditingIds.value.push(reportId)
  try {
    const result = await triggerAudit(reportId, { forceRerun: true })
    toast?.success?.('审核任务已启动')
    // 立即更新本行状态为"审核中"
    const report = reports.value.find(r => r.id === reportId)
    if (report) {
      report.status = '审核中'
      report.progress = 50
    }
    void appStore.refreshAuditingCount()
    pollTaskProgress(result.task_id)
  } catch (e: any) {
    const msg = e?.response?.data?.message || e?.response?.data?.detail || '触发审核失败'
    toast?.error?.(msg)
  } finally {
    auditingIds.value = auditingIds.value.filter(id => id !== reportId)
  }
}

async function pollTaskProgress(taskId: string) {
  let attempts = 0
  const maxAttempts = 120
  const poll = async () => {
    try {
      const progress = await getTaskProgress(taskId)
      if (progress.status === 'completed') {
        loadReports()
        void appStore.refreshAuditingCount()
        toast?.success?.('审核完成')
        return
      }
      if (progress.status === 'failed') {
        loadReports()
        void appStore.refreshAuditingCount()
        toast?.error?.(`审核失败: ${progress.error || '未知错误'}`)
        return
      }
      attempts++
      if (attempts < maxAttempts) {
        setTimeout(poll, 5000)
      } else {
        loadReports()
      }
    } catch {
      attempts++
      if (attempts < maxAttempts) {
        setTimeout(poll, 5000)
      }
    }
  }
  setTimeout(poll, 3000)
}

// ---- 批量触发审核 ----
const batchAuditing = ref(false)

async function handleBatchAudit() {
  const selected = reports.value.filter(r => r.selected && (r.status === '待审核' || r.status === '审核中'))
  if (selected.length === 0) {
    toast?.error?.('请先选择待审核的报告')
    return
  }
  batchAuditing.value = true
  let successCount = 0
  let failCount = 0
  for (const r of selected) {
    try {
      await triggerAudit(r.id, { forceRerun: true })
      successCount++
    } catch {
      failCount++
    }
  }
  batchAuditing.value = false
  if (successCount > 0) {
    toast?.success?.(`已启动 ${successCount} 份报告审核`)
    void appStore.refreshAuditingCount()
  }
  if (failCount > 0) toast?.error?.(`${failCount} 份报告启动失败`)
  // 延迟刷新列表
  setTimeout(loadReports, 3000)
}

// ---- 删除单个报告 ----
const showDeleteModal = ref(false)
const deletingReportId = ref('')
const deletingReportName = ref('')
const deleting = ref(false)

function handleDeleteClick(report: any) {
  deletingReportId.value = report.id
  deletingReportName.value = `${report.fundName} (${report.fundCode}) - ${reportTypeLabel(report.reportType)}`
  showDeleteModal.value = true
}

async function handleDeleteConfirm() {
  if (!deletingReportId.value) return
  deleting.value = true
  try {
    const result = await deleteReport(deletingReportId.value)
    if (result.success) {
      toast?.success?.(result.message || '删除成功')
      showDeleteModal.value = false
      await loadReports()
    } else {
      toast?.error?.(result.message || '删除失败')
    }
  } catch (e: any) {
    const status = e?.response?.status
    if (status === 404) {
      toast?.error?.('报告不存在或已被删除')
    } else if (status === 403) {
      toast?.error?.('权限不足，仅管理员和复核员可执行删除操作')
    } else {
      const msg = e?.response?.data?.detail?.message || e?.response?.data?.message || '删除失败，请稍后重试'
      toast?.error?.(msg)
    }
  } finally {
    deleting.value = false
  }
}

function handleDeleteCancel() {
  showDeleteModal.value = false
  deletingReportId.value = ''
  deletingReportName.value = ''
}

// ---- 清空全部数据 ----
const showClearConfirm = ref(false)
const clearConfirmText = ref('')
const clearing = ref(false)
const auditStore = useAuditStore()

function handleClearAllClick() {
  clearConfirmText.value = ''
  showClearConfirm.value = true
}

async function handleClearAllConfirm() {
  if (clearConfirmText.value !== '确认清空') {
    toast?.error?.('请输入"确认清空"以继续')
    return
  }
  clearing.value = true
  try {
    const result = await clearAllData()
    if (result.success) {
      toast?.success?.(result.message)
      // 重置审核工作台状态
      auditStore.resetState()
      // 重置分页并刷新列表
      currentPage.value = 1
      await loadReports()
    } else {
      toast?.error?.(result.message || '清空失败')
    }
  } catch (e: any) {
    const status = e?.response?.status
    if (status === 403) {
      toast?.error?.('权限不足，仅管理员可执行清空操作')
    } else {
      const msg = e?.response?.data?.detail?.message || e?.response?.data?.message || '清空数据失败'
      toast?.error?.(msg)
    }
  } finally {
    clearing.value = false
    showClearConfirm.value = false
  }
}

async function openAccountModal(row: any) {
  accountReport.value = row
  showAccountModal.value = true
  try {
    const data = await listAccountFields(row.id)
    accountFields.value = data.fields
  } catch (err: any) {
    showAccountModal.value = false
    toast?.error?.(err?.response?.data?.detail || '获取账务字段失败')
  }
}

function onAccountFilesChange(e: Event) {
  const input = e.target as HTMLInputElement
  accountFiles.value = input.files ? Array.from(input.files) : []
}

async function doUploadAccount() {
  if (!accountReport.value || accountFiles.value.length === 0) return
  accountUploading.value = true
  let result
  try {
    result = await uploadAccountFiles(accountReport.value.id, accountFiles.value)
  } catch (err: any) {
    toast?.error?.(err?.response?.data?.detail || '账务数据上传失败')
    accountUploading.value = false
    return
  }
  const recon = result.accounting_recon
  toast?.success?.(
    `提取 ${result.fields_persisted} 个账务字段` +
    (recon ? `；账务勾稽 ${recon.rules_passed}/${recon.rules_total} 通过` : '')
  )
  if (result.accounting_recon_error) {
    toast?.warning?.(`上传成功，但账务勾稽失败：${result.accounting_recon_error}`)
  }
  if (result.errors.length) toast?.error?.(result.errors.join('；'))

  try {
    const data = await listAccountFields(accountReport.value.id)
    accountFields.value = data.fields
  } catch (err: any) {
    toast?.error?.(err?.response?.data?.detail || '账务字段刷新失败')
  } finally {
    accountUploading.value = false
  }

  accountFiles.value = []
  if (accountFileInputRef.value) accountFileInputRef.value.value = ''
}

async function doClearAccount() {
  if (!accountReport.value) return
  try {
    await clearAccountFields(accountReport.value.id)
    accountFields.value = []
    toast?.success?.('已清空账务数据')
  } catch (err: any) {
    toast?.error?.(err?.response?.data?.detail || '清空账务数据失败')
  }
}

async function openAuditModal(row: any) {
  auditReport.value = row
  showAuditModal.value = true
  auditFileResults.value = []
  try {
    const data = await listAuditFields(row.id)
    auditFields.value = data.fields
  } catch (err: any) {
    showAuditModal.value = false
    const detail = err?.response?.data?.detail
    const msg = detail?.message || detail || err?.response?.data?.message || '获取审计字段失败'
    toast?.error?.(msg)
  }
}

function onAuditFilesChange(e: Event) {
  const input = e.target as HTMLInputElement
  auditFiles.value = input.files ? Array.from(input.files) : []
}

async function doUploadAudit() {
  if (!auditReport.value || auditFiles.value.length === 0) return
  auditUploading.value = true
  let result
  try {
    result = await uploadAuditFiles(auditReport.value.id, auditFiles.value)
  } catch (err: any) {
    const detail = err?.response?.data?.detail
    const msg = detail?.message || detail || err?.response?.data?.message || '审计报告上传失败'
    toast?.error?.(msg)
    auditUploading.value = false
    return
  }
  const recon = result.audit_recon
  toast?.success?.(
    `提取 ${result.fields_persisted} 个审计字段` +
    (recon ? `；审计勾稽 ${recon.rules_passed}/${recon.rules_total} 通过` : '')
  )
  if (result.audit_recon_error) {
    toast?.warning?.(`上传成功，但审计勾稽失败：${result.audit_recon_error}`)
  }
  auditFileResults.value = result.files || []

  try {
    const data = await listAuditFields(auditReport.value.id)
    auditFields.value = data.fields
  } catch (err: any) {
    const detail = err?.response?.data?.detail
    const msg = detail?.message || detail || err?.response?.data?.message || '审计字段刷新失败'
    toast?.error?.(msg)
  } finally {
    auditUploading.value = false
  }

  auditFiles.value = []
  if (auditFileInputRef.value) auditFileInputRef.value.value = ''
}

async function doClearAudit() {
  if (!auditReport.value) return
  try {
    await clearAuditFields(auditReport.value.id)
    auditFields.value = []
    auditFileResults.value = []
    toast?.success?.('已清空审计数据')
  } catch (err: any) {
    const detail = err?.response?.data?.detail
    const msg = detail?.message || detail || err?.response?.data?.message || '清空审计数据失败'
    toast?.error?.(msg)
  }
}

async function doDownloadAudit(kind: 'fields' | 'raw' | 'selective' | 'compress') {
  if (!auditReport.value) return
  try {
    await downloadAuditExport(auditReport.value.id, kind)
  } catch (err: any) {
    const status = err?.response?.status
    const detail = err?.response?.data?.detail
    const msg = status === 404
      ? '尚未上传'
      : detail?.message || detail || err?.response?.data?.message || '导出失败'
    toast?.error?.(msg)
  }
}
</script>

<template>
  <div class="reports-page">
    <div class="card">
      <div class="card-header">
        <span class="card-title">报告列表</span>
        <div class="action-btns">
          <button class="btn btn-sm" :disabled="selectedCount === 0 || batchAuditing" @click="handleBatchAudit">{{ batchAuditing ? '审核中...' : `🔍 批量审核 (${selectedCount})` }}</button>
          <button class="btn" :disabled="exporting" @click="handleExport">{{ exporting ? '导出中...' : '📊 导出列表' }}</button>
          <button class="btn btn-primary" @click="showUploadModal = true">📥 批量上传</button>
          <button class="btn btn-danger" @click="handleClearAllClick">🗑️ 清空数据</button>
        </div>
      </div>

      <div class="filter-bar">
        <input v-model="filters.fundCode" type="text" placeholder="搜索基金代码/名称..." class="filter-input" @keyup.enter="loadReports" />
        <select v-model="filters.type">
          <option value="">全部类型</option>
          <option value="quarterly">季报</option>
          <option value="semi">半年报</option>
          <option value="annual">年报</option>
        </select>
        <select v-model="filters.fundType">
          <option value="">全部基金类型</option>
          <option>主动权益</option><option>债券型</option><option>被动指数</option><option>货币型</option><option>QDII</option><option>FOF</option>
        </select>
        <select v-model="filters.status">
          <option value="">全部状态</option>
          <option>待提取</option>
          <option>待审核</option>
          <option>审核中</option>
          <option>待复核</option>
          <option>审核完成</option>
          <option>已完成</option>
          <option>已归档</option>
        </select>
        <select v-model="filters.issueLevel">
          <option value="">全部问题等级</option>
          <option value="danger">严重</option><option value="warning">警告</option><option value="info">提示</option><option value="none">无问题</option>
        </select>
        <select v-model="filters.period">
          <option value="">全部报告期</option>
          <option v-for="y in periodYears" :key="y" :value="String(y)">{{ y }}年</option>
        </select>
        <button class="btn btn-sm btn-primary" @click="loadReports">查询</button>
        <button class="btn btn-sm" @click="filters = { type: '', status: '', fundCode: '', period: '', fundType: '', issueLevel: '' }; loadReports()">↺ 重置</button>
      </div>

      <div v-if="loading" style="text-align: center; padding: 40px; color: var(--text-sub);">加载中...</div>
      <div v-else class="table-container">
        <table>
          <thead>
            <tr>
              <th><input type="checkbox" v-model="selectAll" @change="toggleSelectAll" /></th>
              <th>基金名称</th>
              <th>基金代码</th>
              <th>报告类型</th>
              <th>报告期</th>
              <th>版本</th>
              <th>审核进度</th>
              <th>状态</th>
              <th>问题统计</th>
              <th>处理人</th>
              <th>操作</th>
            </tr>
          </thead>
          <tbody>
            <tr v-if="reports.length === 0">
              <td colspan="11" style="text-align: center; color: var(--text-sub); padding: 40px;">暂无报告数据</td>
            </tr>
            <tr v-for="r in reports" :key="r.id" :class="{ 'row-selected': r.selected }">
              <td><input type="checkbox" v-model="r.selected" @change="checkSelection" /></td>
              <td>{{ r.fundName }}</td>
              <td><span class="mono">{{ r.fundCode }}</span></td>
              <td>{{ reportTypeLabel(r.reportType) }}</td>
              <td>{{ r.periodEnd }}</td>
              <td>
                <span class="version-tag" :class="versionClass(r.version)" @click="toggleVersionChain(r.id)">
                  {{ r.version || '初稿' }}
                  <span v-if="r.version !== '终稿'" class="version-chain-icon">🔗</span>
                </span>
                <div v-if="versionChain.includes(r.id)" class="version-chain">
                  <div class="vc-item" :class="r.version === '初稿' ? 'vc-current' : ''">
                    <span class="vc-dot" :class="r.version === '初稿' ? 'vc-dot-info' : 'vc-dot-success'"></span>
                    <span class="vc-label">初稿</span>
                  </div>
                  <div class="vc-line"></div>
                  <div class="vc-item" :class="r.version === '修改稿' ? 'vc-current' : ''">
                    <span class="vc-dot" :class="r.version === '修改稿' ? 'vc-dot-warning' : (r.version === '终稿' ? 'vc-dot-success' : 'vc-dot-pending')"></span>
                    <span class="vc-label">修改稿</span>
                  </div>
                  <div class="vc-line"></div>
                  <div class="vc-item" :class="r.version === '终稿' ? 'vc-current' : ''">
                    <span class="vc-dot" :class="r.version === '终稿' ? 'vc-dot-success' : 'vc-dot-pending'"></span>
                    <span class="vc-label">终稿</span>
                  </div>
                </div>
              </td>
              <td>
                <div class="progress-cell">
                  <div class="progress-bar">
                    <div class="progress-fill" :style="{ width: r.progress + '%' }" :class="{ 'fill-success': r.progress === 100 }"></div>
                  </div>
                  <span class="progress-text">{{ r.progress }}%</span>
                </div>
              </td>
              <td><span class="tag" :class="statusClass(r.status)">{{ r.status }}</span></td>
              <td>
                <span class="issue-tags">
                  <span v-if="r.issues.danger" class="tag tag-danger">{{ r.issues.danger }} 严重</span>
                  <span v-if="r.issues.warning" class="tag tag-warning">{{ r.issues.warning }} 警告</span>
                  <span v-if="r.issues.info" class="tag tag-info">{{ r.issues.info }} 提示</span>
                  <span v-if="!r.issues.danger && !r.issues.warning && !r.issues.info" style="color: var(--text-sub);">—</span>
                </span>
              </td>
              <td>{{ r.handler || '—' }}</td>
              <td>
                <div class="action-btns">
                  <button v-if="r.status === '待审核'" class="btn btn-sm btn-primary" :disabled="auditingIds.includes(r.id)" @click="handleTriggerAudit(r.id)">{{ auditingIds.includes(r.id) ? '启动中...' : '开始审核' }}</button>
                  <button v-if="r.status === '审核中'" class="btn btn-sm btn-primary" :disabled="auditingIds.includes(r.id)" @click="handleTriggerAudit(r.id)">{{ auditingIds.includes(r.id) ? '启动中...' : '重新审核' }}</button>
                  <button class="btn btn-sm" @click="goToAudit(r.id)">{{ ['审核完成', '已完成', '已归档'].includes(r.status) ? '查看' : r.status === '待复核' ? '复核' : '进入审核' }}</button>
                  <button v-if="['审核完成', '已完成', '已归档', '待复核'].includes(r.status)" class="btn btn-sm" :disabled="downloadingId === r.id" @click="handleDownload(r.id, r.fundName)">{{ downloadingId === r.id ? '下载中...' : '下载' }}</button>
                  <button v-if="['审核完成', '已完成', '已归档', '待复核'].includes(r.status)" class="btn btn-sm" :disabled="auditingIds.includes(r.id)" @click="handleTriggerAudit(r.id)">{{ auditingIds.includes(r.id) ? '启动中...' : '重新审核' }}</button>
                  <button class="btn btn-sm" @click="openAccountModal(r)">账务数据</button>
                  <button class="btn btn-sm" @click="openAuditModal(r)">审计报告</button>
                  <button class="btn btn-sm action-btn-danger" @click="handleDeleteClick(r)">删除</button>
                </div>
              </td>
            </tr>
          </tbody>
        </table>
      </div>

      <!-- 分页 -->
      <div class="pagination pagination-quick">
        <div class="page-info">共 {{ total }} 条，第 {{ currentPage }} / {{ reportTotalPages }} 页</div>
        <div class="page-btns">
          <button class="btn btn-sm" :disabled="currentPage <= 1 || loading" @click="changePage(currentPage - 1)">上一页</button>
          <template v-for="(p, idx) in reportPageNumbers" :key="idx">
            <span
              v-if="p === 'prev-gap' || p === 'next-gap'"
              class="page-ellipsis page-ellipsis-clickable"
              :title="p === 'prev-gap' ? '向前跳转' : '向后跳转'"
              tabindex="0"
              role="button"
              :aria-label="p === 'prev-gap' ? '向前跳转' : '向后跳转'"
              @click="handleReportGap(p as 'prev-gap' | 'next-gap')"
              @keydown.enter="handleReportGap(p as 'prev-gap' | 'next-gap')"
            >…</span>
            <button
              v-else
              class="btn btn-sm page-num-btn"
              :class="{ 'page-num-active': p === currentPage }"
              :disabled="loading"
              @click="changePage(p as number)"
            >{{ p }}</button>
          </template>
          <button class="btn btn-sm" :disabled="currentPage >= reportTotalPages || loading" @click="changePage(currentPage + 1)">下一页</button>
        </div>
      </div>
    </div>

    <!-- 批量上传弹窗 -->
    <div v-if="showUploadModal" class="modal-overlay active" @click.self="!uploading && (showUploadModal = false)">
      <div class="modal" style="width: 640px;">
        <div class="modal-header">📥 批量上传报告</div>
        <div class="modal-body">
          <!-- 拖拽上传区 -->
          <div
            class="upload-zone"
            :class="{ 'upload-zone-active': uploading }"
            @dragover.prevent
            @drop="handleFileDrop"
            @click="!uploading && fileInputRef?.click()"
          >
            <input ref="fileInputRef" type="file" multiple accept=".pdf,.docx,.xlsx" style="display: none;" @change="handleFileSelect" />
            <div class="upload-zone-icon">📄</div>
            <div>拖拽文件到此处，或 <span class="link">点击选择文件</span></div>
            <div style="font-size: 12px; color: var(--text-sub); margin-top: 4px;">支持 PDF / DOCX / XLSX 格式，单文件不超过 50MB</div>
          </div>

          <!-- 上传队列 -->
          <div v-if="uploadQueue.length > 0" class="upload-queue">
            <div class="upload-queue-header">上传队列 ({{ uploadQueue.length }})</div>
            <div v-for="(item, index) in uploadQueue" :key="item.file.name" class="upload-queue-item">
              <span class="uq-icon">📄</span>
              <span class="uq-name">{{ item.file.name }}</span>
              <span class="uq-size">{{ (item.file.size / 1024 / 1024).toFixed(1) }} MB</span>
              <span class="uq-status" :class="'status-' + item.status">
                <template v-if="item.status === 'pending'">等待上传</template>
                <template v-if="item.status === '上传中'"><span class="spinner"></span> 上传中</template>
                <template v-if="item.status === '识别成功'">✓ 识别成功</template>
                <template v-if="item.status === '识别失败'">✗ 识别失败</template>
              </span>
              <button v-if="item.status === 'pending' && !uploading" class="btn btn-sm" @click="removeFromQueue(index)">✕</button>
            </div>
          </div>
        </div>
        <div class="modal-footer">
          <button class="btn" :disabled="uploading" @click="showUploadModal = false">取消</button>
          <button class="btn btn-primary" :disabled="uploadQueue.length === 0 || uploading" @click="startUpload">
            {{ uploading ? '上传中...' : `确认上传 (${uploadQueue.length})` }}
          </button>
        </div>
      </div>
    </div>

    <!-- 删除单个报告确认弹窗 -->
    <div v-if="showDeleteModal" class="modal-overlay active" @click.self="!deleting && handleDeleteCancel()">
      <div class="modal" style="max-width: 440px;">
        <div class="modal-header">⚠️ 确认删除报告</div>
        <div class="modal-body">
          <p style="margin-bottom: 12px; color: var(--text-sub);">
            此操作将<strong style="color: var(--danger, #e74c3c);">永久删除</strong>该报告的所有审核数据，包括：
          </p>
          <ul style="margin: 0 0 12px 20px; color: var(--text-sub); line-height: 1.8;">
            <li>审核问题记录</li>
            <li>UFA 提取与勾稽数据</li>
            <li>审核会话与对话记录</li>
            <li>结构化抽取数据</li>
          </ul>
          <p style="margin-bottom: 12px; color: var(--text-sub);">
            原始上传文件<strong>不会被删除</strong>。
          </p>
          <p style="font-weight: 500; margin-bottom: 8px;">
            确认删除以下报告？
          </p>
          <p style="padding: 8px 12px; background: var(--bg-base, #F3F4F6); border-radius: 6px; font-size: 13px; word-break: break-all;">
            {{ deletingReportName }}
          </p>
        </div>
        <div class="modal-footer">
          <button class="btn" :disabled="deleting" @click="handleDeleteCancel">取消</button>
          <button class="btn btn-danger" :disabled="deleting" @click="handleDeleteConfirm">
            {{ deleting ? '删除中...' : '确认删除' }}
          </button>
        </div>
      </div>
    </div>

    <!-- 清空数据二次确认弹窗 -->
    <div v-if="showClearConfirm" class="modal-overlay active" @click.self="!clearing && (showClearConfirm = false)">
      <div class="modal" style="max-width: 460px;">
        <div class="modal-header">⚠️ 清空全部数据</div>
        <div class="modal-body">
          <p style="margin-bottom: 12px; color: var(--text-sub);">
            此操作将<strong style="color: var(--danger, #e74c3c);">永久删除</strong>报告中心和审核工作台的所有数据，包括：
          </p>
          <ul style="margin: 0 0 16px 20px; color: var(--text-sub); line-height: 1.8;">
            <li>全部报告及其文件</li>
            <li>全部审核问题</li>
            <li>全部审核会话与对话记录</li>
            <li>全部结构化抽取数据</li>
            <li>全部审核任务及进度缓存</li>
          </ul>
          <p style="margin-bottom: 8px; font-weight: 500;">请输入 <code style="color: var(--danger, #e74c3c); font-weight: 600;">确认清空</code> 以继续：</p>
          <input
            v-model="clearConfirmText"
            type="text"
            placeholder="请输入 确认清空"
            class="filter-input"
            style="width: 100%;"
            @keyup.enter="handleClearAllConfirm"
          />
        </div>
        <div class="modal-footer">
          <button class="btn" :disabled="clearing" @click="showClearConfirm = false">取消</button>
          <button
            class="btn btn-danger"
            :disabled="clearConfirmText !== '确认清空' || clearing"
            @click="handleClearAllConfirm"
          >
            {{ clearing ? '清空中...' : '确认清空' }}
          </button>
        </div>
      </div>
    </div>

    <!-- 账务数据弹窗 -->
    <div v-if="showAccountModal" class="modal-overlay" @click.self="showAccountModal = false">
      <div class="modal">
        <div class="modal-header">📒 账务数据 — {{ accountReport?.fundCode }}</div>
        <div class="modal-body">
          <input ref="accountFileInputRef" type="file" multiple accept=".xls,.xlsx" @change="onAccountFilesChange" />
          <button class="btn btn-primary" :disabled="accountUploading || accountFiles.length === 0" @click="doUploadAccount">
            {{ accountUploading ? '上传中…' : '上传并提取' }}
          </button>
          <button class="btn" :disabled="accountFields.length === 0" @click="doClearAccount">清空</button>
          <p class="account-field-count">已提取 {{ accountFields.length }} 个账务字段</p>
          <table v-if="accountFields.length" class="data-table">
            <thead><tr><th>字段</th><th>值</th></tr></thead>
            <tbody>
              <tr v-for="f in accountFields" :key="f.key">
                <td>{{ f.key }}</td>
                <td>{{ f.raw_value }}</td>
              </tr>
            </tbody>
          </table>
        </div>
      </div>
    </div>

    <!-- 审计报告弹窗 -->
    <div v-if="showAuditModal" class="modal-overlay" @click.self="showAuditModal = false">
      <div class="modal">
        <div class="modal-header">🧾 审计报告 — {{ auditReport?.fundName || auditReport?.fundCode }}</div>
        <div class="modal-body">
          <input ref="auditFileInputRef" type="file" multiple accept=".docx" @change="onAuditFilesChange" />
          <button class="btn btn-primary" :disabled="auditUploading || auditFiles.length === 0" @click="doUploadAudit">
            {{ auditUploading ? '上传中…' : '上传并提取' }}
          </button>
          <button class="btn" :disabled="auditFields.length === 0" @click="doClearAudit">清空</button>
          <div class="audit-export-row">
            <button class="btn btn-sm" @click="doDownloadAudit('fields')">导出字段</button>
            <button class="btn btn-sm" @click="doDownloadAudit('raw')">原始表格</button>
            <button class="btn btn-sm" @click="doDownloadAudit('selective')">选择性提取</button>
            <button class="btn btn-sm" @click="doDownloadAudit('compress')">压缩汇总</button>
          </div>
          <div v-for="f in auditFileResults" :key="f.filename" class="audit-file-result">
            <p v-if="f.fund_matched === false" class="audit-warn">⚠️ {{ f.filename }}：基金代码 {{ f.fund_code }} 与报告不一致</p>
            <p v-for="a in f.ambiguous_alerts" :key="a" class="audit-warn">⚠️ {{ a }}</p>
            <p v-for="u in f.unmatched_sheets" :key="u" class="audit-warn">未匹配表格：{{ u }}</p>
          </div>
          <p class="audit-field-count">已提取 {{ auditFields.length }} 个审计字段</p>
          <table v-if="auditFields.length" class="data-table">
            <thead><tr><th>字段</th><th>值</th></tr></thead>
            <tbody>
              <tr v-for="f in auditFields" :key="f.key">
                <td>{{ f.key }}</td>
                <td>{{ f.raw_value }}</td>
              </tr>
            </tbody>
          </table>
        </div>
      </div>
    </div>
  </div>
</template>

<style scoped>
.action-btns {
  display: flex;
  gap: 8px;
  align-items: center;
}

/* 删除按钮：与 .btn .btn-sm 尺寸一致，仅文字颜色区分危险操作 */
.action-btn-danger {
  color: var(--danger, #e74c3c);
}

.action-btn-danger:hover {
  background: #FEE2E2;
  color: var(--danger, #e74c3c);
}

.filter-input {
  width: 160px;
}

.mono {
  font-family: 'SF Mono', 'Menlo', monospace;
  font-size: 12px;
}

.progress-cell {
  display: flex;
  align-items: center;
  gap: 8px;
}

.progress-fill.fill-success {
  background: var(--success);
}

.progress-text {
  font-size: 11px;
  color: var(--text-sub);
}

.issue-tags {
  display: flex;
  gap: 4px;
  flex-wrap: wrap;
}

.issue-tags .tag {
  font-size: 11px;
  padding: 0 5px;
}

.row-selected {
  background: #EFF6FF !important;
}

/* 版本标签 */
.version-tag {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  cursor: pointer;
  padding: 2px 8px;
  border-radius: 4px;
  font-size: 12px;
  font-weight: 500;
}

.version-tag.tag-info {
  background: #EFF6FF;
  color: #1D4ED8;
}

.version-tag.tag-warning {
  background: #FFF7ED;
  color: #C2410C;
}

.version-tag.tag-success {
  background: #F0FDF4;
  color: #15803D;
}

.version-chain-icon {
  font-size: 10px;
  opacity: 0.6;
}

/* 版本链 */
.version-chain {
  display: flex;
  align-items: center;
  gap: 0;
  margin-top: 6px;
  padding: 4px 0;
}

.vc-item {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 2px;
}

.vc-dot {
  width: 8px;
  height: 8px;
  border-radius: 50%;
  border: 2px solid;
}

.vc-dot-info { background: #DBEAFE; border-color: #3B82F6; }
.vc-dot-warning { background: #FED7AA; border-color: #F97316; }
.vc-dot-success { background: #BBF7D0; border-color: #22C55E; }
.vc-dot-pending { background: #F3F4F6; border-color: #D1D5DB; }

.vc-line {
  width: 16px;
  height: 2px;
  background: #D1D5DB;
  margin: 0 2px;
  align-self: flex-start;
  margin-top: 3px;
}

.vc-item.vc-current .vc-label {
  font-weight: 700;
  color: var(--text-main);
}

.vc-label {
  font-size: 10px;
  color: var(--text-sub);
  white-space: nowrap;
}

.pagination {
  display: flex;
  justify-content: space-between;
  align-items: center;
  padding: 12px 0 0;
  margin-top: 8px;
  border-top: 1px solid var(--border);
}

.page-info {
  font-size: 12px;
  color: var(--text-sub);
}

.page-btns {
  display: flex;
  gap: 4px;
}

.page-btns .btn.active {
  background: var(--primary);
  color: white;
  border-color: var(--primary);
}

/* 快捷页码按钮 */
.page-num-btn {
  min-width: 32px;
  padding: 4px 8px;
  text-align: center;
  font-size: 12px;
}

.page-num-active {
  background: var(--primary);
  color: white;
  border-color: var(--primary);
  cursor: default;
}

.page-ellipsis {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-width: 24px;
  color: var(--text-sub);
  font-size: 12px;
  user-select: none;
}

.page-ellipsis-clickable {
  cursor: pointer;
  padding: 2px 4px;
  border-radius: 4px;
  transition: background 0.15s ease, color 0.15s ease;
}

.page-ellipsis-clickable:hover {
  background: var(--bg-base, #F3F4F6);
  color: var(--primary);
}

.upload-zone {
  border: 2px dashed var(--border);
  border-radius: 8px;
  padding: 32px;
  text-align: center;
  cursor: pointer;
  margin-bottom: 16px;
  transition: border-color 0.2s, background 0.2s;
}

.upload-zone:hover {
  border-color: var(--primary);
  background: #F8FAFC;
}

.upload-zone-active {
  pointer-events: none;
  opacity: 0.7;
}

.upload-zone-icon {
  font-size: 36px;
  margin-bottom: 8px;
}

.link {
  color: var(--primary);
  cursor: pointer;
  text-decoration: underline;
}

/* 上传队列 */
.upload-queue {
  max-height: 200px;
  overflow-y: auto;
  border: 1px solid var(--border);
  border-radius: 6px;
}

.upload-queue-header {
  padding: 8px 12px;
  background: var(--bg-base);
  font-size: 12px;
  font-weight: 600;
  border-bottom: 1px solid var(--border);
}

.upload-queue-item {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 8px 12px;
  font-size: 12px;
  border-bottom: 1px solid var(--border);
}

.upload-queue-item:last-child {
  border-bottom: none;
}

.uq-icon {
  flex-shrink: 0;
}

.uq-name {
  flex: 1;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.uq-size {
  color: var(--text-sub);
  flex-shrink: 0;
}

.uq-status {
  flex-shrink: 0;
  font-weight: 500;
}

.uq-status.status-pending { color: var(--text-sub); }
.uq-status.status-上传中 { color: var(--primary); }
.uq-status.status-识别成功 { color: var(--success); }
.uq-status.status-识别失败 { color: var(--danger); }

.spinner {
  display: inline-block;
  width: 12px;
  height: 12px;
  border: 2px solid var(--border);
  border-top-color: var(--primary);
  border-radius: 50%;
  animation: spin 0.6s linear infinite;
  vertical-align: middle;
}

@keyframes spin {
  to { transform: rotate(360deg); }
}

.account-field-count,
.audit-field-count {
  font-size: 12px;
  color: var(--text-sub);
  margin-top: 8px;
}

.audit-export-row {
  display: flex;
  gap: 8px;
  margin: 8px 0;
}

.audit-warn {
  color: #9A3412;
  font-size: 12px;
  margin: 4px 0;
}

/* ===== 全局横向文字强制规则 ===== */
.reports-page,
.reports-page * {
  writing-mode: horizontal-tb !important;
}

.reports-page .card-title,
.reports-page .filter-bar,
.reports-page .filter-bar select,
.reports-page .filter-bar input,
.reports-page .filter-bar button,
.reports-page table th,
.reports-page table td,
.reports-page .btn,
.reports-page .tag,
.reports-page .page-info,
.reports-page .page-num-btn,
.reports-page .card-header,
.reports-page .action-btns,
.reports-page .upload-zone,
.reports-page .modal-header,
.reports-page .modal-body,
.reports-page .form-label,
.reports-page .radio-group label,
.reports-page .progress-text,
.reports-page .vc-label {
  writing-mode: horizontal-tb;
  text-orientation: mixed;
  word-break: keep-all;
  overflow-wrap: normal;
}

/* 窄屏下表头/按钮不换行，溢出用省略号 */
@media (max-width: 1200px) {
  .reports-page table th {
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
  }
  .reports-page .btn {
    white-space: nowrap;
    flex-shrink: 0;
  }
}
</style>
