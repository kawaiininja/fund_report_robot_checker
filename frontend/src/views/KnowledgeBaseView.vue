<script setup lang="ts">
/**
 * 知识库管理
 * 布局参照系统管理页：顶部 tab-bar 横向标签 + 下方 card 内容区。
 * Tab1 产品管理：从原左侧菜单独立页面迁入，基金产品列表/搜索/筛选/分页/新增/编辑/删除/Excel导入。
 * Tab2 模板管理：从系统管理页完整迁移，UI 样式/交互逻辑/功能数据与原页面一致。
 */
import { ref, onMounted, onBeforeUnmount, inject } from 'vue'
import { listFunds, createFund, updateFund, deleteFund, getFundFilters, importFunds } from '@/api/fund'
import type { FundItem, FundFilters as FundFiltersType } from '@/api/fund'
import { useQuickPagination } from '@/composables/useQuickPagination'
import {
  listReportTemplates,
  downloadReportTemplate,
  uploadReportTemplate,
  replaceReportTemplate,
  deleteReportTemplate,
  getReportTemplatePreviewBlobUrl,
} from '@/api/reportTemplate'
import type { ReportTemplate } from '@/api/reportTemplate'
import {
  listIssues,
  downloadIssue,
  uploadIssue,
  deleteIssue,
  getIssuePreviewBlobUrl,
} from '@/api/issueLibrary'
import type { IssueDocument } from '@/api/issueLibrary'

const toast: any = inject('toast')
const activeTab = ref('funds')

// ============ 产品管理（从 FundsView 完整迁入） ============
const FUND_PAGE_SIZE = 9
const funds = ref<FundItem[]>([])
const fundTotal = ref(0)
const fundPage = ref(1)
const fundSearch = ref('')
const fundTypeFilter = ref('')
const fundStageFilter = ref('')
const fundLoading = ref(false)
const fundFilters = ref<FundFiltersType>({ types: [], stages: [] })
const showFundFormModal = ref(false)
const editingFund = ref<Partial<FundItem> & { code: string; name: string; type: string } | null>(null)
const fundFormMode = ref<'add' | 'edit'>('add')
const fundSubmitting = ref(false)
const showDeleteConfirmModal = ref(false)
const deletingFund = ref<FundItem | null>(null)
const fundImporting = ref(false)
const fundFileInput = ref<HTMLInputElement | null>(null)

async function loadFunds() {
  fundLoading.value = true
  try {
    const data = await listFunds({
      search: fundSearch.value || undefined,
      type: fundTypeFilter.value || undefined,
      stage: fundStageFilter.value || undefined,
      page: fundPage.value,
      pageSize: FUND_PAGE_SIZE,
    })
    funds.value = data.items || []
    fundTotal.value = data.total || 0
    const totalPages = Math.ceil(fundTotal.value / FUND_PAGE_SIZE) || 1
    if (fundPage.value > totalPages) {
      fundPage.value = totalPages
      const retry = await listFunds({
        search: fundSearch.value || undefined,
        type: fundTypeFilter.value || undefined,
        stage: fundStageFilter.value || undefined,
        page: fundPage.value,
        pageSize: FUND_PAGE_SIZE,
      })
      funds.value = retry.items || []
      fundTotal.value = retry.total || 0
    }
  } catch (e) {
    console.error('加载基金列表失败', e)
  } finally {
    fundLoading.value = false
  }
}

async function loadFundFilters() {
  try {
    fundFilters.value = await getFundFilters()
  } catch {
    fundFilters.value = { types: [], stages: [] }
  }
}

const fundPageSizeRef = ref(FUND_PAGE_SIZE)
const { totalPages: fundTotalPages, pageNumbers: fundPageNumbers, goToPage: goToFundPage, handleGap: handleFundPageGap } = useQuickPagination({
  total: fundTotal,
  currentPage: fundPage,
  pageSize: fundPageSizeRef,
  loading: fundLoading,
  onLoad: () => loadFunds(),
})

function handleFundSearch() {
  fundPage.value = 1
  loadFunds()
}

function handleFundFilterChange() {
  fundPage.value = 1
  loadFunds()
}

function openAddFundModal() {
  fundFormMode.value = 'add'
  editingFund.value = { code: '', name: '', type: '' }
  showFundFormModal.value = true
}

function openEditFundModal(fund: FundItem) {
  fundFormMode.value = 'edit'
  editingFund.value = {
    id: fund.id,
    code: fund.code,
    name: fund.name,
    type: fund.type || '',
    stage: fund.stage || '',
    established_date: fund.established_date || '',
    last_operation_date: fund.last_operation_date || '',
  }
  showFundFormModal.value = true
}

async function handleFundSubmit() {
  if (!editingFund.value) return
  if (!editingFund.value.code || !editingFund.value.name) {
    toast?.error?.('基金代码和名称为必填项')
    return
  }
  fundSubmitting.value = true
  try {
    const payload = {
      code: editingFund.value.code,
      name: editingFund.value.name,
      type: editingFund.value.type || null,
      stage: (editingFund.value as any).stage || null,
      established_date: (editingFund.value as any).established_date || null,
      last_operation_date: (editingFund.value as any).last_operation_date || null,
    }
    if (fundFormMode.value === 'add') {
      await createFund(payload)
      toast?.success?.('基金产品新增成功')
    } else {
      await updateFund(editingFund.value.id!, payload)
      toast?.success?.('基金产品更新成功')
    }
    showFundFormModal.value = false
    loadFunds()
    loadFundFilters()
  } catch (e: any) {
    const msg = e?.response?.data?.detail || '操作失败'
    toast?.error?.(msg)
  } finally {
    fundSubmitting.value = false
  }
}

function openDeleteConfirm(fund: FundItem) {
  deletingFund.value = fund
  showDeleteConfirmModal.value = true
}

async function handleDeleteFund() {
  if (!deletingFund.value) return
  try {
    await deleteFund(deletingFund.value.id)
    toast?.success?.('删除成功')
    showDeleteConfirmModal.value = false
    deletingFund.value = null
    loadFunds()
    loadFundFilters()
  } catch (e: any) {
    const msg = e?.response?.data?.detail || '删除失败'
    toast?.error?.(msg)
  }
}

function handleImportClick() {
  fundFileInput.value?.click()
}

async function handleFundImport(event: Event) {
  const input = event.target as HTMLInputElement
  const file = input.files?.[0]
  if (!file) return

  fundImporting.value = true
  try {
    const result = await importFunds(file)
    toast?.success?.(`导入完成：新增 ${result.created} 条，更新 ${result.updated} 条，跳过 ${result.skipped} 条`)
    loadFunds()
    loadFundFilters()
  } catch (e: any) {
    const msg = e?.response?.data?.detail || '导入失败'
    toast?.error?.(msg)
  } finally {
    fundImporting.value = false
    input.value = ''
  }
}

// ============ 模板管理（对接后端 /api/report-templates，读写文件系统） ============
const templates = ref<ReportTemplate[]>([])
const tplLoading = ref(false)
const tplError = ref('')

const showTplPreviewModal = ref(false)
const previewingTpl = ref<ReportTemplate | null>(null)
const previewUrl = ref('')

const showTplDeleteModal = ref(false)
const deletingTpl = ref<ReportTemplate | null>(null)
const tplDeleting = ref(false)

const tplUploading = ref(false)
const tplFileInput = ref<HTMLInputElement | null>(null)

const showTplReplaceModal = ref(false)
const replacingTpl = ref<ReportTemplate | null>(null)
const tplReplacing = ref(false)
const tplReplaceFile = ref<File | null>(null)

async function loadTemplates() {
  tplLoading.value = true
  tplError.value = ''
  try {
    const data = await listReportTemplates()
    templates.value = data.items || []
  } catch (e: any) {
    tplError.value = e?.response?.data?.detail || '加载模板列表失败，请稍后重试'
  } finally {
    tplLoading.value = false
  }
}

function handleTplRetry() {
  loadTemplates()
}

function revokeBlobUrl(url: string) {
  if (url.startsWith('blob:')) {
    URL.revokeObjectURL(url)
  }
}

let tplPreviewGen = 0
let issuePreviewGen = 0

function closeTplPreviewModal() {
  tplPreviewGen += 1
  revokeBlobUrl(previewUrl.value)
  previewUrl.value = ''
  showTplPreviewModal.value = false
}

function closeIssuePreviewModal() {
  issuePreviewGen += 1
  revokeBlobUrl(issuePreviewUrl.value)
  issuePreviewUrl.value = ''
  showIssuePreviewModal.value = false
}

async function openTplPreview(tpl: ReportTemplate) {
  tplPreviewGen += 1
  const gen = tplPreviewGen
  previewingTpl.value = tpl
  revokeBlobUrl(previewUrl.value)
  previewUrl.value = ''
  showTplPreviewModal.value = true
  try {
    const url = await getReportTemplatePreviewBlobUrl(tpl.filename)
    if (gen !== tplPreviewGen) {
      revokeBlobUrl(url)
      return
    }
    previewUrl.value = url
  } catch (e: any) {
    if (gen !== tplPreviewGen) return
    toast?.error?.(e?.message || '预览失败')
    closeTplPreviewModal()
  }
}

async function handleTplDownload(tpl: ReportTemplate) {
  try {
    await downloadReportTemplate(tpl.filename)
    toast?.success?.('下载已开始')
  } catch (e: any) {
    toast?.error?.(e?.message || '下载失败')
  }
}

function handleUploadClick() {
  tplFileInput.value?.click()
}

async function handleTplUpload(event: Event) {
  const input = event.target as HTMLInputElement
  const file = input.files?.[0]
  if (!file) return
  tplUploading.value = true
  try {
    const result = await uploadReportTemplate(file)
    toast?.success?.(result.message || '模板上传成功')
    loadTemplates()
  } catch (e: any) {
    const msg = e?.response?.data?.detail || '上传失败'
    toast?.error?.(typeof msg === 'string' ? msg : '上传失败')
  } finally {
    tplUploading.value = false
    input.value = ''
  }
}

function openTplReplaceModal(tpl: ReportTemplate) {
  replacingTpl.value = tpl
  tplReplaceFile.value = null
  showTplReplaceModal.value = true
}

function handleReplaceFileSelect(event: Event) {
  const input = event.target as HTMLInputElement
  tplReplaceFile.value = input.files?.[0] || null
}

async function handleTplReplace() {
  if (!replacingTpl.value || !tplReplaceFile.value) {
    toast?.error?.('请选择要替换的文件')
    return
  }
  tplReplacing.value = true
  try {
    const result = await replaceReportTemplate(replacingTpl.value.filename, tplReplaceFile.value)
    toast?.success?.(result.message || '模板更新成功')
    showTplReplaceModal.value = false
    tplReplaceFile.value = null
    loadTemplates()
  } catch (e: any) {
    const msg = e?.response?.data?.detail || '更新失败'
    toast?.error?.(typeof msg === 'string' ? msg : '更新失败')
  } finally {
    tplReplacing.value = false
  }
}

function openTplDeleteModal(tpl: ReportTemplate) {
  deletingTpl.value = tpl
  showTplDeleteModal.value = true
}

async function handleTplDelete() {
  if (!deletingTpl.value) return
  tplDeleting.value = true
  try {
    await deleteReportTemplate(deletingTpl.value.filename)
    toast?.success?.('模板已删除')
    showTplDeleteModal.value = false
    deletingTpl.value = null
    loadTemplates()
  } catch (e: any) {
    const msg = e?.response?.data?.detail || '删除失败'
    toast?.error?.(typeof msg === 'string' ? msg : '删除失败')
  } finally {
    tplDeleting.value = false
  }
}

// ============ 历史问题库（对接后端 /api/issue-library，读写文件系统） ============
const issueDocs = ref<IssueDocument[]>([])
const issueLoading = ref(false)
const issueError = ref('')

const showIssuePreviewModal = ref(false)
const previewingIssue = ref<IssueDocument | null>(null)
const issuePreviewUrl = ref('')

const showIssueDeleteModal = ref(false)
const deletingIssue = ref<IssueDocument | null>(null)
const issueDeleting = ref(false)

const issueUploading = ref(false)
const issueFileInput = ref<HTMLInputElement | null>(null)

async function loadIssues() {
  issueLoading.value = true
  issueError.value = ''
  try {
    const data = await listIssues()
    issueDocs.value = data.items || []
  } catch (e: any) {
    issueError.value = e?.response?.data?.detail || '加载问题库列表失败，请稍后重试'
  } finally {
    issueLoading.value = false
  }
}

function handleIssueRetry() {
  loadIssues()
}

async function openIssuePreview(doc: IssueDocument) {
  issuePreviewGen += 1
  const gen = issuePreviewGen
  previewingIssue.value = doc
  revokeBlobUrl(issuePreviewUrl.value)
  issuePreviewUrl.value = ''
  showIssuePreviewModal.value = true
  try {
    const url = await getIssuePreviewBlobUrl(doc.filename)
    if (gen !== issuePreviewGen) {
      revokeBlobUrl(url)
      return
    }
    issuePreviewUrl.value = url
  } catch (e: any) {
    if (gen !== issuePreviewGen) return
    toast?.error?.(e?.message || '预览失败')
    closeIssuePreviewModal()
  }
}

async function handleIssueDownload(doc: IssueDocument) {
  try {
    await downloadIssue(doc.filename)
    toast?.success?.('下载已开始')
  } catch (e: any) {
    toast?.error?.(e?.message || '下载失败')
  }
}

function handleIssueUploadClick() {
  issueFileInput.value?.click()
}

async function handleIssueUpload(event: Event) {
  const input = event.target as HTMLInputElement
  const file = input.files?.[0]
  if (!file) return
  issueUploading.value = true
  try {
    const result = await uploadIssue(file)
    toast?.success?.(result.message || '文档上传成功')
    loadIssues()
  } catch (e: any) {
    const msg = e?.response?.data?.detail || '上传失败'
    toast?.error?.(typeof msg === 'string' ? msg : '上传失败')
  } finally {
    issueUploading.value = false
    input.value = ''
  }
}

function openIssueDeleteModal(doc: IssueDocument) {
  deletingIssue.value = doc
  showIssueDeleteModal.value = true
}

async function handleIssueDelete() {
  if (!deletingIssue.value) return
  issueDeleting.value = true
  try {
    await deleteIssue(deletingIssue.value.filename)
    toast?.success?.('文档已删除')
    showIssueDeleteModal.value = false
    deletingIssue.value = null
    loadIssues()
  } catch (e: any) {
    const msg = e?.response?.data?.detail || '删除失败'
    toast?.error?.(typeof msg === 'string' ? msg : '删除失败')
  } finally {
    issueDeleting.value = false
  }
}

// ============ 生命周期 ============
onMounted(() => {
  loadFunds()
  loadFundFilters()
  loadTemplates()
  loadIssues()
})

onBeforeUnmount(() => {
  tplPreviewGen += 1
  issuePreviewGen += 1
  revokeBlobUrl(previewUrl.value)
  revokeBlobUrl(issuePreviewUrl.value)
})
</script>

<template>
  <div class="kb-page">
    <!-- 顶部 Tab 栏（参照系统管理页布局）：产品管理 | 模板管理 | 历史问题库 并列 -->
    <div class="tab-bar" style="margin-bottom: 20px;">
      <span class="tab-item" :class="{ active: activeTab === 'funds' }" @click="activeTab = 'funds'">📊 产品管理</span>
      <span class="tab-item" :class="{ active: activeTab === 'templates' }" @click="activeTab = 'templates'">📐 模板管理</span>
      <span class="tab-item" :class="{ active: activeTab === 'issues' }" @click="activeTab = 'issues'">⚠️ 历史问题库</span>
    </div>

    <!-- ============ Tab1: 产品管理（从 FundsView 完整迁入） ============ -->
    <div v-if="activeTab === 'funds'" class="card">
      <div class="card-header fund-header">
        <span class="card-title">基金产品列表 ({{ fundTotal }})</span>
        <div class="fund-toolbar">
          <div class="fund-toolbar-left">
            <input
              v-model="fundSearch"
              class="fund-search-input"
              placeholder="搜索基金代码或名称..."
              @keydown.enter="handleFundSearch"
            />
            <select v-model="fundTypeFilter" class="fund-filter-select" @change="handleFundFilterChange">
              <option value="">全部类型</option>
              <option v-for="t in fundFilters.types" :key="t" :value="t">{{ t }}</option>
            </select>
            <select v-model="fundStageFilter" class="fund-filter-select" @change="handleFundFilterChange">
              <option value="">全部阶段</option>
              <option v-for="s in fundFilters.stages" :key="s" :value="s">{{ s }}</option>
            </select>
            <button class="btn btn-sm" @click="handleFundSearch">🔍 搜索</button>
          </div>
          <div class="fund-toolbar-right">
            <button class="btn btn-sm" :disabled="fundImporting" @click="handleImportClick">{{ fundImporting ? '⏳ 导入中...' : '📥 导入Excel' }}</button>
            <input ref="fundFileInput" type="file" accept=".xlsx,.xls" style="display: none;" @change="handleFundImport" />
            <button class="btn btn-sm btn-primary" @click="openAddFundModal">＋ 新增产品</button>
          </div>
        </div>
      </div>
      <div v-if="fundLoading" style="text-align: center; padding: 40px; color: var(--text-sub);">加载中...</div>
      <div v-else class="table-container">
        <table>
          <thead>
            <tr>
              <th style="width: 90px;">基金代码</th>
              <th>基金名称</th>
              <th style="width: 100px;">投资类型</th>
              <th style="width: 80px;">产品阶段</th>
              <th style="width: 100px;">成立日</th>
              <th style="width: 100px;">最后运作日</th>
              <th style="width: 110px;">操作</th>
            </tr>
          </thead>
          <tbody>
            <tr v-if="funds.length === 0">
              <td colspan="7" style="text-align: center; color: var(--text-sub); padding: 40px;">暂无基金产品数据</td>
            </tr>
            <tr v-for="fund in funds" :key="fund.id">
              <td><span class="mono">{{ fund.code }}</span></td>
              <td><span class="fund-name-cell" :title="fund.name">{{ fund.name }}</span></td>
              <td><span v-if="fund.type" class="tag tag-info">{{ fund.type }}</span><span v-else style="color: var(--text-sub);">—</span></td>
              <td>
                <span v-if="fund.stage === '已成立'" class="tag tag-success">{{ fund.stage }}</span>
                <span v-else-if="fund.stage === '已清盘' || fund.stage === '已终止'" class="tag tag-skip">{{ fund.stage }}</span>
                <span v-else-if="fund.stage" class="tag">{{ fund.stage }}</span>
                <span v-else style="color: var(--text-sub);">—</span>
              </td>
              <td><span class="mono">{{ fund.established_date || '—' }}</span></td>
              <td><span class="mono">{{ fund.last_operation_date || '—' }}</span></td>
              <td>
                <div class="action-btns">
                  <button class="btn btn-sm" @click="openEditFundModal(fund)">编辑</button>
                  <button class="btn btn-sm btn-danger-text" @click="openDeleteConfirm(fund)">删除</button>
                </div>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
      <div class="pagination pagination-fund">
        <div class="pagination-info">共 {{ fundTotal }} 条 / {{ fundTotalPages }} 页，每页 {{ FUND_PAGE_SIZE }} 条</div>
        <div class="pagination-controls">
          <button class="btn btn-sm" :disabled="fundPage <= 1 || fundLoading" @click="goToFundPage(fundPage - 1)">上一页</button>
          <template v-for="(p, idx) in fundPageNumbers" :key="idx">
            <span
              v-if="p === 'prev-gap' || p === 'next-gap'"
              class="pagination-ellipsis pagination-ellipsis-clickable"
              :title="p === 'prev-gap' ? '向前跳转' : '向后跳转'"
              tabindex="0"
              role="button"
              :aria-label="p === 'prev-gap' ? '向前跳转' : '向后跳转'"
              @click="handleFundPageGap(p as 'prev-gap' | 'next-gap')"
              @keydown.enter="handleFundPageGap(p as 'prev-gap' | 'next-gap')"
            >…</span>
            <button
              v-else
              class="btn btn-sm pagination-page-btn"
              :class="{ 'pagination-page-active': p === fundPage }"
              :disabled="fundLoading"
              @click="goToFundPage(p as number)"
            >{{ p }}</button>
          </template>
          <button class="btn btn-sm" :disabled="fundPage >= fundTotalPages || fundLoading" @click="goToFundPage(fundPage + 1)">下一页</button>
        </div>
      </div>
    </div>

    <!-- ============ Tab2: 模板管理（对接后端文件系统） ============ -->
    <div v-if="activeTab === 'templates'" class="card">
      <div class="card-header">
        <span class="card-title">证监会标准报告模板 ({{ templates.length }})</span>
        <div class="action-btns">
          <button class="btn btn-sm" :disabled="tplUploading" @click="handleUploadClick">{{ tplUploading ? '⏳ 上传中...' : '📥 上传模板' }}</button>
          <input ref="tplFileInput" type="file" accept=".pdf,.doc,.docx" style="display: none;" @change="handleTplUpload" />
          <button class="btn btn-sm" :disabled="tplLoading" @click="loadTemplates">🔄 刷新</button>
        </div>
      </div>

      <!-- 加载态 -->
      <div v-if="tplLoading" style="text-align: center; padding: 40px; color: var(--text-sub);">
        <div class="kb-spinner" style="margin: 0 auto 12px;"></div>
        加载中...
      </div>

      <!-- 错误态 -->
      <div v-else-if="tplError" style="text-align: center; padding: 40px; color: var(--text-sub);">
        <div style="font-size: 32px; margin-bottom: 8px;">⚠️</div>
        <div style="margin-bottom: 12px;">{{ tplError }}</div>
        <button class="btn btn-sm btn-primary" @click="handleTplRetry">重新加载</button>
      </div>

      <!-- 空数据态 -->
      <div v-else-if="templates.length === 0" style="text-align: center; padding: 40px; color: var(--text-sub);">
        <div style="font-size: 32px; margin-bottom: 8px;">📭</div>
        <div>暂无模板文件，点击「上传模板」添加标准报告模板</div>
      </div>

      <!-- 模板列表表格 -->
      <div v-else class="table-container">
        <table>
          <thead>
            <tr>
              <th>文件名</th>
              <th style="width: 80px;">类型</th>
              <th style="width: 80px;">REITs</th>
              <th style="width: 80px;">大小</th>
              <th style="width: 130px;">更新时间</th>
              <th style="width: 200px;">操作</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="tpl in templates" :key="tpl.filename">
              <td>
                <span class="tpl-filename-cell" :title="tpl.filename">{{ tpl.filename }}</span>
              </td>
              <td><span class="tag tag-primary">{{ tpl.type }}</span></td>
              <td>
                <span v-if="tpl.isReits" class="tag tag-warning">是</span>
                <span v-else style="color: var(--text-sub);">—</span>
              </td>
              <td><span class="mono">{{ tpl.size }}</span></td>
              <td><span class="mono">{{ tpl.updatedAt }}</span></td>
              <td>
                <div class="action-btns">
                  <button class="btn btn-sm" @click="openTplPreview(tpl)">预览</button>
                  <button class="btn btn-sm" @click="handleTplDownload(tpl)">下载</button>
                  <button class="btn btn-sm" @click="openTplReplaceModal(tpl)">更新</button>
                  <button class="btn btn-sm btn-danger-text" @click="openTplDeleteModal(tpl)">删除</button>
                </div>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
    </div>

    <!-- ============ 产品 新增/编辑弹窗 ============ -->
    <div v-if="showFundFormModal" class="modal-overlay active" @click.self="showFundFormModal = false">
      <div class="modal" style="width: 520px;">
        <div class="modal-header">{{ fundFormMode === 'add' ? '📊 新增基金产品' : '✏️ 编辑基金产品' }}</div>
        <div class="modal-body" v-if="editingFund">
          <div class="form-row">
            <label class="form-label">基金代码 <span style="color: #EF4444;">*</span></label>
            <input v-model="editingFund.code" class="form-input" placeholder="如 000001" :disabled="fundFormMode === 'edit'" />
            <span v-if="fundFormMode === 'edit'" style="font-size: 11px; color: var(--text-sub);">基金代码创建后不可修改</span>
          </div>
          <div class="form-row">
            <label class="form-label">基金名称 <span style="color: #EF4444;">*</span></label>
            <input v-model="editingFund.name" class="form-input" placeholder="如 华夏成长混合" />
          </div>
          <div style="display: flex; gap: 12px;">
            <div class="form-row" style="flex: 1;">
              <label class="form-label">投资类型</label>
              <select v-model="editingFund.type" class="form-select">
                <option value="">请选择</option>
                <option v-for="t in fundFilters.types" :key="t" :value="t">{{ t }}</option>
                <option>股票型</option>
                <option>混合型</option>
                <option>债券型</option>
                <option>指数型</option>
                <option>货币型</option>
                <option>QDII</option>
                <option>FOF</option>
                <option>基金中基金</option>
                <option>REITS基金</option>
                <option>同业存单基金</option>
                <option>商品基金（黄金）</option>
                <option>另类投资</option>
              </select>
            </div>
            <div class="form-row" style="flex: 1;">
              <label class="form-label">产品阶段</label>
              <select v-model="editingFund.stage" class="form-select">
                <option value="">请选择</option>
                <option>已成立</option>
                <option>已清盘</option>
                <option>已终止</option>
              </select>
            </div>
          </div>
          <div style="display: flex; gap: 12px;">
            <div class="form-row" style="flex: 1;">
              <label class="form-label">产品成立日</label>
              <input v-model="editingFund.established_date" class="form-input" type="date" />
            </div>
            <div class="form-row" style="flex: 1;">
              <label class="form-label">最后运作日</label>
              <input v-model="editingFund.last_operation_date" class="form-input" type="date" />
            </div>
          </div>
        </div>
        <div class="modal-footer">
          <button class="btn" @click="showFundFormModal = false">取消</button>
          <button class="btn btn-primary" :disabled="fundSubmitting" @click="handleFundSubmit">{{ fundSubmitting ? '提交中...' : '确认' }}</button>
        </div>
      </div>
    </div>

    <!-- ============ 产品 删除确认弹窗 ============ -->
    <div v-if="showDeleteConfirmModal" class="modal-overlay active" @click.self="showDeleteConfirmModal = false">
      <div class="modal" style="width: 400px;">
        <div class="modal-header">⚠️ 确认删除</div>
        <div class="modal-body">
          <div style="text-align: center; padding: 12px 0;">
            <div style="font-size: 14px; margin-bottom: 8px;">确定要删除以下基金产品吗？</div>
            <div v-if="deletingFund" style="font-weight: 600; color: #EF4444;">
              {{ deletingFund.code }} — {{ deletingFund.name }}
            </div>
            <div style="font-size: 12px; color: var(--text-sub); margin-top: 8px;">此操作不可恢复</div>
          </div>
        </div>
        <div class="modal-footer">
          <button class="btn" @click="showDeleteConfirmModal = false">取消</button>
          <button class="btn btn-danger" @click="handleDeleteFund">确认删除</button>
        </div>
      </div>
    </div>

    <!-- ============ 模板预览弹窗（PDF 内嵌预览） ============ -->
    <div v-if="showTplPreviewModal" class="modal-overlay active" @click.self="closeTplPreviewModal">
      <div class="modal tpl-preview-modal">
        <div class="modal-header">👁️ 模板预览 — {{ previewingTpl?.filename }}</div>
        <div class="modal-body tpl-preview-body" v-if="previewingTpl">
          <div style="margin-bottom: 12px; display: flex; gap: 6px; flex-wrap: wrap;">
            <span class="tag tag-primary">{{ previewingTpl.type }}</span>
            <span v-if="previewingTpl.isReits" class="tag tag-warning">REITs</span>
            <span class="tag tag-info">{{ previewingTpl.size }}</span>
            <span class="tag" style="background: #F3F4F6;">{{ previewingTpl.ext.toUpperCase() }}</span>
          </div>
          <div class="tpl-pdf-wrapper">
            <iframe v-if="previewUrl" :src="previewUrl" class="tpl-pdf-iframe" :title="previewingTpl.filename"></iframe>
          </div>
        </div>
        <div class="modal-footer">
          <button class="btn" @click="closeTplPreviewModal">关闭</button>
          <button class="btn btn-primary" @click="previewingTpl && handleTplDownload(previewingTpl)">📥 下载</button>
        </div>
      </div>
    </div>

    <!-- ============ 模板删除确认弹窗 ============ -->
    <div v-if="showTplDeleteModal" class="modal-overlay active" @click.self="showTplDeleteModal = false">
      <div class="modal" style="width: 440px;">
        <div class="modal-header">⚠️ 确认删除模板</div>
        <div class="modal-body">
          <div style="text-align: center; padding: 12px 0;">
            <div style="font-size: 14px; margin-bottom: 8px;">确定要删除以下模板文件吗？</div>
            <div v-if="deletingTpl" style="font-weight: 600; color: #EF4444; word-break: break-all; padding: 0 12px;">
              {{ deletingTpl.filename }}
            </div>
            <div style="font-size: 12px; color: var(--text-sub); margin-top: 8px;">
              文件大小 {{ deletingTpl?.size }}，删除后不可恢复
            </div>
          </div>
        </div>
        <div class="modal-footer">
          <button class="btn" @click="showTplDeleteModal = false">取消</button>
          <button class="btn btn-danger" :disabled="tplDeleting" @click="handleTplDelete">
            {{ tplDeleting ? '删除中...' : '确认删除' }}
          </button>
        </div>
      </div>
    </div>

    <!-- ============ 模板版本更新弹窗 ============ -->
    <div v-if="showTplReplaceModal" class="modal-overlay active" @click.self="showTplReplaceModal = false">
      <div class="modal" style="width: 480px;">
        <div class="modal-header">🔄 版本更新 — {{ replacingTpl?.filename }}</div>
        <div class="modal-body" v-if="replacingTpl">
          <div style="margin-bottom: 16px; padding: 12px; background: #F8FAFC; border-radius: 6px; font-size: 12px; color: var(--text-sub);">
            <div>当前文件大小：{{ replacingTpl.size }}</div>
            <div>最后更新：{{ replacingTpl.updatedAt }}</div>
            <div style="margin-top: 6px;">选择新版本文件替换原有模板，文件名保持不变。</div>
          </div>
          <div class="form-row">
            <label class="form-label">选择新版本文件 <span style="color: #EF4444;">*</span></label>
            <input type="file" accept=".pdf,.doc,.docx" class="form-input" @change="handleReplaceFileSelect" />
          </div>
          <div v-if="tplReplaceFile" style="font-size: 12px; color: var(--success); padding: 8px 12px; background: #F0FDF4; border-radius: 6px;">
            ✓ 已选择：{{ tplReplaceFile.name }}（{{ (tplReplaceFile.size / 1024 / 1024).toFixed(2) }} MB）
          </div>
        </div>
        <div class="modal-footer">
          <button class="btn" @click="showTplReplaceModal = false">取消</button>
          <button class="btn btn-primary" :disabled="tplReplacing || !tplReplaceFile" @click="handleTplReplace">
            {{ tplReplacing ? '更新中...' : '确认更新' }}
          </button>
        </div>
      </div>
    </div>

    <!-- ============ Tab3: 历史问题库（对接后端文件系统） ============ -->
    <div v-if="activeTab === 'issues'" class="card">
      <div class="card-header">
        <span class="card-title">历史问题库 ({{ issueDocs.length }})</span>
        <div class="action-btns">
          <button class="btn btn-sm" :disabled="issueUploading" @click="handleIssueUploadClick">{{ issueUploading ? '⏳ 上传中...' : '📥 上传文档' }}</button>
          <input ref="issueFileInput" type="file" accept=".pdf,.doc,.docx,.xlsx,.xls,.csv" style="display: none;" @change="handleIssueUpload" />
          <button class="btn btn-sm" :disabled="issueLoading" @click="loadIssues">🔄 刷新</button>
        </div>
      </div>

      <!-- 加载态 -->
      <div v-if="issueLoading" style="text-align: center; padding: 40px; color: var(--text-sub);">
        <div class="kb-spinner" style="margin: 0 auto 12px;"></div>
        加载中...
      </div>

      <!-- 错误态 -->
      <div v-else-if="issueError" style="text-align: center; padding: 40px; color: var(--text-sub);">
        <div style="font-size: 32px; margin-bottom: 8px;">⚠️</div>
        <div style="margin-bottom: 12px;">{{ issueError }}</div>
        <button class="btn btn-sm btn-primary" @click="handleIssueRetry">重新加载</button>
      </div>

      <!-- 空数据态 -->
      <div v-else-if="issueDocs.length === 0" style="text-align: center; padding: 40px; color: var(--text-sub);">
        <div style="font-size: 32px; margin-bottom: 8px;">📭</div>
        <div>暂无历史问题文档，点击「上传文档」添加</div>
      </div>

      <!-- 文档列表表格 -->
      <div v-else class="table-container">
        <table>
          <thead>
            <tr>
              <th>文件名</th>
              <th style="width: 100px;">类型</th>
              <th style="width: 80px;">大小</th>
              <th style="width: 130px;">更新时间</th>
              <th style="width: 180px;">操作</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="doc in issueDocs" :key="doc.filename">
              <td>
                <span class="tpl-filename-cell" :title="doc.filename">{{ doc.filename }}</span>
              </td>
              <td><span class="tag tag-primary">{{ doc.type }}</span></td>
              <td><span class="mono">{{ doc.size }}</span></td>
              <td><span class="mono">{{ doc.updatedAt }}</span></td>
              <td>
                <div class="action-btns">
                  <button class="btn btn-sm" @click="openIssuePreview(doc)">预览</button>
                  <button class="btn btn-sm" @click="handleIssueDownload(doc)">下载</button>
                  <button class="btn btn-sm btn-danger-text" @click="openIssueDeleteModal(doc)">删除</button>
                </div>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
    </div>

    <!-- ============ 问题库预览弹窗 ============ -->
    <div v-if="showIssuePreviewModal" class="modal-overlay active" @click.self="closeIssuePreviewModal">
      <div class="modal tpl-preview-modal">
        <div class="modal-header">👁️ 文档预览 — {{ previewingIssue?.filename }}</div>
        <div class="modal-body tpl-preview-body" v-if="previewingIssue">
          <div style="margin-bottom: 12px; display: flex; gap: 6px; flex-wrap: wrap;">
            <span class="tag tag-primary">{{ previewingIssue.type }}</span>
            <span class="tag tag-info">{{ previewingIssue.size }}</span>
            <span class="tag" style="background: #F3F4F6;">{{ previewingIssue.ext.toUpperCase() }}</span>
          </div>
          <div class="tpl-pdf-wrapper">
            <iframe v-if="issuePreviewUrl" :src="issuePreviewUrl" class="tpl-pdf-iframe" :title="previewingIssue.filename"></iframe>
          </div>
        </div>
        <div class="modal-footer">
          <button class="btn" @click="closeIssuePreviewModal">关闭</button>
          <button class="btn btn-primary" @click="previewingIssue && handleIssueDownload(previewingIssue)">📥 下载</button>
        </div>
      </div>
    </div>

    <!-- ============ 问题库删除确认弹窗 ============ -->
    <div v-if="showIssueDeleteModal" class="modal-overlay active" @click.self="showIssueDeleteModal = false">
      <div class="modal" style="width: 440px;">
        <div class="modal-header">⚠️ 确认删除文档</div>
        <div class="modal-body">
          <div style="text-align: center; padding: 12px 0;">
            <div style="font-size: 14px; margin-bottom: 8px;">确定要删除以下问题库文档吗？</div>
            <div v-if="deletingIssue" style="font-weight: 600; color: #EF4444; word-break: break-all; padding: 0 12px;">
              {{ deletingIssue.filename }}
            </div>
            <div style="font-size: 12px; color: var(--text-sub); margin-top: 8px;">
              文件大小 {{ deletingIssue?.size }}，删除后不可恢复
            </div>
          </div>
        </div>
        <div class="modal-footer">
          <button class="btn" @click="showIssueDeleteModal = false">取消</button>
          <button class="btn btn-danger" :disabled="issueDeleting" @click="handleIssueDelete">
            {{ issueDeleting ? '删除中...' : '确认删除' }}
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
  width: 100%;
}

.form-textarea:focus {
  border-color: var(--primary);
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

/* 产品管理工具栏 */
.fund-header {
  align-items: flex-start;
  flex-wrap: wrap;
  gap: 12px;
}

.fund-toolbar {
  display: flex;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
}

.fund-toolbar-left,
.fund-toolbar-right {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.fund-search-input {
  width: 200px;
  padding: 4px 10px;
  border: 1px solid var(--border);
  border-radius: var(--radius-md);
  font-size: 12px;
  font-family: inherit;
  outline: none;
  background: white;
  height: 28px;
  box-sizing: border-box;
}

.fund-search-input:focus {
  border-color: var(--primary);
  box-shadow: 0 0 0 3px rgba(99, 102, 241, 0.1);
}

.fund-filter-select {
  padding: 4px 8px;
  border: 1px solid var(--border);
  border-radius: var(--radius-md);
  font-size: 12px;
  font-family: inherit;
  outline: none;
  background: white;
  height: 28px;
  max-width: 120px;
  box-sizing: border-box;
  cursor: pointer;
}

.fund-filter-select:focus {
  border-color: var(--primary);
}

.fund-name-cell {
  display: inline-block;
  max-width: 360px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  vertical-align: middle;
}

.tag-success {
  background: #DCFCE7;
  color: #166534;
}

.tag-skip {
  background: #F3F4F6;
  color: #6B7280;
}

/* 产品管理分页 */
.pagination-fund {
  display: flex;
  justify-content: space-between;
  align-items: center;
  padding-top: 12px;
  border-top: 1px solid var(--border);
  margin-top: 8px;
}

.pagination-info {
  font-size: 12px;
  color: var(--text-sub);
}

.pagination-controls {
  display: flex;
  gap: 4px;
  align-items: center;
}

.pagination-page-btn {
  min-width: 32px;
  padding: 4px 8px;
  text-align: center;
  font-size: 12px;
}

.pagination-page-active {
  background: var(--primary);
  color: white;
  border-color: var(--primary);
  cursor: default;
}

.pagination-ellipsis {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-width: 24px;
  color: var(--text-sub);
  font-size: 12px;
  user-select: none;
}

.pagination-ellipsis-clickable {
  cursor: pointer;
  padding: 2px 4px;
  border-radius: 4px;
  transition: background 0.15s ease, color 0.15s ease;
}

.pagination-ellipsis-clickable:hover {
  background: var(--bg-base, #F3F4F6);
  color: var(--primary);
}

/* 模板文件名截断 */
.tpl-filename-cell {
  display: inline-block;
  max-width: 380px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  vertical-align: middle;
  font-size: 12px;
}

/* 模板 PDF 预览弹窗 */
.tpl-preview-modal {
  width: 90vw;
  max-width: 900px;
  height: 85vh;
  display: flex;
  flex-direction: column;
}

.tpl-preview-body {
  flex: 1;
  display: flex;
  flex-direction: column;
  overflow: hidden;
  padding: 16px 20px;
}

.tpl-pdf-wrapper {
  flex: 1;
  border: 1px solid var(--border);
  border-radius: 6px;
  overflow: hidden;
  min-height: 0;
}

.tpl-pdf-iframe {
  width: 100%;
  height: 100%;
  border: none;
  display: block;
}

/* 响应式：窄屏工具栏堆叠 */
@media (max-width: 768px) {
  .fund-toolbar {
    width: 100%;
    flex-direction: column;
    align-items: stretch;
    gap: 8px;
  }

  .fund-toolbar-left,
  .fund-toolbar-right {
    width: 100%;
  }

  .fund-search-input {
    width: 100%;
    flex: 1;
  }

  .pagination-fund {
    flex-direction: column;
    gap: 8px;
  }
}
</style>
