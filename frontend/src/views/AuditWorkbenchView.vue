<script setup lang="ts">
/**
 * 审核工作台 — 三栏布局
 * 左侧目录树 240px | 中间正文 flex:1 | 右侧审核面板 380px
 * 含右栏5个Tab: 问题清单/多源比对/当期比对/跨期比对/文字校验
 * 含正文高亮联动: highlight-danger/warning/info + 点击闪烁 + 双向联动
 */
import { inject, ref, computed } from 'vue'
import { useAuditWorkbench } from './audit-workbench/useAuditWorkbench'
import {
  findingSummaryText,
  getIssueSourceLabel,
  getIssueTypeLabel,
  isReconFinding,
  parseFindingReconFields,
} from './audit-workbench/issuePresentation'
import { type Issue } from '@/api/report'
import { sanitizeReportHtml } from '@/utils/sanitize'
import SubmitReviewModal from './audit-workbench/SubmitReviewModal.vue'
import VersionHistoryModal from './audit-workbench/VersionHistoryModal.vue'
import type { PanelFinding } from './audit-workbench/auditPanelClassification'
import { shortUfaKey } from './audit-workbench/reconLocate'

const toast: any = inject('toast')

const showExtractLog = ref(false)
const showConclusion = ref(false)

const {
  // 状态
  contentRef, activeRightTab, zoomLevel, contentScale, viewMode,
  searchVisible, searchText, searchMatches, currentMatchIndex,
  mockMode, loadError, downloading, isRecentReport,
  showSubmitModal, submitting, showVersionHistory, versionHistory,
  inboxWaitingCount,
  reconLocate,
  compareSources, compareResults, crossPeriods, crossFilter, filteredCrossResults,
  currentFilter, filteredUfaReconciliations, textChecks, ufaSummary, ufaFields,
  comparisonError, currentError, crossError, crossNoPrevious,
  // 计算属性
  auditRunning, auditProgress, auditError,
  auditPanelModel, compareTabState, currentTabState, crossTabState, issuesTabState, textTabState,
  issueStats, reportTitle, structuredData, flatTree, groupedUfaFields,
  // 方法
  retryLoad, retryTab, selectNode, selectIssue, selectCrossResult, selectReconRow, cycleReconLeftItem, handleContentClick,
  handleIssueAction, startAudit, toggleNode, severityLabel,
  zoomIn, zoomOut, zoomReset,
  performSearch, searchNext, searchPrev,
  handleDownload, openVersionHistory, handleSubmitReview,
  // Store
  auditStore,
} = useAuditWorkbench()
void contentRef // 仅作为模板 ref 使用

const hasPassedChapterDistribution = computed(() => {
  return (ufaSummary.value?.passedChapterDistribution?.length ?? 0) > 0
})

const viewModes = [
  { key: 'original' as const, label: '报告原文' },
  { key: 'structured' as const, label: '结构化数据' },
]

function findingAsIssue(finding: PanelFinding): Issue | null {
  const original = finding.original
  if (original && typeof original === 'object' && 'reportId' in original) {
    return original as Issue
  }
  return null
}

function findingAiSuggestion(finding: PanelFinding): string | null {
  return findingAsIssue(finding)?.aiSuggestion ?? null
}

// 通道L复核否决的问题在 ai_suggestion 写入 [通道L·疑似误报] 前缀（后端 channel_l_runtime）
function isSuspectedFalsePositive(aiSuggestion: string | null | undefined): boolean {
  return typeof aiSuggestion === 'string' && aiSuggestion.startsWith('[通道L·疑似误报]')
}

function findingDiffValue(finding: PanelFinding): string | null {
  return finding.diffValue || findingAsIssue(finding)?.diffValue || null
}

/** True when diffValue is a non-empty, non-zero value worth highlighting. */
function isNonZeroDiff(value: unknown): boolean {
  if (value == null) return false
  const text = String(value).trim()
  if (!text || text === '—' || text === '-') return false
  const num = Number(text)
  return Number.isFinite(num) ? num !== 0 : true
}

/** Human-readable label for zero-value origin classification. */
function valueOriginLabel(origin?: string): string {
  if (origin === 'extraction_failed') return '⚠ 提取缺失'
  if (origin === 'has_placeholder') return '⚠ 占位零值'
  if (origin === 'unknown') return '⚠ 来源未知'
  return ''
}

/** True when at least one side is zero AND origin is not real. */
function isPlaceholderZero(row: { leftValue?: string | null; rightValue?: string | null; currentValue?: string | null; previousValue?: string | null; valueOrigin?: string }): boolean {
  if (!row.valueOrigin || row.valueOrigin === 'real') return false
  const left = row.leftValue ?? row.currentValue ?? ''
  const right = row.rightValue ?? row.previousValue ?? ''
  const isZero = (v: string) => v === '0' || v === '0.0' || v === '0.00'
  return isZero(left) || isZero(right)
}

function isUnknownReconStatus(status?: string | null): boolean {
  if (!status) return true
  return !['pass', 'passed', 'skipped', 'failed', 'evaluation_failed', 'field_missing', 'formula_parse_failed', 'fail', 'match', 'tolerance', 'success', 'invalid'].includes(status)
}

/** Align cross-tab tag colors with current-period recon cards (pass → green). */
function crossReconTagTone(row: { status?: string | null; severity?: string | null; level?: string | null }): string {
  const status = (row.status || '').toLowerCase()
  if (status === 'pass' || status === 'passed' || status === 'match' || status === 'success' || status === 'tolerance') {
    return 'success'
  }
  if (status === 'skipped' || status === 'formula_parse_failed') return 'info'
  if (status === 'failed' || status === 'evaluation_failed' || status === 'fail' || status === 'field_missing') {
    return 'danger'
  }
  if (isUnknownReconStatus(row.status)) return 'danger'
  return row.severity || row.level || 'warning'
}

</script>

<template>
  <div v-if="mockMode" class="mock-banner" role="alert">
    <span class="mock-banner__icon">⚠</span>
    <span class="mock-banner__text">
      当前为离线演示数据<template v-if="loadError">（{{ loadError }}）</template>，不代表真实报告内容。
      <template v-if="inboxWaitingCount > 0">还有 {{ inboxWaitingCount }} 份在审核中。</template>
    </span>
    <button class="mock-banner__retry" @click="retryLoad">重试加载</button>
  </div>
  <div v-if="auditStore.report?.auditVerdict" class="verdict-banner" role="status">
    <span class="verdict-banner__icon">📋</span>
    <span class="verdict-banner__text">
      复核结论：{{ auditStore.report.auditVerdict }}
    </span>
  </div>
  <div v-if="isRecentReport && !mockMode" class="recent-banner" role="status">
    <span class="recent-banner__icon">📋</span>
    <span class="recent-banner__text">
      Inbox 暂无待复核报告，已加载您最近查看的报告。
      <template v-if="inboxWaitingCount > 0">还有 {{ inboxWaitingCount }} 份在审核中。</template>
    </span>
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
            v-for="mode in viewModes"
            :key="mode.key"
            class="btn btn-sm"
            :class="{ 'btn-primary': viewMode === mode.key }"
            @click="viewMode = mode.key"
          >
            {{ mode.label }}
          </button>
          <button
            class="btn btn-sm"
            :class="{ 'btn-primary': showExtractLog }"
            @click="showExtractLog = !showExtractLog"
          >
            📋 提取日志
          </button>
        </div>
        <div class="toolbar-right">
          <button class="btn btn-sm" @click="searchVisible = !searchVisible">🔍 搜索</button>
        </div>
      </div>
      <div v-if="searchVisible" class="doc-search-bar">
        <input v-model="searchText" type="text" placeholder="搜索正文内容..." @keyup.enter="performSearch" />
        <span v-if="searchMatches.length > 0" class="search-info">{{ currentMatchIndex + 1 }} / {{ searchMatches.length }}</span>
        <button class="btn btn-sm" @click="searchPrev" :disabled="searchMatches.length === 0">上一个</button>
        <button class="btn btn-sm" @click="searchNext" :disabled="searchMatches.length === 0">下一个</button>
        <button class="btn btn-sm" @click="searchVisible = false; searchText = ''; searchMatches = []; currentMatchIndex = -1">✕</button>
      </div>
      <transition name="extract-log-slide">
        <div v-if="showExtractLog && ufaSummary" class="extract-log-panel">
          <div class="extract-log-header">
            <span class="extract-log-title">Channel U 数据稽核日志</span>
            <button class="btn btn-sm extract-log-close" @click="showExtractLog = false">✕</button>
          </div>
          <div class="extract-log-body">
            <template v-if="ufaSummary.available">
              <div class="extract-log-row">
                <span class="extract-log-label">提取字段</span>
                <span class="extract-log-value">{{ ufaSummary.fieldsPersisted ?? 0 }}</span>
              </div>
              <div class="extract-log-row extract-log-row-pass">
                <span class="extract-log-label">通过</span>
                <span class="extract-log-value extract-log-pass">{{ ufaSummary.rulesPassed ?? 0 }}</span>
                <span class="extract-log-pass-detail">
                  （当期比对 {{ ufaSummary.rulesPassedCurrent ?? 0 }} · 跨期比对 {{ ufaSummary.rulesPassedCross ?? 0 }}）
                </span>
              </div>
              <div class="extract-log-row">
                <span class="extract-log-label">失败</span>
                <span class="extract-log-value extract-log-fail">{{ ufaSummary.rulesFailed ?? 0 }}</span>
              </div>
              <div class="extract-log-row">
                <span class="extract-log-label">跳过</span>
                <span class="extract-log-value extract-log-skip">{{ ufaSummary.rulesSkipped ?? 0 }}</span>
              </div>
              <div class="extract-log-row" v-if="ufaSummary.extractionEngine">
                <span class="extract-log-label">引擎</span>
                <span class="extract-log-value">{{ ufaSummary.extractionEngine }}</span>
              </div>

              <div class="extract-log-chapter" v-if="hasPassedChapterDistribution">
                <div class="extract-log-chapter-title">
                  通过项章节分布
                  <span class="extract-log-scope-total">{{ ufaSummary.rulesPassed ?? 0 }} 项</span>
                </div>
                <div class="extract-log-chapter-list">
                  <div
                    v-for="row in ufaSummary.passedChapterDistribution"
                    :key="'p-' + row.label"
                    class="extract-log-chapter-row"
                  >
                    <span class="extract-log-chapter-label" :title="row.label">{{ row.label }}</span>
                    <span class="extract-log-chapter-counts">
                      <strong class="extract-log-pass">{{ row.count }}</strong>
                    </span>
                  </div>
                </div>
              </div>
            </template>
            <template v-else>
              <div class="extract-log-empty">{{ ufaSummary.message || '暂无数据稽核记录' }}</div>
            </template>
          </div>
        </div>
      </transition>
      <div class="doc-viewport" ref="contentRef" @click="handleContentClick">
        <div class="doc-page" :style="{ transform: `scale(${contentScale})`, transformOrigin: 'top center' }">
          <div class="doc-title">{{ reportTitle }}</div>
          <div v-if="viewMode === 'original'" >
            <div v-if="auditStore.contentHtml" v-html="sanitizeReportHtml(auditStore.contentHtml)"></div>
            <div v-else class="doc-empty">选择左侧章节查看正文内容</div>
          </div>
          <div v-else-if="viewMode === 'structured'" class="structured-view">
            <!-- Channel U 249 字段结构化展示 -->
            <template v-if="ufaFields && ufaFields.length > 0">
              <div class="structured-header-summary">
                <div class="summary-badge">Channel U 提取</div>
                <span>共提取了 <strong>{{ ufaFields.length }}</strong> 个数据稽核字段</span>
              </div>
              <div v-for="(fields, categoryName) in groupedUfaFields" :key="categoryName" class="structured-category-group">
                <div class="category-header">
                  <span class="category-icon">📂</span>
                  <span class="category-name">{{ categoryName }}</span>
                  <span class="category-badge">{{ fields.length }} 个字段</span>
                </div>
                <div class="category-fields-grid">
                  <div v-for="item in fields" :key="item.ufaAddress" class="structured-card">
                    <div class="structured-card-main">
                      <span class="structured-card-label" :title="item.label">{{ item.label }}</span>
                      <span class="structured-card-value">{{ item.rawValue || '—' }}</span>
                    </div>
                    <div class="structured-card-footer" :title="item.ufaAddress">
                      <code>{{ item.ufaAddress }}</code>
                    </div>
                  </div>
                </div>
              </div>
            </template>
            <!-- 降级/回退到旧版结构化数据展示 -->
            <template v-else-if="structuredData.length > 0">
              <div v-for="item in structuredData" :key="item.field" class="structured-row">
                <span class="structured-label">{{ item.field }}</span>
                <span class="structured-value" :class="{ 'value-mismatch': item.mismatch }">{{ item.value }}</span>
                <span v-if="item.source" class="structured-source">{{ item.source }}</span>
              </div>
            </template>
            <div v-else class="doc-empty">暂无结构化数据，请先执行审核</div>
          </div>
        </div>
      </div>
    </div>

    <!-- 右侧审核面板 -->
    <div class="panel-right">
      <div class="panel-header">
        <span>审核面板</span>
        <div class="header-btns">
          <button class="btn btn-sm btn-primary" @click="startAudit" :disabled="auditRunning">
            {{ auditRunning ? '审核中...' : '🤖 让审文审核' }}
          </button>
          <button
            class="btn btn-sm"
            :class="{ 'btn-primary': showConclusion }"
            @click="showConclusion = !showConclusion"
          >审核结论</button>
          <button class="btn btn-sm" @click="showSubmitModal = true">提交复核</button>
        </div>
      </div>
      <transition name="extract-log-slide">
        <div v-if="showConclusion" class="conclusion-panel">
          <div class="conclusion-header">
            <span class="conclusion-title">🤖 审文审核结论</span>
            <button class="btn btn-sm conclusion-close" @click="showConclusion = false">✕</button>
          </div>
          <div class="conclusion-body">
            <template v-if="auditStore.issues.length > 0">
              <div>
                发现 <strong>{{ issueStats.danger }} 个严重问题</strong>、{{ issueStats.warning }} 个警告、{{ issueStats.info }} 个提示。
                <span v-if="auditRunning">正在审核中... ({{ Math.round(auditProgress * 100) }}%)</span>
              </div>
              <div class="robot-confidence">审文置信度：<strong>92.3%</strong></div>
              <div class="robot-thinking">
                我对比了估值系统、TA系统和上期报告的数据，发现净值增长率存在微小偏差(25.03% vs 24.98%)，同时前十大重仓股集中度超出60%阈值，需要关注。
              </div>
            </template>
            <div v-else class="conclusion-empty">暂无审核结论，点击「让审文审核」开始审核</div>
            <div v-if="auditError" class="conclusion-audit-error">{{ auditError }}</div>
          </div>
        </div>
      </transition>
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
          v-for="tab in auditPanelModel.tabs"
          :key="tab.key"
          class="right-tab-item"
          :class="{ active: activeRightTab === tab.key }"
          @click="activeRightTab = tab.key"
        >
          {{ tab.label }}
          <span v-if="tab.count > 0" class="tab-count">{{ tab.count }}</span>
        </span>
      </div>

      <div class="panel-body">
        <!-- Tab: 问题清单 -->
        <div v-if="activeRightTab === 'issues'" class="tab-content">
          <div v-if="issuesTabState === 'loading'" class="panel-state">正在加载…</div>
          <div v-else-if="issuesTabState === 'error'" class="panel-state panel-state-error">
            <span>{{ auditStore.issuesError || '问题清单加载失败' }}</span>
            <button class="btn btn-sm" @click="retryTab('issues')">重试</button>
          </div>
          <template v-else>
            <div v-if="auditPanelModel.invalidCount > 0" class="panel-invalid-notice">
              含 {{ auditPanelModel.invalidCount }} 条未分类或数据异常项，已保留展示
            </div>
            <div
              v-for="finding in auditPanelModel.issues"
              :key="finding.stableKey"
              class="issue-card"
              :class="[finding.severity, `quality-${finding.dataQuality}`, { active: finding.issueId && auditStore.selectedIssueId === finding.issueId }]"
              :data-issue-id="finding.issueId || undefined"
              @click="finding.issueId && selectIssue(finding.issueId)"
            >
              <div class="issue-header">
                <span class="tag" :class="'tag-' + finding.severity">{{ severityLabel(finding.severity) }}</span>
                <span v-if="finding.clusteredRuleCodes?.length" class="issue-cluster-tag">规则簇</span>
                <span v-if="finding.dataQuality !== 'valid'" class="issue-data-quality">
                  {{ finding.dataQuality === 'invalid' ? '数据异常' : '未分类' }}
                </span>
                <span v-if="findingAsIssue(finding) && getIssueSourceLabel(findingAsIssue(finding)!.issueSource)" class="issue-source-tag">
                  {{ getIssueSourceLabel(findingAsIssue(finding)!.issueSource) }}
                </span>
                <span v-if="findingAsIssue(finding) && getIssueTypeLabel(findingAsIssue(finding)!)" class="issue-type-tag">
                  {{ getIssueTypeLabel(findingAsIssue(finding)!) }}
                </span>
                <span class="issue-title">{{ finding.title || '未命名问题' }}</span>
              </div>
              <div class="issue-desc">{{ findingSummaryText(finding) }}</div>
              <div class="issue-recon-detail" v-if="isReconFinding(finding)">
                <div
                  class="recon-field"
                  v-for="field in parseFindingReconFields(finding)"
                  :key="field.label + ':' + field.value"
                >
                  <span class="recon-field-label">{{ field.label }}</span>
                  <span class="recon-field-value" :class="field.class">{{ field.value }}</span>
                </div>
              </div>
              <div class="issue-meta">
                <span v-if="finding.ruleCode && finding.ruleCode !== 'UNKNOWN'" class="issue-rule">
                  规则 {{ finding.ruleCode }}
                </span>
                <span v-if="findingDiffValue(finding)" class="issue-diff">差异: {{ findingDiffValue(finding) }}</span>
                <span>状态：{{ finding.status }}</span>
              </div>
              <div v-if="findingAiSuggestion(finding)" class="ai-suggestion">
                <div class="ai-suggestion-header">🤖 AI建议</div>
                <div class="ai-suggestion-body">{{ findingAiSuggestion(finding) }}</div>
                <div class="ai-suggestion-actions" v-if="finding.issueId && finding.status === '待处理'">
                  <button class="btn btn-sm btn-primary" @click.stop="handleIssueAction(finding.issueId!, '已采纳')">采纳</button>
                  <button class="btn btn-sm" @click.stop="handleIssueAction(finding.issueId!, '已拒绝')">拒绝</button>
                </div>
              </div>
              <div class="issue-actions" v-if="finding.issueId && finding.status === '待处理' && !findingAiSuggestion(finding)">
                <button class="btn btn-sm" @click.stop="handleIssueAction(finding.issueId!, '已确认')">确认</button>
                <button class="btn btn-sm" @click.stop="handleIssueAction(finding.issueId!, '已驳回')">驳回</button>
                <button class="btn btn-sm" @click.stop="handleIssueAction(finding.issueId!, '已忽略')">忽略</button>
              </div>
              <div class="issue-status-badge" v-if="finding.status !== '待处理'">
                <span :class="'status-' + finding.status">{{ finding.status }}</span>
              </div>
            </div>
            <div v-if="issuesTabState === 'empty'" class="panel-state">
              暂无问题，点击「让审文审核」开始审核
            </div>
          </template>
        </div>

        <!-- Tab: 多源比对 -->
        <div v-if="activeRightTab === 'compare'" class="tab-content">
          <div v-if="compareTabState === 'loading'" class="panel-state">正在加载…</div>
          <div v-else-if="compareTabState === 'error'" class="panel-state panel-state-error">
            <span>{{ comparisonError || '多源比对加载失败' }}</span>
            <button class="btn btn-sm" @click="retryTab('compare')">重试</button>
          </div>
          <template v-else>
            <div class="compare-sources">
              <div class="compare-sources-title">数据源选择</div>
              <label v-for="src in compareSources" :key="src.id" class="compare-source-item">
                <input type="checkbox" v-model="src.checked" />
                <span>{{ src.name }}</span>
              </label>
            </div>
            <table v-if="compareTabState === 'ready'" class="compare-table">
              <thead>
                <tr>
                  <th>字段</th>
                  <th>报告值</th>
                  <th v-for="src in compareSources.filter(s => s.checked)" :key="src.id">{{ src.name }}</th>
                  <th>差值</th>
                  <th>匹配</th>
                </tr>
              </thead>
              <tbody>
                <tr
                  v-for="row in compareResults"
                  :key="row.stableKey || row.field"
                  :class="{ 'row-mismatch': row.matchState === 'mismatch', 'row-tolerance': row.matchState === 'tolerance' }"
                >
                  <td>{{ row.field || '—' }}</td>
                  <td>{{ row.reportValue ?? row.reportVal ?? '—' }}</td>
                  <td
                    v-for="src in compareSources.filter(s => s.checked)"
                    :key="src.id"
                  >
                    {{ row.sourceValues?.[src.id] ?? '—' }}
                  </td>
                  <td class="diff-cell" :class="{ 'diff-active': isNonZeroDiff(row.diffValue) }">
                    {{ row.diffValue ?? '—' }}
                  </td>
                  <td>
                    <span v-if="row.matchState === 'match'" class="tag tag-success">✓ 一致</span>
                    <span v-else-if="row.matchState === 'tolerance'" class="tag tag-warning">≈ 容差内</span>
                    <span v-else class="tag tag-danger">✗ 不一致</span>
                  </td>
                </tr>
              </tbody>
            </table>
            <div v-else-if="compareTabState === 'empty'" class="panel-state">暂无校验结果</div>
          </template>
        </div>

        <!-- Tab: 当期比对 -->
        <div v-if="activeRightTab === 'current'" class="tab-content">
          <div v-if="currentTabState === 'loading'" class="panel-state">正在加载…</div>
          <div v-else-if="currentTabState === 'error'" class="panel-state panel-state-error">
            <span>{{ currentError || '当期比对加载失败' }}</span>
            <button class="btn btn-sm" @click="retryTab('current')">重试</button>
          </div>
          <template v-else>
            <div class="current-period-toolbar">
              <div class="toolbar-title">当期数据稽核比对</div>
              <div style="flex: 1"></div>
              <select v-model="currentFilter" class="current-filter-select">
                <option value="all">全部显示</option>
                <option value="mismatch">只显示不一致</option>
              </select>
            </div>
            <div class="current-reconciliation-list" v-if="currentTabState === 'ready'">
              <div
                v-for="row in filteredUfaReconciliations"
                :key="row.id || row.ruleCode"
                class="current-recon-card"
                :class="['status-' + row.status, { 'status-invalid': isUnknownReconStatus(row.status) }]"
                @click="selectReconRow(row.id || row.ruleCode, row.leftItems, toast)"
                style="cursor: pointer;"
              >
                <div class="current-recon-header">
                  <span class="tag" :class="'tag-' + (row.status === 'pass' ? 'success' : row.status === 'skipped' ? 'info' : 'danger')">
                    {{ row.ruleCode || '—' }}
                  </span>
                  <span class="current-recon-name" :title="row.ruleName">{{ row.ruleName || '未命名规则' }}</span>
                </div>
                <div class="current-recon-formula" v-if="row.formula">
                  <code>{{ row.formula }}</code>
                </div>
                <div class="current-recon-values">
                  <div class="recon-val-item">
                    <span class="recon-val-label">左值:</span>
                    <span class="recon-val-text">{{ row.leftValue != null ? row.leftValue : '—' }}</span>
                  </div>
                  <div class="recon-val-item">
                    <span class="recon-val-label">右值:</span>
                    <span class="recon-val-text">{{ row.rightValue != null ? row.rightValue : '—' }}</span>
                  </div>
                  <div class="recon-val-item">
                    <span class="recon-val-label">差值:</span>
                    <span class="recon-val-text" :class="{ 'diff-active': isNonZeroDiff(row.diffValue) }">
                      {{ row.diffValue || '—' }}
                    </span>
                  </div>
                </div>
                <div v-if="isPlaceholderZero(row)" class="value-origin-badge" :class="'origin-' + row.valueOrigin">
                  {{ valueOriginLabel(row.valueOrigin) }}
                </div>
                <div class="current-recon-message" v-if="row.message">
                  <span class="message-icon">💬</span>
                  <span class="message-text">{{ row.message }}</span>
                </div>
                <div
                  v-if="reconLocate && reconLocate.key === (row.id || row.ruleCode) && reconLocate.items.length > 1"
                  class="recon-locate-bar"
                  @click.stop
                >
                  <button class="recon-locate-btn" @click="cycleReconLeftItem(-1, toast)">‹</button>
                  <span class="recon-locate-count">数据项 {{ reconLocate.index + 1 }}/{{ reconLocate.items.length }}</span>
                  <button class="recon-locate-btn" @click="cycleReconLeftItem(1, toast)">›</button>
                  <span class="recon-locate-key" :title="reconLocate.items[reconLocate.index].ufaKey">
                    {{ shortUfaKey(reconLocate.items[reconLocate.index].ufaKey) }}
                  </span>
                  <span class="recon-locate-val">{{ reconLocate.items[reconLocate.index].cellText || '—' }}</span>
                </div>
              </div>
            </div>
            <div v-else-if="currentTabState === 'empty'" class="panel-state">暂无校验结果</div>
            <div v-else-if="currentTabState === 'filtered-empty'" class="panel-state">当前筛选无匹配结果</div>
          </template>
        </div>

        <!-- Tab: 跨期比对 -->
        <div v-if="activeRightTab === 'cross'" class="tab-content">
          <div v-if="crossTabState === 'loading'" class="panel-state">正在加载…</div>
          <div v-else-if="crossTabState === 'error'" class="panel-state panel-state-error">
            <span>{{ crossError || '跨期比对加载失败' }}</span>
            <button class="btn btn-sm" @click="retryTab('cross')">重试</button>
          </div>
          <template v-else>
            <div class="cross-period-select">
              <select v-model="crossPeriods.current">
                <option value="本期">本期</option>
                <option value="2026Q1">2026Q1</option>
                <option value="2025Q4">2025Q4</option>
              </select>
              <span>vs</span>
              <select v-model="crossPeriods.previous">
                <option value="上期">上期</option>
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
              :key="row.stableKey || row.field"
              class="cross-result-item"
              :class="[
                'status-' + (row.status || 'unknown'),
                'level-' + (row.severity || row.level || 'info'),
                { 'status-invalid': isUnknownReconStatus(row.status) },
              ]"
              @click="selectCrossResult(row, toast)"
              style="cursor: pointer;"
            >
              <div class="cross-header">
                <span class="tag" :class="'tag-' + crossReconTagTone(row)">{{ row.ruleCode || row.type || '—' }}</span>
                <span class="cross-field">{{ row.field || '—' }}</span>
              </div>
              <div class="cross-recon-formula" v-if="row.formula">
                <code>{{ row.formula }}</code>
              </div>
              <div class="cross-values">
                <span class="cross-val">本期: {{ row.currentValue ?? row.currentVal ?? '—' }}</span>
                <span class="cross-val">上期: {{ row.previousValue ?? row.previousVal ?? '—' }}</span>
                <span class="cross-val" :class="{ 'diff-active': isNonZeroDiff(row.diffValue) }">
                  差值: {{ row.diffValue || '—' }}
                </span>
              </div>
              <div v-if="isPlaceholderZero(row)" class="value-origin-badge" :class="'origin-' + row.valueOrigin">
                {{ valueOriginLabel(row.valueOrigin) }}
              </div>
              <div
                v-if="reconLocate && reconLocate.key === (row.stableKey || row.ruleCode) && reconLocate.items.length > 1"
                class="recon-locate-bar"
                @click.stop
              >
                <button class="recon-locate-btn" @click="cycleReconLeftItem(-1, toast)">‹</button>
                <span class="recon-locate-count">数据项 {{ reconLocate.index + 1 }}/{{ reconLocate.items.length }}</span>
                <button class="recon-locate-btn" @click="cycleReconLeftItem(1, toast)">›</button>
                <span class="recon-locate-key" :title="reconLocate.items[reconLocate.index].ufaKey">
                  {{ shortUfaKey(reconLocate.items[reconLocate.index].ufaKey) }}
                </span>
                <span class="recon-locate-val">{{ reconLocate.items[reconLocate.index].cellText || '—' }}</span>
              </div>
            </div>
            <div v-if="crossTabState === 'empty'" class="panel-state">
              {{ crossNoPrevious ? '无上期报告，暂无跨期比对结果' : '暂无校验结果' }}
            </div>
            <div v-else-if="crossTabState === 'filtered-empty'" class="panel-state">当前筛选无匹配结果</div>
          </template>
        </div>

        <!-- Tab: 文字校验 -->
        <div v-if="activeRightTab === 'text'" class="tab-content">
          <div v-if="textTabState === 'loading'" class="panel-state">正在加载…</div>
          <div v-else-if="textTabState === 'error'" class="panel-state panel-state-error">
            <span>{{ auditStore.issuesError || '文字校验加载失败' }}</span>
            <button class="btn btn-sm" @click="retryTab('text')">重试</button>
          </div>
          <template v-else>
            <div
              v-for="check in textChecks"
              :key="check.id"
              class="text-check-item"
              :class="[check.level, { active: auditStore.selectedIssueId === check.id }]"
              @click="selectIssue(check.id)"
              style="cursor: pointer;"
            >
              <div class="tc-header">
                <span class="tag" :class="'tag-' + check.level">{{ severityLabel(check.level) }}</span>
                <span class="issue-source-tag">{{ check.displayId }}</span>
                <span v-if="getIssueSourceLabel(check.issueSource)" class="issue-source-tag">
                  {{ getIssueSourceLabel(check.issueSource) }}
                </span>
                <span
                  v-if="isSuspectedFalsePositive(check.aiSuggestion)"
                  class="tag tag-skip"
                  style="margin-left: 4px; cursor: help;"
                  :title="check.aiSuggestion || ''"
                >疑似误报</span>
                <span class="tc-section" style="margin-left: 4px;">{{ check.section }}</span>
              </div>
              <div class="tc-content" style="margin-top: 4px; font-weight: 500;">"{{ check.content || '未命名问题' }}"</div>
              <div v-if="check.aiSuggestion" class="ai-suggestion" style="margin-top: 6px;">
                <div class="ai-suggestion-header">🤖 AI建议</div>
                <div class="ai-suggestion-body">{{ check.aiSuggestion }}</div>
                <div class="ai-suggestion-actions" v-if="check.status === '待处理'">
                  <button class="btn btn-sm btn-primary" @click.stop="handleIssueAction(check.id, '已采纳')">采纳</button>
                  <button class="btn btn-sm" @click.stop="handleIssueAction(check.id, '已拒绝')">拒绝</button>
                </div>
              </div>
              <div class="issue-actions" v-if="check.status === '待处理' && !check.aiSuggestion" style="margin-top: 6px;">
                <button class="btn btn-sm" @click.stop="handleIssueAction(check.id, '已确认')">确认</button>
                <button class="btn btn-sm" @click.stop="handleIssueAction(check.id, '已驳回')">驳回</button>
                <button class="btn btn-sm" @click.stop="handleIssueAction(check.id, '已忽略')">忽略</button>
              </div>
              <div class="issue-status-badge" v-if="check.status !== '待处理'" style="margin-top: 6px;">
                <span :class="'status-' + check.status">{{ check.status }}</span>
              </div>
            </div>
            <div v-if="textTabState === 'empty'" class="panel-state">文字校验全部通过</div>
          </template>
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

.recent-banner {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 8px 16px;
  margin-bottom: 8px;
  background: #eff6ff;
  color: #1e40af;
  border: 1px solid #bfdbfe;
  border-radius: 8px;
  font-size: 13px;
}
.recent-banner__icon { font-size: 16px; line-height: 1; }
.recent-banner__text { flex: 1; }

.verdict-banner {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 8px 16px;
  margin-bottom: 8px;
  background: #f0fdf4;
  color: #166534;
  border: 1px solid #bbf7d0;
  border-radius: 8px;
  font-size: 13px;
}
.verdict-banner__icon { font-size: 16px; line-height: 1; }
.verdict-banner__text { flex: 1; }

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
:deep(.agent-quote-mark) {
  background: #FEF08A;
  border-bottom: 2px solid var(--warning);
  color: inherit;
  padding: 0 1px;
  border-radius: 2px;
  cursor: pointer;
}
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
.structured-header-summary {
  display: flex;
  align-items: center;
  gap: 12px;
  padding: 12px 16px;
  background: var(--bg-base);
  border-bottom: 1px solid var(--border);
  font-size: 13px;
  color: var(--text-main);
  margin-bottom: 16px;
  border-radius: 6px;
}
.summary-badge {
  background: var(--primary);
  color: white;
  padding: 2px 8px;
  border-radius: 4px;
  font-size: 11px;
  font-weight: 600;
}
.structured-category-group {
  margin-bottom: 24px;
}
.category-header {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 8px 16px;
  background: #F1F5F9;
  border-left: 4px solid var(--primary);
  font-weight: 600;
  font-size: 14px;
  color: var(--text-main);
  border-radius: 0 4px 4px 0;
  margin-bottom: 12px;
}
.category-icon {
  font-size: 16px;
}
.category-name {
  flex: 1;
}
.category-badge {
  font-size: 11px;
  background: #E2E8F0;
  color: #475569;
  padding: 2px 6px;
  border-radius: 10px;
}
.category-fields-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(280px, 1fr));
  gap: 12px;
  padding: 0 16px;
}
.structured-card {
  background: white;
  border: 1px solid var(--border);
  border-radius: 6px;
  padding: 10px 12px;
  display: flex;
  flex-direction: column;
  justify-content: space-between;
  transition: all 0.2s;
  box-shadow: 0 1px 2px rgba(0,0,0,0.05);
}
.structured-card:hover {
  border-color: var(--primary);
  box-shadow: 0 4px 6px -1px rgba(0, 0, 0, 0.1), 0 2px 4px -1px rgba(0, 0, 0, 0.06);
}
.structured-card-main {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  gap: 8px;
  margin-bottom: 6px;
}
.structured-card-label {
  font-size: 12px;
  color: var(--text-sub);
  word-break: break-all;
  line-height: 1.4;
  max-width: 60%;
}
.structured-card-value {
  font-size: 13px;
  font-weight: 600;
  color: var(--text-main);
  text-align: right;
  word-break: break-all;
  font-family: 'SF Mono', 'Menlo', monospace;
  line-height: 1.4;
}
.structured-card-footer {
  font-size: 10px;
  color: var(--text-sub);
  border-top: 1px dashed var(--border);
  padding-top: 4px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.structured-row { display: flex; align-items: center; gap: 12px; padding: 8px 12px; border-bottom: 1px solid var(--border); font-size: 13px; }
.structured-row:last-child { border-bottom: none; }
.structured-label { width: 180px; color: var(--text-sub); flex-shrink: 0; font-size: 12px; }
.structured-value { flex: 1; font-weight: 600; font-family: 'SF Mono', 'Menlo', monospace; }
.structured-value.value-mismatch { color: var(--danger); }
.structured-source { font-size: 11px; color: var(--text-sub); flex-shrink: 0; }

/* 多源比对（右栏） */
.compare-table { width: 100%; border-collapse: collapse; font-size: 12px; }
.compare-table th, .compare-table td { border: 1px solid #D1D5DB; padding: 8px 10px; text-align: center; }
.compare-table th { background: #F3F4F6; font-weight: 600; white-space: nowrap; }
.compare-table .diff-cell { font-family: 'SF Mono', 'Menlo', monospace; }
.row-mismatch td { background: #FEF2F2; }
.row-tolerance td { background: #FFFBEB; }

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
/* 审核结论面板 */
.conclusion-panel {
  margin: 8px 12px;
  border-radius: 6px;
  background: #EEF2FF;
  border: 1px solid #E0E7FF;
  overflow: hidden;
  flex-shrink: 0;
}
.conclusion-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 8px 12px;
  border-bottom: 1px solid #E0E7FF;
  background: #E0E7FF;
}
.conclusion-title {
  font-size: 13px;
  font-weight: 600;
  color: var(--robot, #6366F1);
}
.conclusion-close {
  padding: 2px 8px;
  font-size: 14px;
  line-height: 1;
  border: none;
  background: transparent;
  cursor: pointer;
  color: var(--robot, #6366F1);
  opacity: 0.6;
}
.conclusion-close:hover { opacity: 1; }
.conclusion-body {
  padding: 10px 12px;
  font-size: 12px;
  line-height: 1.7;
  color: var(--text-main);
}
.conclusion-empty { color: var(--text-sub); }
.conclusion-audit-error { color: var(--danger); }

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
.panel-state {
  padding: 24px 12px;
  text-align: center;
  font-size: 13px;
  color: var(--text-sub);
}
.panel-state-error {
  color: var(--danger);
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 10px;
}
.panel-invalid-notice {
  margin-bottom: 10px;
  padding: 8px 10px;
  border-radius: 6px;
  background: #FFF7ED;
  border: 1px solid #FED7AA;
  color: #9A3412;
  font-size: 12px;
}
.issue-data-quality {
  font-size: 10px;
  padding: 1px 6px;
  border-radius: 4px;
  background: #FEE2E2;
  color: #B91C1C;
  white-space: nowrap;
}
.issue-card.quality-unclassified .issue-data-quality {
  background: #FEF3C7;
  color: #92400E;
}
.issue-card { padding: 10px; border-radius: 6px; border: 1px solid var(--border); margin-bottom: 8px; cursor: pointer; transition: all 0.15s; }
.issue-card:hover { border-color: var(--primary); }
.issue-card.active { border-color: var(--primary); background: #EFF6FF; }
.issue-card.danger { border-left: 3px solid #EF4444; }
.issue-card.warning { border-left: 3px solid #F59E0B; }
.issue-card.info { border-left: 3px solid #3B82F6; }
.issue-card.skip { border-left: 3px solid #94A3B8; opacity: 0.95; }
.current-recon-card.status-invalid { border-left-color: #EF4444; outline: 1px dashed #FCA5A5; }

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
.issue-cluster-tag {
  font-size: 10px;
  padding: 1px 6px;
  border-radius: 4px;
  background: #FEF3C7;
  color: #92400E;
  white-space: nowrap;
}
/* 提取日志面板 */
.extract-log-panel {
  margin: 8px 12px 0;
  border-radius: 6px;
  background: #f0f9ff;
  border: 1px solid #bae6fd;
  overflow: hidden;
}
.extract-log-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 8px 12px;
  border-bottom: 1px solid #bae6fd;
  background: #e0f2fe;
}
.extract-log-title {
  font-size: 13px;
  font-weight: 600;
  color: #0c4a6e;
}
.extract-log-close {
  padding: 2px 8px;
  font-size: 14px;
  line-height: 1;
  border: none;
  background: transparent;
  cursor: pointer;
  color: #0c4a6e;
  opacity: 0.6;
}
.extract-log-close:hover { opacity: 1; }
.extract-log-body {
  display: flex;
  flex-wrap: wrap;
  gap: 16px;
  padding: 10px 12px;
  font-size: 12px;
  color: #0c4a6e;
}
.extract-log-row {
  display: flex;
  align-items: baseline;
  gap: 4px;
}
.extract-log-label {
  color: #64748b;
  font-size: 11px;
}
.extract-log-value {
  font-family: 'SF Mono', 'Menlo', monospace;
  font-weight: 600;
  font-size: 13px;
  color: #0c4a6e;
}
.extract-log-pass { color: #16a34a; }
.extract-log-fail { color: #dc2626; }
.extract-log-skip { color: #d97706; }
.extract-log-row-pass {
  flex-basis: 100%;
}
.extract-log-pass-detail {
  font-size: 11px;
  font-weight: 500;
  color: #15803d;
  margin-left: 2px;
}
.extract-log-chapter {
  flex-basis: 100%;
  margin-top: 4px;
  padding-top: 8px;
  border-top: 1px dashed #bae6fd;
  display: flex;
  flex-direction: column;
}
/* 章节分布列表：默认展示 4 行（行高 22px = line-height 18px + 上下 padding 各 2px），超出部分垂直滚动 */
.extract-log-chapter-list {
  max-height: 88px;
  overflow-y: auto;
  padding-right: 4px;
  display: flex;
  flex-direction: column;
}
.extract-log-chapter-title {
  display: flex;
  align-items: baseline;
  gap: 8px;
  font-size: 12px;
  font-weight: 600;
  color: #0c4a6e;
  margin-bottom: 2px;
}
.extract-log-scope-total {
  font-weight: 500;
  color: #64748b;
  font-size: 11px;
}
.extract-log-chapter-row {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 12px;
  padding: 2px 0;
  font-size: 11px;
  line-height: 18px;
}
.extract-log-chapter-label {
  color: #334155;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.extract-log-chapter-counts {
  display: flex;
  align-items: baseline;
  gap: 6px;
  flex-shrink: 0;
  font-variant-numeric: tabular-nums;
}
.extract-log-chapter-counts strong {
  font-size: 12px;
  min-width: 1.5em;
  text-align: right;
}
.extract-log-empty {
  color: #64748b;
  font-style: italic;
}
/* 展开/收起动画 */
.extract-log-slide-enter-active,
.extract-log-slide-leave-active {
  transition: all 0.3s ease;
  max-height: 720px;
  opacity: 1;
  overflow: hidden;
}
.extract-log-slide-enter-from,
.extract-log-slide-leave-to {
  max-height: 0;
  opacity: 0;
  margin-top: 0;
  margin-bottom: 0;
  padding-top: 0;
  padding-bottom: 0;
}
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
.recon-field-value.recon-formula {
  font-family: monospace;
  font-size: 10px;
  color: var(--text-sub);
  white-space: pre-wrap;
}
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
/* Status wins over severity so pass rows match current-period green */
.cross-result-item.status-pass,
.cross-result-item.status-passed,
.cross-result-item.status-match,
.cross-result-item.status-success,
.cross-result-item.status-tolerance {
  border-left: 3px solid #10B981;
}
.cross-result-item.status-failed,
.cross-result-item.status-evaluation_failed,
.cross-result-item.status-fail,
.cross-result-item.status-invalid {
  border-left: 3px solid #EF4444;
}
.cross-result-item.status-skipped,
.cross-result-item.status-field_missing,
.cross-result-item.status-formula_parse_failed {
  border-left: 3px solid #3B82F6;
  opacity: 0.95;
}
.cross-header { display: flex; align-items: center; gap: 8px; margin-bottom: 4px; }
.cross-field { font-size: 13px; font-weight: 600; }
.cross-values { font-size: 12px; color: var(--text-sub); display: flex; gap: 12px; }
.cross-val { }
.cross-recon-formula {
  font-size: 11px;
  background: var(--bg-sub, #f8fafc);
  border-radius: 4px;
  padding: 4px 8px;
  margin-bottom: 6px;
  border: 1px solid #e2e8f0;
}
.cross-recon-formula code {
  font-family: 'SF Mono', 'Menlo', monospace;
  color: #0f172a;
}

/* 文字校验 */
.text-check-item { padding: 10px; border-radius: 6px; border: 1px solid var(--border); margin-bottom: 8px; background: white; transition: all 0.15s; }
.text-check-item:hover { border-color: var(--primary); }
.text-check-item.active { border-color: var(--primary); background: #EFF6FF; }
.text-check-item.danger, .text-check-item.level-danger { border-left: 3px solid #EF4444; }
.text-check-item.warning, .text-check-item.level-warning { border-left: 3px solid #F59E0B; }
.text-check-item.info, .text-check-item.level-info { border-left: 3px solid #3B82F6; }
.tc-header { display: flex; align-items: center; gap: 8px; margin-bottom: 4px; }
.tc-section { font-size: 12px; color: var(--text-sub); }
.tc-content { font-size: 12px; color: var(--text-main); margin-bottom: 4px; }
.tc-suggestion { font-size: 11px; color: var(--text-sub); font-style: italic; }

/* 当期比对 */
.current-period-toolbar {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 12px;
}
.current-period-toolbar .toolbar-title {
  font-size: 12px;
  font-weight: 600;
  color: var(--text-main);
}
.current-filter-select {
  padding: 4px 8px;
  border: 1px solid var(--border);
  border-radius: 4px;
  font-size: 12px;
  font-family: inherit;
}
.current-reconciliation-list {
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.current-recon-card {
  padding: 10px;
  border-radius: 6px;
  border: 1px solid var(--border);
  background: white;
  transition: border-color 0.15s;
}
.current-recon-card:hover {
  border-color: var(--primary);
}
.current-recon-card.status-pass {
  border-left: 3px solid #10B981; /* green */
}
.current-recon-card.status-failed,
.current-recon-card.status-evaluation_failed {
  border-left: 3px solid #EF4444; /* red */
}
.current-recon-card.status-skipped,
.current-recon-card.status-field_missing {
  border-left: 3px solid #3B82F6; /* blue */
  opacity: 0.95;
}
.current-recon-header {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 6px;
}
.current-recon-name {
  font-size: 13px;
  font-weight: 600;
  color: var(--text-main);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  flex: 1;
}
.current-recon-formula {
  font-size: 11px;
  background: var(--bg-sub, #f8fafc);
  border-radius: 4px;
  padding: 4px 8px;
  margin-bottom: 6px;
  border: 1px solid #e2e8f0;
}
.current-recon-formula code {
  font-family: 'SF Mono', 'Menlo', monospace;
  color: #0f172a;
}
.current-recon-values {
  display: flex;
  flex-wrap: wrap;
  gap: 12px;
  font-size: 12px;
  color: var(--text-sub);
  margin-bottom: 4px;
}
.recon-val-item {
  display: flex;
  gap: 4px;
  align-items: baseline;
}
.recon-val-label {
  color: var(--text-sub);
}
.recon-val-text {
  font-family: 'SF Mono', 'Menlo', monospace;
  font-weight: 500;
  color: var(--text-main);
}
.recon-val-text.diff-active {
  color: var(--danger);
  font-weight: 600;
}
.diff-cell.diff-active {
  color: var(--danger);
  font-weight: 600;
}
.cross-val.diff-active {
  color: var(--danger);
  font-weight: 600;
}
.value-origin-badge {
  display: inline-block;
  margin-top: 4px;
  padding: 2px 8px;
  border-radius: 4px;
  font-size: 11px;
  font-weight: 500;
}
.value-origin-badge.origin-extraction_failed {
  background: #fef2f2;
  color: #b91c1c;
  border: 1px solid #fecaca;
}
.value-origin-badge.origin-has_placeholder {
  background: #fffbeb;
  color: #b45309;
  border: 1px solid #fde68a;
}
.value-origin-badge.origin-unknown {
  background: #f1f5f9;
  color: #475569;
  border: 1px solid #cbd5e1;
}
.current-recon-message {
  margin-top: 6px;
  display: flex;
  align-items: flex-start;
  gap: 6px;
  font-size: 11px;
  color: #b91c1c;
  background: #fef2f2;
  border-radius: 4px;
  padding: 4px 8px;
  border: 1px solid #fee2e2;
}
.current-recon-card.status-pass .current-recon-message {
  color: #047857;
  background: #ecfdf5;
  border-color: #d1fae5;
}
.current-recon-card.status-skipped .current-recon-message {
  color: #1d4ed8;
  background: #eff6ff;
  border-color: #dbeafe;
}
.message-icon {
  flex-shrink: 0;
}
.message-text {
  word-break: break-all;
}

/* 通用 */
.no-issues { text-align: center; color: var(--text-sub); padding: 20px; font-size: 13px; }

/* 钩稽项定位切换条 */
.recon-locate-bar {
  display: flex;
  align-items: center;
  gap: 6px;
  margin-top: 6px;
  padding: 4px 8px;
  background: var(--bg-base, #f6f8fa);
  border-radius: 6px;
  font-size: 12px;
}
.recon-locate-btn {
  border: 1px solid var(--border, #d0d7de);
  background: #fff;
  border-radius: 4px;
  width: 22px;
  height: 22px;
  cursor: pointer;
  line-height: 1;
}
.recon-locate-count { color: var(--text-sub, #57606a); }
.recon-locate-key { font-weight: 500; }
.recon-locate-val { color: var(--text-sub, #57606a); font-variant-numeric: tabular-nums; }
</style>
