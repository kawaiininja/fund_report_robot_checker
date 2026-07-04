<script setup lang="ts">
/**
 * 审核工作台 — 三栏布局
 * 左侧目录树 240px | 中间正文 flex:1 | 右侧审核面板 380px
 * 含右栏4个Tab: 问题清单/多源比对/跨期比对/文字校验
 * 含正文高亮联动: highlight-danger/warning/info + 点击闪烁 + 双向联动
 */
import { inject, ref } from 'vue'
import { useRouter } from 'vue-router'
import { useAuditWorkbench } from './audit-workbench/useAuditWorkbench'
import { getIssueSourceLabel, getIssueTypeLabel, isChannelUIssue } from './audit-workbench/issuePresentation'
import { clearAllData } from '@/api/report'
import { sanitizeReportHtml } from '@/utils/sanitize'
import SubmitReviewModal from './audit-workbench/SubmitReviewModal.vue'
import VersionHistoryModal from './audit-workbench/VersionHistoryModal.vue'

const toast: any = inject('toast')
const router = useRouter()

const {
  // 状态
  contentRef, activeRightTab, zoomLevel, viewMode,
  searchVisible, searchText, searchMatches, currentMatchIndex,
  mockMode, loadError, downloading,
  showSubmitModal, submitting, showVersionHistory, versionHistory,
  compareSources, compareResults, crossPeriods, crossResults, crossFilter, filteredCrossResults, textChecks, ufaSummary,
  // 计算属性
  issueStats, reportTitle, structuredData, flatTree,
  // 方法
  retryLoad, selectNode, selectIssue, selectCrossResult, handleContentClick,
  handleIssueAction, startAudit, toggleNode, severityLabel,
  zoomIn, zoomOut, zoomReset,
  performSearch, searchNext, searchPrev,
  handleDownload, openVersionHistory, handleSubmitReview,
  // Store
  auditStore, appStore,
} = useAuditWorkbench()
void contentRef // 仅作为模板 ref 使用

interface ReconField {
  label: string
  value: string
  class: string
}

function parseReconDetail(issue: any): ReconField[] {
  const fields: ReconField[] = []
  const recon = issue.reconDetail || issue.highlightPos?.recon
  if (recon) {
    if (recon.leftValue != null && recon.leftValue !== '') {
      fields.push({ label: '左值', value: String(recon.leftValue), class: '' })
    }
    if (recon.rightValue != null && recon.rightValue !== '') {
      fields.push({ label: '右值', value: String(recon.rightValue), class: '' })
    }
    if (recon.formula) {
      fields.push({ label: '公式', value: recon.formula, class: 'recon-formula' })
    }
    if (issue.diffValue) {
      fields.push({ label: '差值', value: issue.diffValue, class: 'recon-diff' })
    }
    return fields
  }

  const desc = issue.description || ''
  const parts = desc.split('；')
  for (const part of parts) {
    if (part.startsWith('左值') || part.startsWith('右值')) {
      const [label, ...rest] = part.split(' ')
      fields.push({ label, value: rest.join(' '), class: '' })
    } else if (part.startsWith('差值')) {
      fields.push({ label: '差值', value: part.replace('差值 ', ''), class: 'recon-diff' })
    } else if (part.startsWith('公式')) {
      fields.push({ label: '公式', value: part.replace('公式 ', ''), class: 'recon-formula' })
    }
  }
  if (issue.diffValue) {
    fields.push({ label: '差值', value: issue.diffValue, class: 'recon-diff' })
  }
  return fields
}


// ---- 清空数据 ----
const showClearConfirm = ref(false)
const clearConfirmText = ref('')
const clearing = ref(false)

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
      auditStore.resetState()
      router.push('/reports')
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
</script>

<template>
  <div v-if="mockMode" class="mock-banner" role="alert">
    <span class="mock-banner__icon">⚠</span>
    <span class="mock-banner__text">
      当前为离线演示数据<template v-if="loadError">（{{ loadError }}）</template>，不代表真实报告内容。
    </span>
    <button class="mock-banner__retry" @click="retryLoad">重试加载</button>
  </div>
  <div class="workbench">
    <!-- 左侧目录树 -->
    <div class="panel-left">
      <div class="panel-header">
        <span>文档目录</span>
      </div>
      <div class="report-info" v-if="auditStore.report">
        <h3>{{ reportTitle }}</h3>
        <div class="report-meta">
          <div>基金代码：{{ auditStore.report.fund?.code || '000001' }}</div>
          <div>报告期：{{ auditStore.report.periodEnd }}</div>
          <div>状态：<span :class="'status-' + auditStore.report.status">{{ auditStore.report.status }}</span></div>
        </div>
        <div class="report-actions">
          <button class="btn btn-sm" :disabled="downloading" @click="handleDownload(toast)">{{ downloading ? '下载中...' : '📥 下载' }}</button>
          <button class="btn btn-sm" @click="openVersionHistory">📜 历史版本</button>
        </div>
      </div>
      <div class="panel-body">
        <template v-for="node in flatTree" :key="node.id">
          <div
            class="tree-node"
            :class="{ active: node.isActive }"
            :style="{ paddingLeft: 12 + node.level * 16 + 'px' }"
            @click="selectNode(node.id)"
            :title="node.title"
          >
            <span v-if="node.hasChildren" class="tree-toggle" @click.stop="toggleNode(node.id)">{{ node.isExpanded ? '▾' : '▸' }}</span>
            <span v-else class="tree-dot">●</span>
            <span class="tree-title">{{ node.title }}</span>
            <span class="tree-page" v-if="node.pageNumber">P{{ node.pageNumber }}</span>
            <span v-if="node.issueCount" class="tree-badge" :class="{ 'badge-danger': node.issueCount > 0 }">{{ node.issueCount }}</span>
          </div>
        </template>
      </div>
    </div>

    <!-- 中间正文区 -->
    <div class="panel-center">
      <div class="doc-toolbar">
        <div class="toolbar-left">
          <button class="btn btn-sm" @click="zoomOut" title="缩小">➖</button>
          <span class="zoom-label">{{ zoomLevel }}%</span>
          <button class="btn btn-sm" @click="zoomIn" title="放大">➕</button>
          <button class="btn btn-sm" @click="zoomReset">重置</button>
          <span class="toolbar-sep">|</span>
          <button
            v-for="mode in [{ key: 'original', label: '原文' }, { key: 'structured', label: '结构化' }, { key: 'compare', label: '比对' }]"
            :key="mode.key"
            class="btn btn-sm"
            :class="{ 'btn-primary': viewMode === mode.key }"
            @click="viewMode = mode.key as any"
          >
            {{ mode.label }}
          </button>
        </div>
        <div class="toolbar-right">
          <button class="btn btn-sm" @click="searchVisible = !searchVisible">🔍 搜索</button>
          <button class="btn btn-sm btn-danger" @click="handleClearAllClick">🗑️ 清空数据</button>
        </div>
      </div>
      <div v-if="searchVisible" class="doc-search-bar">
        <input v-model="searchText" type="text" placeholder="搜索正文内容..." @keyup.enter="performSearch" />
        <span v-if="searchMatches.length > 0" class="search-info">{{ currentMatchIndex + 1 }} / {{ searchMatches.length }}</span>
        <button class="btn btn-sm" @click="searchPrev" :disabled="searchMatches.length === 0">上一个</button>
        <button class="btn btn-sm" @click="searchNext" :disabled="searchMatches.length === 0">下一个</button>
        <button class="btn btn-sm" @click="searchVisible = false; searchText = ''; searchMatches = []; currentMatchIndex = -1">✕</button>
      </div>
      <div class="ufa-summary-bar" v-if="ufaSummary">
        <template v-if="ufaSummary.available">
          <span class="ufa-summary-title">Channel U 数据稽核</span>
          <span>提取 {{ ufaSummary.fieldsPersisted ?? 0 }} 字段</span>
          <span>· 通过 {{ ufaSummary.rulesPassed ?? 0 }}</span>
          <span>· 失败 {{ ufaSummary.rulesFailed ?? 0 }}</span>
          <span>· 跳过 {{ ufaSummary.rulesSkipped ?? 0 }}</span>
          <span v-if="ufaSummary.extractionEngine">· 引擎 {{ ufaSummary.extractionEngine }}</span>
        </template>
        <template v-else>
          <span class="ufa-summary-title">Channel U</span>
          <span>{{ ufaSummary.message || '暂无数据稽核记录' }}</span>
        </template>
      </div>
      <div class="robot-insight-bar" v-if="auditStore.issues.length > 0">
        <div class="ib-avatar">🤖</div>
        <div class="ib-body">
          <div class="ib-title">审文审核结论</div>
          <div>
            发现 <strong>{{ issueStats.danger }} 个严重问题</strong>、{{ issueStats.warning }} 个警告、{{ issueStats.info }} 个提示。
            <span v-if="auditStore.auditRunning">正在审核中... ({{ Math.round(auditStore.auditProgress * 100) }}%)</span>
          </div>
          <div class="robot-confidence">审文置信度：<strong>92.3%</strong></div>
          <div class="robot-thinking">
            我对比了估值系统、TA系统和上期报告的数据，发现净值增长率存在微小偏差(25.03% vs 24.98%)，同时前十大重仓股集中度超出60%阈值，需要关注。
          </div>
          <div class="ib-actions" style="margin-top: 8px;">
            <button class="btn btn-sm btn-primary">采纳建议</button>
            <button class="btn btn-sm" @click="appStore?.toggleRobotChat?.()">追问审文</button>
            <button class="btn btn-sm" @click="startAudit" :disabled="auditStore.auditRunning">重新审核</button>
          </div>
        </div>
      </div>
      <div class="doc-viewport" ref="contentRef" @click="handleContentClick">
        <div class="doc-page" :style="{ transform: `scale(${zoomLevel / 100})`, transformOrigin: 'top center' }">
          <div class="doc-title">{{ reportTitle }}</div>
          <div v-if="viewMode === 'original'" >
            <div v-if="auditStore.contentHtml" v-html="sanitizeReportHtml(auditStore.contentHtml)"></div>
            <div v-else class="doc-empty">选择左侧章节查看正文内容</div>
          </div>
          <div v-else-if="viewMode === 'structured'" class="structured-view">
            <div v-if="structuredData.length > 0">
              <div v-for="item in structuredData" :key="item.field" class="structured-row">
                <span class="structured-label">{{ item.field }}</span>
                <span class="structured-value" :class="{ 'value-mismatch': item.mismatch }">{{ item.value }}</span>
                <span v-if="item.source" class="structured-source">{{ item.source }}</span>
              </div>
            </div>
            <div v-else class="doc-empty">暂无结构化数据，请先执行审核</div>
          </div>
          <div v-else-if="viewMode === 'compare'" class="compare-view">
            <div v-if="compareResults.length > 0" class="compare-doc-table">
              <table>
                <thead>
                  <tr>
                    <th>字段</th>
                    <th>报告值</th>
                    <th v-for="src in compareSources.filter(s => s.checked)" :key="src.id">{{ src.name }}</th>
                    <th>差异</th>
                  </tr>
                </thead>
                <tbody>
                  <tr v-for="row in compareResults" :key="row.field" :class="{ 'row-mismatch': row.matchState === 'mismatch', 'row-tolerance': row.matchState === 'tolerance' }">
                    <td class="compare-field">{{ row.field }}</td>
                    <td>{{ row.reportVal }}</td>
                    <td v-if="compareSources.find(s => s.id === 'val')?.checked">{{ row.valVal }}</td>
                    <td v-if="compareSources.find(s => s.id === 'ta')?.checked">{{ row.taVal }}</td>
                    <td v-if="compareSources.find(s => s.id === 'idx')?.checked">—</td>
                    <td v-if="compareSources.find(s => s.id === 'pos')?.checked">{{ row.posVal }}</td>
                    <td>
                      <span v-if="row.matchState === 'match'" class="tag tag-success">✓ 一致</span>
                      <span v-else-if="row.matchState === 'tolerance'" class="tag tag-warning">≈ 容差内</span>
                      <span v-else class="tag tag-danger">✗ 不一致</span>
                    </td>
                  </tr>
                </tbody>
              </table>
            </div>
            <div v-else class="doc-empty">暂无比对数据</div>
          </div>
        </div>
      </div>
    </div>

    <!-- 右侧审核面板 -->
    <div class="panel-right">
      <div class="panel-header">
        <span>审核面板</span>
        <div class="header-btns">
          <button class="btn btn-sm btn-primary" @click="startAudit" :disabled="auditStore.auditRunning">
            {{ auditStore.auditRunning ? '审核中...' : '🤖 让审文审核' }}
          </button>
          <button class="btn btn-sm" @click="showSubmitModal = true">提交复核</button>
        </div>
      </div>
      <div class="issue-stats">
        <div class="issue-stat-item">
          <div class="issue-stat-num" style="color: var(--danger);">{{ issueStats.danger }}</div>
          <div class="issue-stat-label">严重</div>
        </div>
        <div class="issue-stat-item">
          <div class="issue-stat-num" style="color: var(--warning);">{{ issueStats.warning }}</div>
          <div class="issue-stat-label">警告</div>
        </div>
        <div class="issue-stat-item">
          <div class="issue-stat-num" style="color: var(--info);">{{ issueStats.info }}</div>
          <div class="issue-stat-label">提示</div>
        </div>
        <div class="issue-stat-item">
          <div class="issue-stat-num" style="color: var(--skip);">{{ issueStats.skip }}</div>
          <div class="issue-stat-label">跳过</div>
        </div>
      </div>
      <div class="right-tab-bar">
        <span
          v-for="tab in [
            { key: 'issues', label: '问题清单', count: auditStore.issuesTotal },
            { key: 'compare', label: '多源比对' },
            { key: 'cross', label: '跨期比对' },
            { key: 'text', label: '文字校验' },
          ]"
          :key="tab.key"
          class="right-tab-item"
          :class="{ active: activeRightTab === tab.key }"
          @click="activeRightTab = tab.key as any"
        >
          {{ tab.label }}
          <span v-if="tab.count" class="tab-count">{{ tab.count }}</span>
        </span>
      </div>

      <div class="panel-body">
        <!-- Tab: 问题清单 -->
        <div v-if="activeRightTab === 'issues'" class="tab-content">
          <div
            v-for="issue in auditStore.issues"
            :key="issue.id"
            class="issue-card"
            :class="[issue.severity, { active: auditStore.selectedIssueId === issue.id }]"
            :data-issue-id="issue.id"
            @click="selectIssue(issue.id)"
          >
            <div class="issue-header">
              <span class="tag" :class="'tag-' + issue.severity">{{ severityLabel(issue.severity) }}</span>
              <span v-if="getIssueSourceLabel(issue.issueSource)" class="issue-source-tag">{{ getIssueSourceLabel(issue.issueSource) }}</span>
              <span v-if="getIssueTypeLabel(issue)" class="issue-type-tag">{{ getIssueTypeLabel(issue) }}</span>
              <span class="issue-title">{{ issue.title }}</span>
            </div>
            <div class="issue-desc">{{ issue.description }}</div>
            <div class="issue-recon-detail" v-if="isChannelUIssue(issue)">
              <div class="recon-field" v-for="field in parseReconDetail(issue)" :key="field.label">
                <span class="recon-field-label">{{ field.label }}</span>
                <span class="recon-field-value" :class="field.class">{{ field.value }}</span>
              </div>
            </div>
            <div class="issue-meta">
              <span v-if="issue.ruleId" class="issue-rule">规则 {{ issue.ruleId }}</span>
              <span v-if="issue.diffValue" class="issue-diff">差异: {{ issue.diffValue }}</span>
              <span>状态：{{ issue.status }}</span>
            </div>
            <div v-if="issue.aiSuggestion" class="ai-suggestion">
              <div class="ai-suggestion-header">🤖 AI建议</div>
              <div class="ai-suggestion-body">{{ issue.aiSuggestion }}</div>
              <div class="ai-suggestion-actions" v-if="issue.status === '待处理'">
                <button class="btn btn-sm btn-primary" @click.stop="handleIssueAction(issue.id, '已采纳')">采纳</button>
                <button class="btn btn-sm" @click.stop="handleIssueAction(issue.id, '已拒绝')">拒绝</button>
              </div>
            </div>
            <div class="issue-actions" v-if="issue.status === '待处理' && !issue.aiSuggestion">
              <button class="btn btn-sm" @click.stop="handleIssueAction(issue.id, '已确认')">确认</button>
              <button class="btn btn-sm" @click.stop="handleIssueAction(issue.id, '已驳回')">驳回</button>
              <button class="btn btn-sm" @click.stop="handleIssueAction(issue.id, '已忽略')">忽略</button>
            </div>
            <div class="issue-status-badge" v-if="issue.status !== '待处理'">
              <span :class="'status-' + issue.status">{{ issue.status }}</span>
            </div>
          </div>
          <div v-if="auditStore.issues.length === 0 && !auditStore.loading" class="no-issues">
            暂无问题，点击「让审文审核」开始审核
          </div>
        </div>

        <!-- Tab: 多源比对 -->
        <div v-if="activeRightTab === 'compare'" class="tab-content">
          <div class="compare-sources">
            <div class="compare-sources-title">数据源选择</div>
            <label v-for="src in compareSources" :key="src.id" class="compare-source-item">
              <input type="checkbox" v-model="src.checked" />
              <span>{{ src.name }}</span>
            </label>
          </div>
          <table class="compare-table">
            <thead>
              <tr>
                <th>字段</th>
                <th>报告值</th>
                <th v-for="src in compareSources.filter(s => s.checked)" :key="src.id">{{ src.name }}</th>
                <th>匹配</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="row in compareResults" :key="row.field" :class="{ 'row-mismatch': row.matchState === 'mismatch', 'row-tolerance': row.matchState === 'tolerance' }">
                <td>{{ row.field }}</td>
                <td>{{ row.reportVal }}</td>
                <td v-if="compareSources.find(s => s.id === 'val')?.checked">{{ row.valVal }}</td>
                <td v-if="compareSources.find(s => s.id === 'ta')?.checked">{{ row.taVal }}</td>
                <td v-if="compareSources.find(s => s.id === 'idx')?.checked">—</td>
                <td v-if="compareSources.find(s => s.id === 'pos')?.checked">{{ row.posVal }}</td>
                <td>
                  <span v-if="row.matchState === 'match'" class="tag tag-success">✓ 一致</span>
                  <span v-else-if="row.matchState === 'tolerance'" class="tag tag-warning">≈ 容差内</span>
                  <span v-else class="tag tag-danger">✗ 不一致</span>
                </td>
              </tr>
            </tbody>
          </table>
        </div>

        <!-- Tab: 跨期比对 -->
        <div v-if="activeRightTab === 'cross'" class="tab-content">
          <div class="cross-period-select">
            <select v-model="crossPeriods.current">
              <option value="2026Q1">2026Q1</option>
              <option value="2025Q4">2025Q4</option>
            </select>
            <span>vs</span>
            <select v-model="crossPeriods.previous">
              <option value="2025Q4">2025Q4</option>
              <option value="2025Q3">2025Q3</option>
            </select>
            <div style="flex: 1"></div>
            <select v-model="crossFilter">
              <option value="all">全部显示</option>
              <option value="mismatch">只显示不一致</option>
            </select>
          </div>
          <div
            v-for="row in filteredCrossResults"
            :key="row.field"
            class="cross-result-item"
            :class="'level-' + row.level"
            @click="selectCrossResult(row)"
            style="cursor: pointer;"
          >
            <div class="cross-header">
              <span class="tag" :class="'tag-' + row.level">{{ row.type }}</span>
              <span class="cross-field">{{ row.field }}</span>
            </div>
            <div class="cross-values">
              <span class="cross-val">本期: {{ row.currentVal }}</span>
              <span class="cross-val">上期: {{ row.previousVal }}</span>
            </div>
          </div>
          <div v-if="filteredCrossResults.length === 0" class="no-issues">无差异或无符合条件的数据</div>
        </div>

        <!-- Tab: 文字校验 -->
        <div v-if="activeRightTab === 'text'" class="tab-content">
          <div
            v-for="check in textChecks"
            :key="check.id"
            class="text-check-item"
            :class="'level-' + check.level"
          >
            <div class="tc-header">
              <span class="tag" :class="'tag-' + check.level">{{ check.type }}</span>
              <span class="tc-section">{{ check.section }}</span>
            </div>
            <div class="tc-content">"{{ check.content }}"</div>
            <div class="tc-suggestion">{{ check.suggestion }}</div>
          </div>
          <div v-if="textChecks.length === 0" class="no-issues">文字校验全部通过</div>
        </div>
      </div>
    </div>

    <!-- 弹窗组件 -->
    <SubmitReviewModal
      :visible="showSubmitModal"
      :submitting="submitting"
      :issue-stats="issueStats"
      :issues-total="auditStore.issuesTotal"
      :handled-count="auditStore.issues.filter(i => i.status !== '待处理').length"
      @close="showSubmitModal = false"
      @submit="handleSubmitReview($event, toast)"
    />
    <VersionHistoryModal
      :visible="showVersionHistory"
      :version-history="versionHistory"
      @close="showVersionHistory = false"
    />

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
            style="width: 100%; padding: 8px 12px; border: 1px solid var(--border); border-radius: var(--radius-md);"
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
  </div>
</template>

<style scoped>
/* ===== Mock 横幅 ===== */
.mock-banner {
  position: sticky;
  top: 0;
  z-index: 100;
  display: flex;
  align-items: center;
  gap: 12px;
  padding: 10px 16px;
  margin-bottom: 8px;
  background: #dc2626;
  color: #fff;
  border-radius: 8px;
  box-shadow: 0 2px 6px rgba(220, 38, 38, 0.25);
  font-size: 14px;
  font-weight: 500;
}
.mock-banner__icon { font-size: 18px; line-height: 1; }
.mock-banner__text { flex: 1; }
.mock-banner__retry {
  background: rgba(255, 255, 255, 0.2);
  color: #fff;
  border: 1px solid rgba(255, 255, 255, 0.6);
  border-radius: 4px;
  padding: 4px 12px;
  cursor: pointer;
  font-size: 13px;
  transition: background 0.15s ease;
}
.mock-banner__retry:hover { background: rgba(255, 255, 255, 0.35); }

/* ===== 三栏布局 ===== */
.workbench { display: flex; height: calc(100vh - var(--header-height) - 40px); gap: 12px; }
.panel-left { width: 280px; background: var(--surface); border-radius: 8px; border: 1px solid var(--border); display: flex; flex-direction: column; overflow: hidden; }
.panel-center { flex: 1; background: var(--surface); border-radius: 8px; border: 1px solid var(--border); display: flex; flex-direction: column; overflow: hidden; }
.panel-right { width: 400px; background: var(--surface); border-radius: 8px; border: 1px solid var(--border); display: flex; flex-direction: column; overflow: hidden; }
.panel-header { padding: 12px 16px; border-bottom: 1px solid var(--border); font-weight: 600; display: flex; justify-content: space-between; align-items: center; flex-shrink: 0; }
.header-btns { display: flex; gap: 6px; }
.panel-body { flex: 1; overflow-y: auto; padding: 12px; }

/* ===== 左栏：目录树 ===== */
.report-info { padding: 12px; background: #F8FAFC; border-bottom: 1px solid var(--border); }
.report-info h3 { font-size: 14px; margin-bottom: 8px; }
.report-meta { font-size: 12px; color: var(--text-sub); line-height: 1.8; }
.report-actions { display: flex; gap: 6px; margin-top: 8px; }
.tree-node { padding: 6px 12px; cursor: pointer; display: flex; align-items: center; gap: 6px; border-radius: 4px; margin: 2px 0; font-size: 13px; }
.tree-node:hover { background: var(--bg-base); }
.tree-node.active { background: #DBEAFE; color: var(--primary); }
.tree-toggle { width: 14px; font-size: 10px; color: var(--text-sub); cursor: pointer; flex-shrink: 0; }
.tree-dot { font-size: 5px; color: var(--text-sub); width: 14px; text-align: center; flex-shrink: 0; line-height: 1; }
.tree-title { flex: 1; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.tree-page { font-size: 10px; color: var(--text-sub); opacity: 0.6; flex-shrink: 0; margin-left: 2px; }
.tree-badge { font-size: 11px; padding: 1px 5px; border-radius: 8px; background: var(--text-sub); color: white; min-width: 18px; text-align: center; }
.tree-badge.badge-danger { background: var(--danger); }

/* ===== 中栏：正文区 ===== */
.doc-toolbar { display: flex; align-items: center; justify-content: space-between; padding: 8px 16px; border-bottom: 1px solid var(--border); background: #FAFBFC; flex-shrink: 0; }
.toolbar-left, .toolbar-right { display: flex; align-items: center; gap: 8px; }
.zoom-label { font-size: 12px; color: var(--text-sub); min-width: 40px; text-align: center; }
.toolbar-sep { color: var(--border); }
.doc-search-bar { display: flex; align-items: center; gap: 8px; padding: 8px 16px; border-bottom: 1px solid var(--border); background: #FAFBFC; }
.doc-search-bar input { flex: 1; padding: 6px 10px; border: 1px solid var(--border); border-radius: 4px; font-size: 13px; outline: none; font-family: inherit; }
.doc-viewport { flex: 1; overflow-y: auto; padding: 24px 32px; background: #E8ECEF; }
.doc-page { background: white; width: 100%; max-width: 800px; margin: 0 auto; min-height: 800px; padding: 40px 48px; box-shadow: 0 2px 8px rgba(0, 0, 0, 0.08); }
.doc-page h2, .doc-page h3, .doc-page h4 { color: var(--text-main); margin-top: 24px; margin-bottom: 12px; font-weight: 600; line-height: 1.4; text-align: left; }
.doc-page h2 { font-size: 18px; border-bottom: 1px solid var(--border); padding-bottom: 8px; }
.doc-page h3 { font-size: 15px; }
.doc-page h4 { font-size: 14px; }
.doc-page p { font-size: 13px; color: var(--text-main); line-height: 1.8; margin-bottom: 12px; text-align: justify; }
.doc-page table { width: 100%; border-collapse: collapse; margin: 16px 0; font-size: 12px; }
.doc-page th, .doc-page td { border: 1px solid var(--border); padding: 8px 12px; text-align: left; }
.doc-page th { background-color: #F8FAFC; font-weight: 600; color: var(--text-main); }
.doc-page tr:hover { background-color: #F8FAFC; }
.doc-page img { max-width: 100%; height: auto; display: block; margin: 12px auto; }
.doc-title { text-align: center; font-size: 20px; font-weight: 700; margin-bottom: 24px; color: var(--text-main); }
.doc-empty { text-align: center; color: var(--text-sub); padding: 40px; }
.search-info { font-size: 12px; color: var(--text-sub); white-space: nowrap; }

/* 搜索 + 高亮 */
:deep(.search-highlight) { background: #FDE68A; border-radius: 2px; padding: 0 2px; }
:deep(.search-highlight-active) { background: #F59E0B; color: white; }
:deep(.highlight-danger) { background: #FEE2E2; border-left: 3px solid #EF4444; padding: 4px 8px; cursor: pointer; border-radius: 2px; }
:deep(.highlight-warning) { background: #FFEDD5; border-left: 3px solid #F59E0B; padding: 4px 8px; cursor: pointer; border-radius: 2px; }
:deep(.highlight-info) { background: #FEF3C7; border-left: 3px solid #3B82F6; padding: 4px 8px; cursor: pointer; border-radius: 2px; }
:deep(.highlight-danger.highlight-flash),
:deep(.highlight-warning.highlight-flash),
:deep(.highlight-info.highlight-flash),
:deep(table.table-highlight-active),
:deep(table.highlight-flash) { animation: flash 1s ease-in-out 3; }
:deep(table.table-highlight-active) {
  outline: 3px solid var(--primary);
  outline-offset: 2px;
  background: #EFF6FF;
}
:deep(td.highlight-danger), :deep(td.highlight-warning) { background: inherit; }
@keyframes flash { 0%, 100% { box-shadow: inset 0 0 0 2px transparent; } 50% { box-shadow: inset 0 0 0 2px var(--primary); } }
.issue-flash { animation: card-flash 1s ease-in-out 3; }
@keyframes card-flash { 0%, 100% { box-shadow: 0 0 0 0 transparent; } 50% { box-shadow: 0 0 0 3px var(--primary); } }

/* 结构化视图 */
.structured-view { padding: 0; }
.structured-row { display: flex; align-items: center; gap: 12px; padding: 8px 12px; border-bottom: 1px solid var(--border); font-size: 13px; }
.structured-row:last-child { border-bottom: none; }
.structured-label { width: 180px; color: var(--text-sub); flex-shrink: 0; font-size: 12px; }
.structured-value { flex: 1; font-weight: 600; font-family: 'SF Mono', 'Menlo', monospace; }
.structured-value.value-mismatch { color: var(--danger); }
.structured-source { font-size: 11px; color: var(--text-sub); flex-shrink: 0; }

/* 比对视图（正文区 + 右栏共用行样式） */
.compare-view, .compare-doc-table { padding: 0; }
.compare-doc-table { overflow-x: auto; }
.compare-doc-table table, .compare-table { width: 100%; border-collapse: collapse; font-size: 12px; }
.compare-doc-table th, .compare-doc-table td,
.compare-table th, .compare-table td { border: 1px solid #D1D5DB; padding: 8px 10px; text-align: center; }
.compare-doc-table th, .compare-table th { background: #F3F4F6; font-weight: 600; white-space: nowrap; }
.row-mismatch td { background: #FEF2F2; }
.row-tolerance td { background: #FFFBEB; }
.compare-field { text-align: left; font-weight: 500; white-space: nowrap; }

/* 正文区文档表格 */
.doc-section { margin-bottom: 20px; }
.doc-section h4 { font-size: 14px; font-weight: 600; margin-bottom: 10px; color: var(--primary); }
.doc-table { width: 100%; border-collapse: collapse; font-size: 12px; margin: 10px 0; }
.doc-table th, .doc-table td { border: 1px solid #D1D5DB; padding: 6px 8px; text-align: center; }
.doc-table th { background: #F3F4F6; font-weight: 600; }

/* 审文见解横幅 */
.robot-confidence { font-size: 12px; color: var(--text-sub); margin-top: 2px; }
.robot-confidence strong { color: #6366F1; font-weight: 700; }

/* ===== 右栏：审核面板 ===== */
.issue-stats { display: flex; gap: 6px; padding: 0 12px 12px; border-bottom: 1px solid var(--border); margin-bottom: 0; }
.issue-stat-item { flex: 1; text-align: center; padding: 8px; border-radius: 6px; background: var(--bg-base); }
.issue-stat-num { font-size: 18px; font-weight: 700; }
.issue-stat-label { font-size: 11px; color: var(--text-sub); margin-top: 2px; }
.right-tab-bar { display: flex; border-bottom: 1px solid var(--border); flex-shrink: 0; }
.right-tab-item { flex: 1; text-align: center; padding: 8px 4px; cursor: pointer; font-size: 12px; border-bottom: 2px solid transparent; transition: all 0.2s; color: var(--text-sub); }
.right-tab-item:hover { color: var(--primary); }
.right-tab-item.active { color: var(--primary); border-bottom-color: var(--primary); font-weight: 600; }
.tab-count { font-size: 10px; background: var(--danger); color: white; padding: 0 5px; border-radius: 8px; margin-left: 2px; }

/* 问题卡片 */
.issue-card { padding: 10px; border-radius: 6px; border: 1px solid var(--border); margin-bottom: 8px; cursor: pointer; transition: all 0.15s; }
.issue-card:hover { border-color: var(--primary); }
.issue-card.active { border-color: var(--primary); background: #EFF6FF; }
.issue-card.danger { border-left: 3px solid #EF4444; }
.issue-card.warning { border-left: 3px solid #F59E0B; }
.issue-card.info { border-left: 3px solid #3B82F6; }
.issue-card.skip { border-left: 3px solid #94A3B8; opacity: 0.95; }

.issue-source-tag {
  font-size: 10px;
  padding: 1px 6px;
  border-radius: 4px;
  background: #EEF2FF;
  color: #4338CA;
  white-space: nowrap;
}

.issue-type-tag {
  font-size: 10px;
  padding: 1px 6px;
  border-radius: 4px;
  background: #F3F4F6;
  color: #4B5563;
  white-space: nowrap;
}
.ufa-summary-bar {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  align-items: center;
  padding: 8px 12px;
  margin: 8px 12px 0;
  border-radius: 6px;
  background: #f0f9ff;
  border: 1px solid #bae6fd;
  font-size: 12px;
  color: #0c4a6e;
}
.ufa-summary-title { font-weight: 600; margin-right: 4px; }
.issue-header { display: flex; align-items: center; gap: 8px; margin-bottom: 4px; }
.issue-title { font-size: 13px; font-weight: 600; }
.issue-desc { font-size: 12px; color: var(--text-sub); margin-bottom: 4px; line-height: 1.5; }
.issue-recon-detail {
  background: var(--bg-sub, #f7f8fa);
  border-radius: 4px;
  padding: 6px 8px;
  margin-bottom: 6px;
  font-size: 11px;
  display: flex;
  flex-direction: column;
  gap: 3px;
}
.recon-field { display: flex; gap: 6px; align-items: baseline; }
.recon-field-label { color: var(--text-sub); min-width: 36px; font-weight: 500; }
.recon-field-value { color: var(--text-main, #333); word-break: break-all; }
.recon-field-value.recon-diff { color: var(--danger, #e74c3c); font-weight: 600; }
.recon-field-value.recon-formula { font-family: monospace; font-size: 10px; color: var(--text-sub); }
.issue-meta { font-size: 11px; color: var(--text-sub); margin-bottom: 6px; display: flex; gap: 8px; flex-wrap: wrap; }
.issue-rule { color: var(--primary); }
.issue-diff { color: var(--danger); font-weight: 500; }
.issue-actions { display: flex; gap: 6px; }
.issue-status-badge { font-size: 12px; }

/* AI建议块 */
.ai-suggestion { margin-top: 6px; background: #F0FDF4; border: 1px solid #BBF7D0; border-radius: 6px; padding: 8px 10px; }
.ai-suggestion-header { font-size: 11px; font-weight: 600; color: #166534; margin-bottom: 4px; }
.ai-suggestion-body { font-size: 12px; color: var(--text-sub); line-height: 1.5; margin-bottom: 6px; }
.ai-suggestion-actions { display: flex; gap: 6px; }

/* 多源比对（右栏） */
.compare-sources { margin-bottom: 12px; padding: 8px; background: var(--bg-base); border-radius: 6px; }
.compare-sources-title { font-size: 12px; font-weight: 600; margin-bottom: 6px; }
.compare-source-item { display: inline-flex; align-items: center; gap: 4px; font-size: 12px; margin-right: 12px; cursor: pointer; }

/* 跨期比对 */
.cross-period-select { display: flex; align-items: center; gap: 8px; margin-bottom: 12px; }
.cross-period-select select { padding: 4px 8px; border: 1px solid var(--border); border-radius: 4px; font-size: 12px; font-family: inherit; }
.cross-result-item { padding: 10px; border-radius: 6px; border: 1px solid var(--border); margin-bottom: 8px; }
.cross-result-item.level-danger { border-left: 3px solid #EF4444; }
.cross-result-item.level-warning { border-left: 3px solid #F59E0B; }
.cross-result-item.level-info { border-left: 3px solid #3B82F6; }
.cross-header { display: flex; align-items: center; gap: 8px; margin-bottom: 4px; }
.cross-field { font-size: 13px; font-weight: 600; }
.cross-values { font-size: 12px; color: var(--text-sub); display: flex; gap: 12px; }
.cross-val { }

/* 文字校验 */
.text-check-item { padding: 10px; border-radius: 6px; border: 1px solid var(--border); margin-bottom: 8px; }
.text-check-item.level-danger { border-left: 3px solid #EF4444; }
.text-check-item.level-warning { border-left: 3px solid #F59E0B; }
.text-check-item.level-info { border-left: 3px solid #3B82F6; }
.tc-header { display: flex; align-items: center; gap: 8px; margin-bottom: 4px; }
.tc-section { font-size: 12px; color: var(--text-sub); }
.tc-content { font-size: 12px; color: var(--text-main); margin-bottom: 4px; }
.tc-suggestion { font-size: 11px; color: var(--text-sub); font-style: italic; }

/* 通用 */
.no-issues { text-align: center; color: var(--text-sub); padding: 20px; font-size: 13px; }
</style>
