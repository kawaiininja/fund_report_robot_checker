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
import {
  PERIODIC_NODES,
  LEGAL_NODES,
  LEGAL_LINKS,
  RECON_RULES,
  RULE_NUMERALS,
  computeReconLayout,
  type LayoutConfig,
  type ReconNode,
} from './reconGraph'

const router = useRouter()
const toast: any = inject('toast')

const activeTab = ref('periodic')
const showUploadModal = ref(false)
const loading = ref(false)

const stats = ref([
  { label: '历史报告', count: 0, icon: '📄', color: 'blue' },
  { label: '合同文件', count: 12, icon: '📋', color: 'green' },
  { label: '招股书', count: 8, icon: '📑', color: 'purple' },
])

const tabs = ref([
  { key: 'periodic', label: '定期报告', count: 0 },
  { key: 'legal', label: '法律文件', count: 12 },
  { key: 'notice', label: '临时公告', count: 0 },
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

const docTypeOptions = ['基金合同', '托管协议', '招募说明书', '产品资料概要', '临时公告', '审核底稿', '定期报告']
const fundOptions = ['华安策略优选混合', '华安创新证券', '华安安心收益债券', '华安现金富利货币', '华安沪深300ETF联接']
const timeRangeOptions = ['近1周', '近1月', '近3月', '近6月', '近1年', '全部']

// ---- 文档关联关系图（定期报告钩稽关系） ----
const LAYOUT_CONFIG: LayoutConfig = { nodeW: 110, nodeH: 46, gapX: 36, gapY: 56, startX: 20 }

// 基金选择器：纯示意标签，8 条规则对所有基金通用（方案 A 纯可视化）
const selectedFundName = ref('华安策略优选混合')

const reconLayout = computed(() =>
  computeReconLayout(PERIODIC_NODES, RECON_RULES, LAYOUT_CONFIG, LEGAL_NODES),
)

const allNodes = computed<ReconNode[]>(() => [
  ...reconLayout.value.legalNodes,
  ...reconLayout.value.currentNodes,
  ...reconLayout.value.prevNodes,
])

interface RenderedEdge {
  key: string
  d: string
  labelX: number
  labelY: number
  label: string
  stroke: string
  dashed: boolean
  marker: string
}

const renderedEdges = computed<RenderedEdge[]>(() => {
  const { positions, nodeW, nodeH } = reconLayout.value
  const edges: RenderedEdge[] = []

  // 法律文件泛化连线（灰色虚线）
  for (const link of LEGAL_LINKS) {
    const f = positions[link.from]
    const t = positions[link.to]
    if (!f || !t) continue
    const sameRow = Math.abs(f.y - t.y) < 1
    const d = sameRow
      ? `M ${f.x + nodeW} ${f.y + nodeH / 2} L ${t.x} ${t.y + nodeH / 2}`
      : `M ${f.x + nodeW / 2} ${f.y + nodeH} L ${t.x + nodeW / 2} ${t.y}`
    edges.push({
      key: `legal-${link.from}-${link.to}`,
      d,
      labelX: sameRow ? (f.x + nodeW + t.x) / 2 : f.x + nodeW / 2 + 10,
      labelY: sameRow ? f.y + nodeH / 2 - 6 : (f.y + nodeH + t.y) / 2,
      label: link.label,
      stroke: '#94A3B8',
      dashed: true,
      marker: 'arrowhead-gray',
    })
  }

  // 8 条钩稽规则
  for (const rule of RECON_RULES) {
    const f = positions[rule.from]
    const t = positions[rule.to]
    if (!f || !t) continue
    if (rule.type === 'same-year') {
      // 同年：本年行上方弧线，from 左边缘 → to 右边缘
      const sx = f.x
      const sy = f.y + nodeH / 2
      const ex = t.x + nodeW
      const ey = t.y + nodeH / 2
      const midX = (sx + ex) / 2
      const span = Math.abs(sx - ex)
      const arcH = 24 + span * 0.28
      const ctrlY = Math.min(sy, ey) - arcH
      edges.push({
        key: `rule-${rule.id}`,
        d: `M ${sx} ${sy} Q ${midX} ${ctrlY} ${ex} ${ey}`,
        labelX: midX,
        labelY: ctrlY + 4,
        label: RULE_NUMERALS[rule.id] ?? String(rule.id),
        stroke: '#16A34A',
        dashed: false,
        marker: 'arrowhead-green',
      })
    } else {
      // 跨年：from 底边 → to 顶边
      const sx = f.x + nodeW / 2
      const sy = f.y + nodeH
      const ex = t.x + nodeW / 2
      const ey = t.y
      edges.push({
        key: `rule-${rule.id}`,
        d: `M ${sx} ${sy} L ${ex} ${ey}`,
        labelX: (sx + ex) / 2 + 8,
        labelY: (sy + ey) / 2,
        label: RULE_NUMERALS[rule.id] ?? String(rule.id),
        stroke: '#EA580C',
        dashed: true,
        marker: 'arrowhead-orange',
      })
    }
  }

  return edges
})

function nodeFill(node: ReconNode): string {
  if (node.yearBand === 'legal') return '#EEF2FF'
  if (node.yearBand === 'previous') return '#FEF3C7'
  return '#F0FDF4'
}

function nodeStroke(node: ReconNode): string {
  if (node.yearBand === 'legal') return '#C7D2FE'
  if (node.yearBand === 'previous') return '#FCD34D'
  return '#BBF7D0'
}

function nodeTextColor(node: ReconNode): string {
  if (node.yearBand === 'legal') return '#4338CA'
  if (node.yearBand === 'previous') return '#92400E'
  return '#166534'
}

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
          <select v-model="selectedFundName" style="padding: 4px 8px; border: 1px solid var(--border); border-radius: 4px; font-size: 12px;">
            <option v-for="f in fundOptions" :key="f">{{ f }}</option>
          </select>
          <span style="font-size: 11px; color: var(--text-sub);">示意图，非实时数据</span>
        </div>
      </div>
      <div class="relation-graph">
        <!-- 行标签 -->
        <div class="relation-row-labels">
          <div class="row-label legal-label">法律文件</div>
          <div class="row-label report-label">本年</div>
          <div class="row-label prev-label">上一年</div>
        </div>
        <!-- SVG 图 -->
        <div class="relation-svg-wrap">
          <svg :viewBox="`0 0 ${reconLayout.svgW} ${reconLayout.svgH}`">
            <defs>
              <marker id="arrowhead-gray" markerWidth="8" markerHeight="6" refX="8" refY="3" orient="auto">
                <polygon points="0 0, 8 3, 0 6" fill="#94A3B8" />
              </marker>
              <marker id="arrowhead-green" markerWidth="8" markerHeight="6" refX="8" refY="3" orient="auto">
                <polygon points="0 0, 8 3, 0 6" fill="#16A34A" />
              </marker>
              <marker id="arrowhead-orange" markerWidth="8" markerHeight="6" refX="8" refY="3" orient="auto">
                <polygon points="0 0, 8 3, 0 6" fill="#EA580C" />
              </marker>
            </defs>
            <!-- 连线（法律灰色虚线 / 同年绿色实线弧 / 跨年橙色虚线） -->
            <g v-for="edge in renderedEdges" :key="edge.key">
              <path
                :d="edge.d"
                :stroke="edge.stroke"
                stroke-width="1.8"
                :stroke-dasharray="edge.dashed ? '5 3' : 'none'"
                fill="none"
                :marker-end="`url(#${edge.marker})`"
              />
              <text
                :x="edge.labelX"
                :y="edge.labelY"
                text-anchor="middle"
                font-size="10"
                :fill="edge.stroke"
              >{{ edge.label }}</text>
            </g>
            <!-- 节点 -->
            <g v-for="node in allNodes" :key="node.id" class="graph-node">
              <rect
                :x="reconLayout.positions[node.id].x"
                :y="reconLayout.positions[node.id].y"
                :width="reconLayout.nodeW"
                :height="reconLayout.nodeH"
                rx="8"
                :fill="nodeFill(node)"
                :stroke="nodeStroke(node)"
                stroke-width="1.5"
              />
              <text
                :x="reconLayout.positions[node.id].x + reconLayout.nodeW / 2"
                :y="reconLayout.positions[node.id].y + 22"
                text-anchor="middle" font-size="12" font-weight="600"
                :fill="nodeTextColor(node)"
              >{{ node.subLabel || node.label }}</text>
              <text
                v-if="node.subLabel"
                :x="reconLayout.positions[node.id].x + reconLayout.nodeW / 2"
                :y="reconLayout.positions[node.id].y + 38"
                text-anchor="middle" font-size="11"
                :fill="nodeTextColor(node)"
              >{{ node.label }}</text>
            </g>
          </svg>
        </div>
        <!-- 图例 -->
        <div class="relation-legend">
          <span class="rl-item"><span class="rl-dot" style="background: #16A34A;"></span>同年核对（②③⑤⑥⑦）</span>
          <span class="rl-item"><span class="rl-dot" style="background: #EA580C;"></span>跨年核对（①④⑧）</span>
          <span class="rl-item"><span class="rl-dot" style="background: #C7D2FE;"></span>法律文件</span>
          <span class="rl-item" style="margin-left: auto; font-size: 11px; color: var(--text-sub);">①~⑧ 为钩稽规则编号</span>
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
              <option>定期报告</option><option>法律文件</option><option>临时公告</option>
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
  grid-template-columns: repeat(3, 1fr);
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
.prev-label { color: #92400E; }

.relation-svg-wrap {
  flex: 1;
  overflow-x: auto;
  padding: 0 12px;
  min-width: 0;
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
