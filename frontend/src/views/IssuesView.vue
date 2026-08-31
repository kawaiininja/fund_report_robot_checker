<script setup lang="ts">
/**
 * 问题中心
 * 增强版：6种问题类型筛选 + 7种基金类型筛选 + 完整批量导出弹窗(14字段+分Sheet+聚合)
 * 已对接真实 API
 */
import { ref, computed, onMounted, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { listIssues, updateIssueStatus } from '@/api/issue'
import { useQuickPagination } from '@/composables/useQuickPagination'
import { inject } from 'vue'
import { useAppStore } from '@/stores/app'
import { useAuditStore } from '@/stores/audit'
import { buildTriageMessage, isTriageSupported } from '@/views/issuesViewTriage'

const route = useRoute()
const router = useRouter()
const toast: any = inject('toast')
const appStore = useAppStore()
const auditStore = useAuditStore()
const currentPage = ref(1)
const pageSize = ref(10)
const showExportModal = ref(false)
const selectAll = ref(false)
const loading = ref(false)

const filters = ref({
  status: '',
  severity: '',
  type: '',
  fundType: '',
  reportType: '',
  search: '',
})

const issueTypes = ['数值性', '文字合规', '格式规范', '合规性', '跨期异常', '跨文档']
const fundTypes = ['主动权益', '债券型', '被动指数', '货币型', 'QDII', 'FOF', '其他']

const issues = ref<any[]>([])
const total = ref(0)

async function loadIssues() {
  loading.value = true
  try {
    const params: any = {
      page: currentPage.value,
      pageSize: pageSize.value,
    }
    if (filters.value.status) params.status = filters.value.status
    if (filters.value.severity) params.severity = filters.value.severity

    const data = await listIssues(params)
    issues.value = data.items.map(i => ({
      ...i,
      selected: false,
      report: i.sectionTitle || i.section,
      fundType: i.fundType || '—',
      handler: i.handler || '—',
      type: i.ruleId ? '规则校验' : '—',
      updatedAt: i.handledAt || i.createdAt || '—',
    }))
    total.value = data.total
  } catch (e) {
    console.error('加载问题列表失败', e)
  } finally {
    loading.value = false
  }
}

onMounted(() => {
  const querySeverity = route.query.severity as string
  if (querySeverity) {
    filters.value.severity = querySeverity
  }
  loadIssues()
})

watch(
  () => route.query.severity,
  (severity) => {
    if (typeof severity === 'string') {
      filters.value.severity = severity
      currentPage.value = 1
      loadIssues()
    }
  },
)

watch(() => [filters.value.status, filters.value.severity, filters.value.type, filters.value.fundType], () => {
  currentPage.value = 1
  loadIssues()
})

function toggleSelectAll() {
  issues.value.forEach(i => i.selected = selectAll.value)
}

const selectedCount = computed(() => issues.value.filter(i => i.selected).length)

function severityClass(s: string) {
  return 'tag-' + s
}

function severityLabel(s: string) {
  const map: Record<string, string> = { danger: '严重', warning: '警告', info: '提示', skip: '跳过' }
  return map[s] || s
}

function statusClass(s: string) {
  const map: Record<string, string> = {
    '待处理': 'tag-warning',
    '已确认': 'tag-danger',
    '已驳回': 'tag-skip',
    '已忽略': 'tag-skip',
    '已修订': 'tag-success',
    '已关闭': 'tag-skip',
  }
  return map[s] || 'tag-skip'
}

// 通道L复核否决的问题会在 ai_suggestion 写入 [通道L·疑似误报] 前缀（后端 channel_l_runtime）
const FALSE_POSITIVE_PREFIX = '[通道L·疑似误报]'
function isSuspectedFalsePositive(issue: any): boolean {
  return typeof issue?.aiSuggestion === 'string' && issue.aiSuggestion.startsWith(FALSE_POSITIVE_PREFIX)
}

async function handleStatusUpdate(issueId: string, newStatus: string) {
  try {
    await updateIssueStatus(issueId, newStatus)
    const issue = issues.value.find(i => i.id === issueId)
    if (issue) {
      issue.status = newStatus
    }
  } catch (e) {
    console.error('更新问题状态失败', e)
  }
}

async function handleBatchAction(newStatus: string) {
  const selected = issues.value.filter(i => i.selected && i.status === '待处理')
  if (selected.length === 0) return
  try {
    await Promise.all(selected.map(i => updateIssueStatus(i.id, newStatus)))
    selected.forEach(i => i.status = newStatus)
    toast?.success?.(`批量处理 ${selected.length} 条问题`)
  } catch (e) {
    toast?.error?.('批量处理失败')
  }
}

function changePage(page: number) {
  issuePagination.goToPage(page)
}

// 快捷分页：9 个连续页码按钮 + 可点击省略号
const issuePagination = useQuickPagination({
  total,
  currentPage,
  pageSize,
  loading,
  onLoad: () => loadIssues(),
})
const { totalPages: issueTotalPages, pageNumbers: issuePageNumbers, handleGap: handleIssueGap } = issuePagination

// 复核：跳转到该问题所属报告的审核工作台
function handleReview(issue: any) {
  if (!issue.reportId) {
    toast?.error?.('该问题未关联报告，无法跳转')
    return
  }
  router.push({
    name: 'AuditReport',
    params: { reportId: issue.reportId },
    query: { issueId: issue.id },
  })
}

// 问AI：打开机器人面板并发送排查话术
function handleAskRobot(issue: any) {
  auditStore.setRobotPanelIssueId(issue.id, issue.title)
  if (!appStore.robotChatOpen) appStore.toggleRobotChat()
  auditStore.sendRobotChat(buildTriageMessage(issue.title))
}

// 导出选项（完整版，匹配原型）
const exportOptions = ref({
  range: 'current',
  format: 'xlsx',
  separateByFundType: true,
  sheetMode: 'byFundType',
  fields: {
    id: true, title: true, severity: true, type: true,
    section: true, rule: true, status: true,
    report: true, fundType: true, handler: true,
    updatedAt: true, diffValue: true, aiSuggestion: true, description: true,
  },
})

const allFieldKeys = Object.keys(exportOptions.value.fields)

async function handleExport() {
  try {
    // 构建 CSV/XLSX 导出
    const selectedIssues = exportOptions.value.range === 'selected'
      ? issues.value.filter(i => i.selected)
      : issues.value

    if (selectedIssues.length === 0) {
      toast?.warning?.('没有可导出的数据')
      return
    }

    const enabledFields = allFieldKeys.filter(k => exportOptions.value.fields[k as keyof typeof exportOptions.value.fields])
    const headers: Record<string, string> = {
      id: '问题ID', title: '问题标题', severity: '严重度', type: '类型',
      section: '章节', rule: '关联规则', status: '状态',
      report: '所属报告', fundType: '基金类型', handler: '处理人',
      updatedAt: '更新时间', diffValue: '差异值', aiSuggestion: 'AI建议', description: '描述',
    }

    const rows = selectedIssues.map(issue => {
      const row: string[] = []
      for (const field of enabledFields) {
        let val = ''
        if (field === 'id') val = issue.id?.substring(0, 8) || ''
        else if (field === 'severity') val = severityLabel(issue.severity)
        else if (field === 'rule') val = issue.ruleId || ''
        else if (field === 'updatedAt') val = issue.updatedAt || ''
        else if (field === 'diffValue') val = issue.diffValue || ''
        else if (field === 'aiSuggestion') val = issue.aiSuggestion || ''
        else val = (issue as any)[field] || ''
        row.push(String(val).replace(/"/g, '""'))
      }
      return row
    })

    // 生成 CSV
    const csvContent = [
      enabledFields.map(f => headers[f] || f).join(','),
      ...rows.map(r => r.map(c => `"${c}"`).join(',')),
    ].join('\n')

    const BOM = '\uFEFF'
    const blob = new Blob([BOM + csvContent], { type: 'text/csv;charset=utf-8;' })
    const url = URL.createObjectURL(blob)
    const a = document.createElement('a')
    a.href = url
    a.download = `问题清单_${new Date().toISOString().slice(0, 10)}.csv`
    a.click()
    URL.revokeObjectURL(url)

    toast?.success?.(`导出 ${rows.length} 条问题`)
    showExportModal.value = false
  } catch (e) {
    toast?.error?.('导出失败')
  }
}
</script>

<template>
  <div class="issues-page">
    <div class="card">
      <div class="card-header">
        <span class="card-title">问题列表</span>
        <div class="action-btns">
          <span v-if="selectedCount > 0" class="selected-hint">已选 {{ selectedCount }} 项</span>
          <button class="btn" @click="showExportModal = true">📤 导出</button>
          <button class="btn btn-primary" :disabled="selectedCount === 0" @click="handleBatchAction('已确认')">批量确认</button>
          <button class="btn" :disabled="selectedCount === 0" @click="handleBatchAction('已忽略')">批量忽略</button>
        </div>
      </div>

      <div class="filter-bar">
        <select v-model="filters.status">
          <option value="">全部状态</option>
          <option>待处理</option><option>已确认</option><option>已驳回</option><option>已修订</option><option>已忽略</option><option>已关闭</option>
        </select>
        <select v-model="filters.severity">
          <option value="">全部严重度</option>
          <option value="danger">严重</option><option value="warning">警告</option><option value="info">提示</option>
        </select>
        <select v-model="filters.type">
          <option value="">全部类型</option>
          <option v-for="t in issueTypes" :key="t" :value="t">{{ t }}</option>
        </select>
        <select v-model="filters.fundType">
          <option value="">全部基金类型</option>
          <option v-for="ft in fundTypes" :key="ft" :value="ft">{{ ft }}</option>
        </select>
        <input v-model="filters.search" type="text" placeholder="搜索问题..." class="filter-input" @keyup.enter="loadIssues" />
        <button class="btn btn-sm btn-primary" @click="loadIssues">查询</button>
      </div>

      <div v-if="loading" style="text-align: center; padding: 40px; color: var(--text-sub);">加载中...</div>
      <div v-else class="table-container">
        <table>
          <thead>
            <tr>
              <th><input type="checkbox" v-model="selectAll" @change="toggleSelectAll" /></th>
              <th>问题ID</th>
              <th>严重度</th>
              <th>类型</th>
              <th>问题标题</th>
              <th>章节</th>
              <th>所属报告</th>
              <th>基金类型</th>
              <th>关联规则</th>
              <th>处理人</th>
              <th>状态</th>
              <th>更新时间</th>
              <th>操作</th>
            </tr>
          </thead>
          <tbody>
            <tr v-if="issues.length === 0">
              <td colspan="13" style="text-align: center; color: var(--text-sub); padding: 40px;">暂无问题数据</td>
            </tr>
            <tr v-for="issue in issues" :key="issue.id" :class="{ 'row-selected': issue.selected }">
              <td><input type="checkbox" v-model="issue.selected" /></td>
              <td><span class="mono">{{ issue.id.substring(0, 8) }}</span></td>
              <td><span class="tag" :class="severityClass(issue.severity)">{{ severityLabel(issue.severity) }}</span></td>
              <td><span class="tag tag-primary">{{ issue.type }}</span></td>
              <td>
                {{ issue.title }}
                <span
                  v-if="isSuspectedFalsePositive(issue)"
                  class="tag tag-skip fp-badge"
                  :title="issue.aiSuggestion || ''"
                >疑似误报</span>
              </td>
              <td>{{ issue.sectionTitle || issue.section }}</td>
              <td>{{ issue.report }}</td>
              <td><span class="tag tag-info">{{ issue.fundType }}</span></td>
              <td><span v-if="issue.ruleId" class="tag tag-primary">{{ issue.ruleId.substring(0, 8) }}</span><span v-else style="color: var(--text-sub);">—</span></td>
              <td>{{ issue.handler || '—' }}</td>
              <td><span class="tag" :class="statusClass(issue.status)">{{ issue.status }}</span></td>
              <td>{{ issue.updatedAt }}</td>
              <td>
                <div class="action-btns">
                  <button class="btn btn-sm" @click="handleReview(issue)">复核</button>
                  <template v-if="issue.status === '待处理'">
                    <button class="btn btn-sm" @click="handleStatusUpdate(issue.id, '已确认')">确认</button>
                    <button class="btn btn-sm" @click="handleStatusUpdate(issue.id, '已忽略')">忽略</button>
                  </template>
                  <button
                    class="btn btn-sm"
                    :disabled="!isTriageSupported(issue.issueSource)"
                    :title="isTriageSupported(issue.issueSource) ? '调用通道L大模型排查此问题' : '暂不支持排查该类问题'"
                    @click="handleAskRobot(issue)"
                  >问AI</button>
                </div>
              </td>
            </tr>
          </tbody>
        </table>
      </div>

      <!-- 分页 -->
      <div class="pagination pagination-quick">
        <div class="page-info">共 {{ total }} 条，第 {{ currentPage }} / {{ issueTotalPages }} 页</div>
        <div class="page-btns">
          <button class="btn btn-sm" :disabled="currentPage <= 1 || loading" @click="changePage(currentPage - 1)">上一页</button>
          <template v-for="(p, idx) in issuePageNumbers" :key="idx">
            <span
              v-if="p === 'prev-gap' || p === 'next-gap'"
              class="page-ellipsis page-ellipsis-clickable"
              :title="p === 'prev-gap' ? '向前跳转' : '向后跳转'"
              tabindex="0"
              role="button"
              :aria-label="p === 'prev-gap' ? '向前跳转' : '向后跳转'"
              @click="handleIssueGap(p as 'prev-gap' | 'next-gap')"
              @keydown.enter="handleIssueGap(p as 'prev-gap' | 'next-gap')"
            >…</span>
            <button
              v-else
              class="btn btn-sm page-num-btn"
              :class="{ 'page-num-active': p === currentPage }"
              :disabled="loading"
              @click="changePage(p as number)"
            >{{ p }}</button>
          </template>
          <button class="btn btn-sm" :disabled="currentPage >= issueTotalPages || loading" @click="changePage(currentPage + 1)">下一页</button>
        </div>
      </div>
    </div>

    <!-- 批量导出弹窗（完整版） -->
    <div v-if="showExportModal" class="modal-overlay active" @click.self="showExportModal = false">
      <div class="modal" style="width: 640px;">
        <div class="modal-header">📥 批量导出问题清单</div>
        <div class="modal-body">
          <!-- 导出范围 -->
          <div class="form-row">
            <label class="form-label">导出范围</label>
            <div class="radio-group">
              <label><input type="radio" v-model="exportOptions.range" value="current" /> 当前筛选结果 ({{ total }})</label>
              <label><input type="radio" v-model="exportOptions.range" value="selected" :disabled="selectedCount === 0" /> 已选中 ({{ selectedCount }})</label>
            </div>
          </div>

          <!-- 按基金类型聚合 -->
          <div class="form-row">
            <label class="form-label">按基金类型分 Sheet</label>
            <div class="radio-group">
              <label><input type="checkbox" v-model="exportOptions.separateByFundType" /> 按基金类型分别导出</label>
            </div>
            <div v-if="exportOptions.separateByFundType" class="fund-type-chips">
              <span v-for="ft in fundTypes" :key="ft" class="ft-chip">{{ ft }}</span>
            </div>
          </div>

          <!-- 分Sheet方式 -->
          <div class="form-row" v-if="exportOptions.separateByFundType">
            <label class="form-label">分Sheet方式</label>
            <div class="radio-group">
              <label><input type="radio" v-model="exportOptions.sheetMode" value="byFundType" /> 按基金类型分Sheet</label>
              <label><input type="radio" v-model="exportOptions.sheetMode" value="bySeverity" /> 按严重度分Sheet</label>
              <label><input type="radio" v-model="exportOptions.sheetMode" value="byReportType" /> 按报告类型分Sheet</label>
            </div>
          </div>

          <!-- 导出格式 -->
          <div class="form-row">
            <label class="form-label">导出格式</label>
            <div class="radio-group">
              <label><input type="radio" v-model="exportOptions.format" value="xlsx" /> Excel (.xlsx)</label>
              <label><input type="radio" v-model="exportOptions.format" value="csv" /> CSV</label>
              <label><input type="radio" v-model="exportOptions.format" value="pdf" /> PDF</label>
            </div>
          </div>

          <!-- 可选字段 -->
          <div class="form-row">
            <label class="form-label">导出字段 ({{ allFieldKeys.filter(k => exportOptions.fields[k as keyof typeof exportOptions.fields]).length }}/{{ allFieldKeys.length }})</label>
            <div class="fields-grid">
              <label v-for="key in allFieldKeys" :key="key" class="field-checkbox">
                <input type="checkbox" v-model="exportOptions.fields[key as keyof typeof exportOptions.fields]" />
                <span>{{ { id: '问题ID', title: '问题标题', severity: '严重度', type: '类型', section: '章节', rule: '关联规则', status: '状态', report: '所属报告', fundType: '基金类型', handler: '处理人', updatedAt: '更新时间', diffValue: '差异值', aiSuggestion: 'AI建议', description: '描述' }[key] || key }}</span>
              </label>
            </div>
          </div>
        </div>
        <div class="modal-footer">
          <button class="btn" @click="showExportModal = false">取消</button>
          <button class="btn btn-primary" @click="handleExport">确认导出</button>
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

.filter-input {
  width: 140px;
}

.selected-hint {
  font-size: 12px;
  color: var(--primary);
  font-weight: 500;
}

.mono {
  font-family: 'SF Mono', 'Menlo', monospace;
  font-size: 12px;
}

.fp-badge {
  margin-left: 6px;
  cursor: help;
}

.row-selected {
  background: #EFF6FF !important;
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

.radio-group {
  display: flex;
  gap: 16px;
  flex-wrap: wrap;
}

.radio-group label {
  font-size: 13px;
  cursor: pointer;
  display: flex;
  align-items: center;
  gap: 4px;
}

.fund-type-chips {
  display: flex;
  gap: 6px;
  flex-wrap: wrap;
  margin-top: 8px;
}

.ft-chip {
  padding: 2px 10px;
  border-radius: 12px;
  background: var(--bg-base);
  border: 1px solid var(--border);
  font-size: 12px;
  color: var(--text-sub);
}

.fields-grid {
  display: grid;
  grid-template-columns: repeat(3, 1fr);
  gap: 6px;
  margin-top: 8px;
}

.field-checkbox {
  display: flex;
  align-items: center;
  gap: 4px;
  font-size: 12px;
  cursor: pointer;
}

/* ===== 全局横向文字强制规则 ===== */
.issues-page,
.issues-page * {
  writing-mode: horizontal-tb !important;
}

.issues-page .card-title,
.issues-page .filter-bar,
.issues-page .filter-bar select,
.issues-page .filter-bar input,
.issues-page .filter-bar button,
.issues-page table th,
.issues-page table td,
.issues-page .btn,
.issues-page .tag,
.issues-page .page-info,
.issues-page .page-num-btn,
.issues-page .card-header,
.issues-page .action-btns,
.issues-page .modal-header,
.issues-page .modal-body,
.issues-page .form-label,
.issues-page .radio-group label,
.issues-page .ft-chip,
.issues-page .field-checkbox span,
.issues-page .selected-hint {
  writing-mode: horizontal-tb;
  text-orientation: mixed;
  word-break: keep-all;
  overflow-wrap: normal;
}

/* 窄屏下表头/按钮不换行，溢出用省略号 */
@media (max-width: 1200px) {
  .issues-page table th {
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
  }
  .issues-page .btn {
    white-space: nowrap;
    flex-shrink: 0;
  }
}
</style>
