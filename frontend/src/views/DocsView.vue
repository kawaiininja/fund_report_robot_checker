<script setup lang="ts">
/**
 * 文档库
 * 增强版：5个Tab各有数据 + 完整上传弹窗(文档类型+所属基金+报告期) + 版本链样式
 * 定期报告对接真实API，其余Tab有Mock数据
 */
import { ref, onMounted, watch, computed } from 'vue'
import { useRouter } from 'vue-router'
import { listReports, uploadReports, batchExportDocs } from '@/api/report'
import { useQuickPagination } from '@/composables/useQuickPagination'
import { inject } from 'vue'

const router = useRouter()
const toast: any = inject('toast')

const activeTab = ref('periodic')
const showUploadModal = ref(false)
const loading = ref(false)

const stats = ref([
  { label: '历史报告', count: 0, icon: '📄', color: 'blue' },
  { label: '合同文件', count: 12, icon: '📋', color: 'green' },
  { label: '招股书', count: 8, icon: '📑', color: 'purple' },
  { label: '问题库', count: 0, icon: '⚠️', color: 'orange' },
  { label: '标准模板', count: 18, icon: '📐', color: 'cyan' },
])

const tabs = ref([
  { key: 'periodic', label: '定期报告', count: 0 },
  { key: 'legal', label: '法律文件', count: 12 },
  { key: 'notice', label: '临时公告', count: 0 },
  { key: 'issues', label: '历史问题库', count: 0 },
  { key: 'template', label: '标准模板', count: 18 },
])

const docs = ref<any[]>([])
const total = ref(0)
const currentPage = ref(1)
const pageSize = ref(10)

const selectAll = ref(false)
function toggleSelectAll() {
  docs.value.forEach(d => d.selected = selectAll.value)
}

const filters = ref({
  type: '',
  fund: '',
  status: '',
  timeRange: '',
  search: '',
})

const docTypeOptions = ['基金合同', '托管协议', '招募说明书', '产品资料概要', '临时公告', '审核底稿', '历史问题记录', '定期报告']
const fundOptions = ['华安策略优选混合', '华安创新证券', '华安安心收益债券', '华安现金富利货币', '华安沪深300ETF联接']
const timeRangeOptions = ['近1周', '近1月', '近3月', '近6月', '近1年', '全部']

// 文档关联关系图数据
const relationGraph = ref({
  fundName: '华安策略优选混合',
  fundCode: '005123',
  nodes: [
    { id: 'contract', label: '基金合同', type: '法律文件', status: 'active', desc: '基础法律文件' },
    { id: 'prospectus', label: '招募说明书', type: '法律文件', status: 'active', desc: '衍生自合同' },
    { id: 'summary', label: '产品资料概要', type: '法律文件', status: 'active', desc: '摘要文件' },
    { id: 'q4', label: '2025Q4 四季报', type: '定期报告', status: 'completed', desc: '审核完成' },
    { id: 'q3', label: '2025Q3 三季报', type: '定期报告', status: 'completed', desc: '审核完成' },
    { id: 'mid', label: '2025年中 半年报', type: '定期报告', status: 'completed', desc: '审核完成' },
    { id: 'annual', label: '2025年年报', type: '定期报告', status: 'auditing', desc: '审核中' },
  ],
  links: [
    { from: 'contract', to: 'prospectus', label: '衍生' },
    { from: 'prospectus', to: 'summary', label: '摘要' },
    { from: 'summary', to: 'q4', label: '披露' },
    { from: 'q4', to: 'q3', label: '跨期' },
    { from: 'q3', to: 'mid', label: '跨期' },
    { from: 'mid', to: 'annual', label: '跨期' },
  ],
})

// 预计算节点位置（双行布局）
const graphLayout = computed(() => {
  const nodeW = 130
  const nodeH = 52
  const gapX = 20
  const gapY = 60
  const startX = 20
  const legalNodes = relationGraph.value.nodes.filter(n => n.type === '法律文件')
  const reportNodes = relationGraph.value.nodes.filter(n => n.type === '定期报告')

  const positions: Record<string, { x: number; y: number }> = {}

  // 上行：法律文件居中
  const legalTotalW = legalNodes.length * nodeW + (legalNodes.length - 1) * gapX
  const reportTotalW = reportNodes.length * nodeW + (reportNodes.length - 1) * gapX
  const maxRowW = Math.max(legalTotalW, reportTotalW)

  const legalStartX = startX + (maxRowW - legalTotalW) / 2
  legalNodes.forEach((n, i) => {
    positions[n.id] = { x: legalStartX + i * (nodeW + gapX), y: 16 }
  })

  // 下行：定期报告
  const reportStartX = startX + (maxRowW - reportTotalW) / 2
  reportNodes.forEach((n, i) => {
    positions[n.id] = { x: reportStartX + i * (nodeW + gapX), y: 16 + nodeH + gapY }
  })

  const svgW = maxRowW + startX * 2
  const svgH = 16 + (nodeH + gapY) * 2

  return { positions, nodeW, nodeH, svgW, svgH, legalNodes, reportNodes }
})

// 各Tab Mock数据
const legalDocs = [
  { id: 'L001', name: '华安策略优选混合_基金合同.pdf', fund: '华安策略优选混合', type: '基金合同', version: '终稿', auditStatus: '—', uploadTime: '2020-03-15', selected: false },
  { id: 'L002', name: '华安策略优选混合_托管协议.pdf', fund: '华安策略优选混合', type: '托管协议', version: '终稿', auditStatus: '—', uploadTime: '2020-03-15', selected: false },
  { id: 'L003', name: '华安创新证券_基金合同.pdf', fund: '华安创新证券', type: '基金合同', version: '终稿', auditStatus: '—', uploadTime: '2019-06-20', selected: false },
  { id: 'L004', name: '华安安心收益债券_招募说明书.pdf', fund: '华安安心收益债券', type: '招募说明书', version: '更新稿', auditStatus: '—', uploadTime: '2025-12-01', selected: false },
]

const noticeDocs = [
  { id: 'N001', name: '华安策略优选混合_基金经理变更公告.pdf', fund: '华安策略优选混合', type: '人事变更', version: '—', auditStatus: '—', uploadTime: '2026-02-15', selected: false },
  { id: 'N002', name: '华安现金富利货币_分红公告.pdf', fund: '华安现金富利货币', type: '分红公告', version: '—', auditStatus: '—', uploadTime: '2026-03-20', selected: false },
]

const templateDocs = [
  { id: 'T001', name: '公募基金季报模板.docx', fund: '—', type: '季报模板', version: 'v3.2', auditStatus: '—', uploadTime: '2026-01-10', selected: false },
  { id: 'T002', name: '公募基金年报模板.docx', fund: '—', type: '年报模板', version: 'v4.1', auditStatus: '—', uploadTime: '2025-12-15', selected: false },
  { id: 'T003', name: '公募基金半年报模板.docx', fund: '—', type: '半年报模板', version: 'v3.0', auditStatus: '—', uploadTime: '2025-11-20', selected: false },
]

const issueDocs = [
  { id: 'IL001', name: '2025Q4_常见问题汇总.xlsx', fund: '—', type: '问题汇总', version: '—', auditStatus: '—', uploadTime: '2026-01-30', selected: false },
]

function auditStatusClass(s: string) {
  const map: Record<string, string> = {
    '待审核': 'tag-info',
    '审核中': 'tag-warning',
    '审核完成': 'tag-success',
    '已完成': 'tag-success',
    '已归档': 'tag-skip',
  }
  return map[s] || 'tag-skip'
}

function versionStyle(version: string) {
  if (version === '初稿') return 'tag-info'
  if (version === '修改稿' || version === '更新稿') return 'tag-warning'
  if (version === '终稿') return 'tag-success'
  return 'tag-skip'
}

// 报告类型强制中文化：英文代码标识符一律转为中文显示，已是中文的透传
const REPORT_TYPE_CN_MAP: Record<string, string> = {
  annual: '年度报告',
  semi: '半年度报告',
  quarterly: '季度报告',
  q1: '第一季度报告',
  q2: '第二季度报告',
  q3: '第三季度报告',
  q4: '第四季度报告',
}

function reportTypeLabel(type: string): string {
  if (!type) return '—'
  // 已是中文直接返回
  if (/[\u4e00-\u9fa5]/.test(type)) return type
  const lower = type.toLowerCase()
  return REPORT_TYPE_CN_MAP[lower] || type
}

async function loadDocs() {
  if (activeTab.value !== 'periodic') {
    // 其他Tab使用Mock数据
    const mockMap: Record<string, any[]> = {
      legal: legalDocs,
      notice: noticeDocs,
      template: templateDocs,
      issues: issueDocs,
    }
    docs.value = (mockMap[activeTab.value] || []).map(d => ({ ...d }))
    total.value = docs.value.length
    return
  }
  loading.value = true
  try {
    const data = await listReports({
      page: currentPage.value,
      pageSize: pageSize.value,
      // 定期报告模块仅展示审核状态为"已完成"的报告
      status: '已完成',
    })
    docs.value = data.items.map(r => ({
      id: r.id,
      name: `${r.fund?.code || '—'}_${r.fund?.name || '未知'}_${r.periodEnd}_${reportTypeLabel(r.reportType)}.pdf`,
      fund: r.fund?.name || '未知基金',
      type: reportTypeLabel(r.reportType),
      version: r.version,
      size: '—',
      uploadTime: r.createdAt ? new Date(r.createdAt).toLocaleString('zh-CN') : '—',
      auditStatus: r.status,
      selected: false,
    }))
    total.value = data.total
    stats.value[0].count = data.total
    tabs.value[0].count = data.total
  } catch (e) {
    console.error('加载文档列表失败', e)
  } finally {
    loading.value = false
  }
}

onMounted(() => {
  loadDocs()
})

// 快捷分页：9 个连续页码按钮 + 可点击省略号
const docPagination = useQuickPagination({
  total,
  currentPage,
  pageSize,
  loading,
  onLoad: () => loadDocs(),
})
const { totalPages: docTotalPages, pageNumbers: docPageNumbers, goToPage: goToDocPage, handleGap: handleDocGap } = docPagination

watch(() => activeTab.value, () => {
  currentPage.value = 1
  loadDocs()
})

// ---- 文档预览 ----
function handleDocPreview(doc: any) {
  // 定期报告跳转审核工作台只读视图，其他 Tab 暂用 toast 提示
  if (activeTab.value === 'periodic' && doc.id) {
    router.push(`/audit?reportId=${doc.id}`)
  } else {
    toast?.success?.('预览已打开')
  }
}

// ---- 上传功能 ----
const uploadForm = ref({
  docType: '定期报告',
  fund: '',
  period: '',
  version: '',
})
const uploadQueue = ref<{ file: File; status: string }[]>([])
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
    await uploadReports(uploadQueue.value.map(u => u.file), (fileName, status) => {
      const item = uploadQueue.value.find(u => u.file.name === fileName)
      if (item) item.status = status
    })
    const successCount = uploadQueue.value.filter(u => u.status === '识别成功').length
    if (successCount > 0) toast?.success?.(`成功上传 ${successCount} 份文档`)
    uploadQueue.value = []
    showUploadModal.value = false
    loadDocs()
  } catch (e) {
    toast?.error?.('上传失败')
  } finally {
    uploading.value = false
  }
}

// ---- 批量导出功能 ----
const exporting = ref(false)
async function handleBatchExport() {
  exporting.value = true
  try {
    const selectedIds = docs.value.filter(d => d.selected).map(d => d.id)
    const blob = await batchExportDocs({
      tab: activeTab.value,
      ids: selectedIds.length > 0 ? selectedIds : undefined,
      format: 'xlsx',
    })
    const url = URL.createObjectURL(blob)
    const a = document.createElement('a')
    a.href = url
    a.download = `文档库_${activeTab.value}_${new Date().toISOString().slice(0, 10)}.xlsx`
    a.click()
    URL.revokeObjectURL(url)
    toast?.success?.(selectedIds.length > 0 ? `已导出 ${selectedIds.length} 份文档` : '批量导出成功')
  } catch (e) {
    toast?.error?.('导出失败，请稍后重试')
  } finally {
    exporting.value = false
  }
}

// ---- 单个文档下载 ----
async function handleDocDownload(doc: any) {
  try {
    if (activeTab.value === 'periodic' && doc.id) {
      const { downloadReport } = await import('@/api/report')
      const blob = await downloadReport(doc.id)
      const url = URL.createObjectURL(blob)
      const a = document.createElement('a')
      a.href = url
      a.download = doc.name || '文档.pdf'
      a.click()
      URL.revokeObjectURL(url)
    } else {
      toast?.success?.('下载已开始')
    }
  } catch (e) {
    toast?.error?.('下载失败')
  }
}
</script>

<template>
  <div class="docs-page">
    <!-- 统计卡片 -->
    <div class="stats-grid">
      <div v-for="stat in stats" :key="stat.label" class="stat-card" :class="'stat-' + stat.color">
        <div class="stat-icon">{{ stat.icon }}</div>
        <div class="stat-info">
          <div class="stat-count">{{ stat.count.toLocaleString() }}</div>
          <div class="stat-label">{{ stat.label }}</div>
        </div>
      </div>
    </div>

    <div class="card">
      <div class="card-header">
        <span class="card-title">文档库</span>
        <div class="action-btns">
          <button class="btn" :disabled="exporting" @click="handleBatchExport">{{ exporting ? '导出中...' : '📤 批量导出' }}</button>
          <button class="btn btn-primary" @click="showUploadModal = true">📥 上传文档</button>
        </div>
      </div>

      <!-- Tab 切换 -->
      <div class="tab-bar">
        <span
          v-for="tab in tabs"
          :key="tab.key"
          class="tab-item"
          :class="{ active: activeTab === tab.key }"
          @click="activeTab = tab.key"
        >
          {{ tab.label }}
          <span class="tab-count">{{ tab.count }}</span>
        </span>
      </div>

      <div class="filter-bar">
        <input v-model="filters.search" type="text" placeholder="搜索文档名称/编号..." style="width: 200px;" />
        <select v-model="filters.type">
          <option value="">全部文档类型</option>
          <option v-for="t in docTypeOptions" :key="t">{{ t }}</option>
        </select>
        <select v-model="filters.fund">
          <option value="">全部基金</option>
          <option v-for="f in fundOptions" :key="f">{{ f }}</option>
        </select>
        <select v-model="filters.timeRange">
          <option value="">时间范围</option>
          <option v-for="t in timeRangeOptions" :key="t">{{ t }}</option>
        </select>
        <button class="btn btn-primary btn-sm">🔍 查询</button>
        <button class="btn btn-sm" @click="filters = { type: '', fund: '', status: '', timeRange: '', search: '' }">↺ 重置</button>
      </div>

      <div v-if="loading" style="text-align: center; padding: 40px; color: var(--text-sub);">加载中...</div>
      <div v-else class="table-container">
        <table>
          <thead>
            <tr>
              <th v-if="activeTab === 'periodic'"><input type="checkbox" v-model="selectAll" @change="toggleSelectAll" /></th>
              <th>文档名称</th>
              <th>基金/来源</th>
              <th>类型</th>
              <th>版本</th>
              <th>版本链</th>
              <th v-if="activeTab === 'periodic'">审核状态</th>
              <th>上传时间</th>
              <th>操作</th>
            </tr>
          </thead>
          <tbody>
            <tr v-if="docs.length === 0">
              <td :colspan="activeTab === 'periodic' ? 9 : 8" style="text-align: center; color: var(--text-sub); padding: 40px;">暂无文档数据</td>
            </tr>
            <tr v-for="doc in docs" :key="doc.id" :class="{ 'row-selected': doc.selected }">
              <td v-if="activeTab === 'periodic'"><input type="checkbox" v-model="doc.selected" /></td>
              <td>{{ doc.name }}</td>
              <td>{{ doc.fund }}</td>
              <td>{{ doc.type }}</td>
              <td>
                <span class="tag" :class="versionStyle(doc.version)">{{ doc.version }}</span>
              </td>
              <td>
                <span v-if="doc.version && doc.version !== '终稿' && doc.version !== '—'" class="version-chain-mini" :title="`${doc.version} → 修改稿 → 终稿`">🔗 {{ doc.version }}→终稿</span>
                <span v-else-if="doc.version === '终稿'" class="tag tag-success" style="font-size: 10px;">✓ 终稿</span>
                <span v-else style="color: var(--text-sub);">—</span>
              </td>
              <td v-if="activeTab === 'periodic'">
                <span class="tag" :class="auditStatusClass(doc.auditStatus)">{{ doc.auditStatus }}</span>
              </td>
              <td>{{ doc.uploadTime }}</td>
              <td>
                <div class="action-btns">
                  <button class="btn btn-sm" @click="handleDocPreview(doc)">👁 预览</button>
                  <button class="btn btn-sm" @click="handleDocDownload(doc)">下载</button>
                </div>
              </td>
            </tr>
          </tbody>
        </table>
      </div>

      <!-- 分页 -->
      <div v-if="activeTab === 'periodic'" class="pagination pagination-quick">
        <div class="page-info">共 {{ total }} 条，第 {{ currentPage }} / {{ docTotalPages }} 页</div>
        <div class="page-btns">
          <button class="btn btn-sm" :disabled="currentPage <= 1 || loading" @click="goToDocPage(currentPage - 1)">上一页</button>
          <template v-for="(p, idx) in docPageNumbers" :key="idx">
            <span
              v-if="p === 'prev-gap' || p === 'next-gap'"
              class="page-ellipsis page-ellipsis-clickable"
              :title="p === 'prev-gap' ? '向前跳转' : '向后跳转'"
              tabindex="0"
              role="button"
              :aria-label="p === 'prev-gap' ? '向前跳转' : '向后跳转'"
              @click="handleDocGap(p as 'prev-gap' | 'next-gap')"
              @keydown.enter="handleDocGap(p as 'prev-gap' | 'next-gap')"
            >…</span>
            <button
              v-else
              class="btn btn-sm page-num-btn"
              :class="{ 'page-num-active': p === currentPage }"
              :disabled="loading"
              @click="goToDocPage(p as number)"
            >{{ p }}</button>
          </template>
          <button class="btn btn-sm" :disabled="currentPage >= docTotalPages || loading" @click="goToDocPage(currentPage + 1)">下一页</button>
        </div>
      </div>
    </div>

    <!-- 文档关联关系图 -->
    <div v-if="activeTab === 'periodic' || activeTab === 'legal'" class="card" style="margin-top: 16px;">
      <div class="card-header">
        <span class="card-title">🔗 文档关联关系</span>
        <div class="action-btns">
          <select v-model="relationGraph.fundName" style="padding: 4px 8px; border: 1px solid var(--border); border-radius: 4px; font-size: 12px;">
            <option v-for="f in fundOptions" :key="f">{{ f }}</option>
          </select>
        </div>
      </div>
      <div class="relation-graph">
        <!-- 行标签 -->
        <div class="relation-row-labels">
          <div class="row-label legal-label">法律文件</div>
          <div class="row-label report-label">定期报告</div>
        </div>
        <!-- SVG 图 -->
        <div class="relation-svg-wrap">
          <svg :viewBox="`0 0 ${graphLayout.svgW} ${graphLayout.svgH}`" width="100%" :style="{ maxHeight: graphLayout.svgH + 'px' }">
            <defs>
              <marker id="arrowhead" markerWidth="8" markerHeight="6" refX="8" refY="3" orient="auto">
                <polygon points="0 0, 8 3, 0 6" fill="#94A3B8" />
              </marker>
              <marker id="arrowhead-highlight" markerWidth="8" markerHeight="6" refX="8" refY="3" orient="auto">
                <polygon points="0 0, 8 3, 0 6" fill="#6366F1" />
              </marker>
            </defs>
            <!-- 连线 -->
            <g v-for="(link, i) in relationGraph.links" :key="'l'+i">
              <line
                :x1="graphLayout.positions[link.from].x + graphLayout.nodeW"
                :y1="graphLayout.positions[link.from].y + graphLayout.nodeH / 2"
                :x2="graphLayout.positions[link.to].x"
                :y2="graphLayout.positions[link.to].y + graphLayout.nodeH / 2"
                stroke="#CBD5E1" stroke-width="1.5" stroke-dasharray="4 2"
                marker-end="url(#arrowhead)"
              />
              <text
                :x="(graphLayout.positions[link.from].x + graphLayout.nodeW + graphLayout.positions[link.to].x) / 2"
                :y="Math.min(graphLayout.positions[link.from].y, graphLayout.positions[link.to].y) + graphLayout.nodeH / 2 - 8"
                text-anchor="middle" font-size="10" fill="#94A3B8"
              >{{ link.label }}</text>
            </g>
            <!-- 节点 -->
            <g v-for="node in relationGraph.nodes" :key="node.id" class="graph-node">
              <rect
                :x="graphLayout.positions[node.id].x"
                :y="graphLayout.positions[node.id].y"
                :width="graphLayout.nodeW"
                :height="graphLayout.nodeH"
                rx="8"
                :fill="node.type === '法律文件' ? '#EEF2FF' : node.status === 'auditing' ? '#FEF3C7' : '#F0FDF4'"
                :stroke="node.type === '法律文件' ? '#C7D2FE' : node.status === 'auditing' ? '#FCD34D' : '#BBF7D0'"
                stroke-width="1.5"
              />
              <text
                :x="graphLayout.positions[node.id].x + graphLayout.nodeW / 2"
                :y="graphLayout.positions[node.id].y + 22"
                text-anchor="middle" font-size="12" font-weight="600"
                :fill="node.type === '法律文件' ? '#4338CA' : node.status === 'auditing' ? '#92400E' : '#166534'"
              >{{ node.label.split(/[\s\n]/)[0] }}</text>
              <text
                :x="graphLayout.positions[node.id].x + graphLayout.nodeW / 2"
                :y="graphLayout.positions[node.id].y + 38"
                text-anchor="middle" font-size="10" fill="#64748B"
              >{{ node.label.split(/[\s\n]/).slice(1).join(' ') || node.desc }}</text>
            </g>
          </svg>
        </div>
        <!-- 图例 -->
        <div class="relation-legend">
          <span class="rl-item"><span class="rl-dot" style="background: #C7D2FE;"></span>法律文件</span>
          <span class="rl-item"><span class="rl-dot" style="background: #BBF7D0;"></span>已完成报告</span>
          <span class="rl-item"><span class="rl-dot" style="background: #FCD34D;"></span>审核中</span>
          <span class="rl-item" style="margin-left: auto; font-size: 11px; color: var(--text-sub);">虚线箭头表示文档间关联</span>
        </div>
      </div>
    </div>

    <!-- 上传文档弹窗（完整版） -->
    <div v-if="showUploadModal" class="modal-overlay active" @click.self="!uploading && (showUploadModal = false)">
      <div class="modal" style="width: 560px;">
        <div class="modal-header">📥 上传文档到库</div>
        <div class="modal-body">
          <div class="form-row">
            <label class="form-label">文档类型 <span class="required">*</span></label>
            <select v-model="uploadForm.docType" class="form-select">
              <option>定期报告</option><option>法律文件</option><option>临时公告</option><option>历史问题库</option><option>标准模板</option>
            </select>
          </div>
          <div class="form-row">
            <label class="form-label">所属基金</label>
            <input v-model="uploadForm.fund" class="form-input" placeholder="输入基金代码或名称" />
          </div>
          <div class="form-row" v-if="uploadForm.docType === '定期报告'">
            <label class="form-label">报告期</label>
            <select v-model="uploadForm.period" class="form-select">
              <option value="">请选择</option>
              <option>2026Q1</option><option>2025Q4</option><option>2025年中</option><option>2025Q3</option>
            </select>
          </div>
          <div class="form-row">
            <label class="form-label">版本说明</label>
            <input v-model="uploadForm.version" class="form-input" placeholder="如：初稿、修改稿、终稿" />
          </div>
          <!-- 拖拽上传区 -->
          <div
            class="upload-zone"
            @dragover.prevent
            @drop="handleFileDrop"
            @click="!uploading && fileInputRef?.click()"
          >
            <input ref="fileInputRef" type="file" multiple accept=".pdf,.docx,.xlsx" style="display: none;" @change="handleFileSelect" />
            <div class="upload-zone-icon">📄</div>
            <div>拖拽文件到此处，或 <span class="link">点击选择文件</span></div>
            <div style="font-size: 12px; color: var(--text-sub); margin-top: 4px;">支持 PDF / DOCX / XLSX 格式</div>
          </div>
          <!-- 上传队列 -->
          <div v-if="uploadQueue.length > 0" class="upload-queue">
            <div v-for="(item, index) in uploadQueue" :key="item.file.name" class="upload-queue-item">
              <span>📄</span>
              <span style="flex:1; overflow: hidden; text-overflow: ellipsis; white-space: nowrap;">{{ item.file.name }}</span>
              <span style="color: var(--text-sub); font-size: 12px;">{{ (item.file.size / 1024 / 1024).toFixed(1) }} MB</span>
              <button v-if="!uploading" class="btn btn-sm" @click="removeFromQueue(index)">✕</button>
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
  </div>
</template>

<style scoped>
.stats-grid {
  display: grid;
  grid-template-columns: repeat(5, 1fr);
  gap: 12px;
  margin-bottom: 16px;
}

.stat-card {
  background: var(--surface);
  border-radius: 8px;
  border: 1px solid var(--border);
  padding: 14px;
  display: flex;
  align-items: center;
  gap: 12px;
}

.stat-icon {
  width: 40px;
  height: 40px;
  border-radius: 8px;
  display: flex;
  align-items: center;
  justify-content: center;
  font-size: 20px;
}

.stat-blue .stat-icon { background: #DBEAFE; }
.stat-green .stat-icon { background: #DCFCE7; }
.stat-purple .stat-icon { background: #F3E8FF; }
.stat-orange .stat-icon { background: #FFEDD5; }
.stat-cyan .stat-icon { background: #CFFAFE; }

.stat-count {
  font-size: 20px;
  font-weight: 700;
}

.stat-label {
  font-size: 12px;
  color: var(--text-sub);
}

.action-btns {
  display: flex;
  gap: 6px;
}

.mono {
  font-family: 'SF Mono', 'Menlo', monospace;
  font-size: 12px;
}

.tab-count {
  font-size: 10px;
  background: var(--bg-base);
  padding: 0 5px;
  border-radius: 8px;
  margin-left: 4px;
  color: var(--text-sub);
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

.page-info { font-size: 12px; color: var(--text-sub); }
.page-btns { display: flex; gap: 4px; }
.page-btns .btn.active { background: var(--primary); color: white; border-color: var(--primary); }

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
  padding: 24px;
  text-align: center;
  cursor: pointer;
  margin-bottom: 12px;
  transition: border-color 0.2s;
}

.upload-zone:hover { border-color: var(--primary); }
.upload-zone-icon { font-size: 32px; margin-bottom: 6px; }
.link { color: var(--primary); cursor: pointer; text-decoration: underline; }

.required { color: var(--danger); }

.upload-queue {
  border: 1px solid var(--border);
  border-radius: 6px;
  max-height: 120px;
  overflow-y: auto;
}

.upload-queue-item {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 6px 12px;
  font-size: 12px;
  border-bottom: 1px solid var(--border);
}

.upload-queue-item:last-child { border-bottom: none; }

.version-chain-mini {
  font-size: 10px;
  color: var(--primary);
  cursor: help;
  white-space: nowrap;
}

/* 文档关联关系图 */
.relation-graph {
  padding: 8px 16px 12px;
  display: flex;
  align-items: stretch;
  gap: 0;
}

.relation-row-labels {
  display: flex;
  flex-direction: column;
  justify-content: space-around;
  padding: 8px 12px 8px 0;
  border-right: 1px solid var(--border);
  flex-shrink: 0;
  min-width: 70px;
}

.row-label {
  font-size: 11px;
  font-weight: 600;
  text-align: right;
  padding-right: 12px;
  white-space: nowrap;
}

.legal-label { color: #4338CA; }
.report-label { color: #166534; }

.relation-svg-wrap {
  flex: 1;
  overflow-x: auto;
  padding: 0 12px;
}

.relation-svg-wrap svg {
  display: block;
  min-width: 600px;
}

.graph-node rect {
  cursor: pointer;
  transition: filter 0.15s;
}

.graph-node:hover rect {
  filter: drop-shadow(0 2px 8px rgba(0, 0, 0, 0.12));
  stroke-width: 2;
}

.relation-legend {
  display: flex;
  align-items: center;
  gap: 16px;
  margin-top: 8px;
  padding-top: 8px;
  border-top: 1px solid var(--border);
  font-size: 12px;
}

.rl-item {
  display: flex;
  align-items: center;
  gap: 4px;
  color: var(--text-sub);
}

.rl-dot {
  width: 10px;
  height: 10px;
  border-radius: 3px;
  display: inline-block;
}
</style>
