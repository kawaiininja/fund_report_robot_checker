<script setup lang="ts">
/**
 * 统计分析
 * P2: ECharts + composable/子组件拆分 + CSV 导出
 * P3: page_module_registry(analytics) 显隐/排序
 */
import { onMounted, ref, inject } from 'vue'
import AnalyticsKpiGrid from './analytics/AnalyticsKpiGrid.vue'
import AnalyticsTrendCard from './analytics/AnalyticsTrendCard.vue'
import AnalyticsSeverityCard from './analytics/AnalyticsSeverityCard.vue'
import AnalyticsRadarCard from './analytics/AnalyticsRadarCard.vue'
import AnalyticsHeatmapCard from './analytics/AnalyticsHeatmapCard.vue'
import AnalyticsTopRulesCard from './analytics/AnalyticsTopRulesCard.vue'
import AnalyticsTimelineCard from './analytics/AnalyticsTimelineCard.vue'
import AnalyticsCostSection from './analytics/AnalyticsCostSection.vue'
import AnalyticsModulePanel from './analytics/AnalyticsModulePanel.vue'
import { useAnalyticsData } from './analytics/useAnalyticsData'
import { useAnalyticsModules } from './analytics/useAnalyticsModules'
import { buildAnalyticsCsv, downloadAnalyticsCsv } from './analytics/exportAnalyticsCsv'

const toast: any = inject('toast')
const timeRange = ref('30d')
const selectedQuarter = ref('')
const exporting = ref(false)

const {
  loading,
  kpiData,
  kpiDeltas,
  perfRating,
  interceptRate,
  analystEquiv,
  trendData,
  stackedData,
  topRules,
  radarData,
  heatmapData,
  timeline,
  costData,
  aiInsight,
  quarterOptions,
  formatQuarter,
  loadData,
} = useAnalyticsData({ timeRange, selectedQuarter })

const {
  registryModules,
  hiddenModules,
  showModulePanel,
  isVisible,
  toggleModule,
} = useAnalyticsModules()

onMounted(() => {
  loadData()
})

function onTimeRangeBlocked() {
  toast?.info?.('季度模式下趋势按所选季度展示')
}

function handleExport() {
  exporting.value = true
  try {
    const csv = buildAnalyticsCsv({
      quarterLabel: formatQuarter(selectedQuarter.value),
      kpi: kpiData.value,
      deltas: kpiDeltas.value,
      perfRating: perfRating.value,
      interceptRate: interceptRate.value,
      analystEquiv: analystEquiv.value,
      insight: aiInsight.value,
      trend: trendData.value,
      severity: stackedData.value,
      radar: radarData.value,
      topRules: topRules.value,
      timeline: timeline.value,
      cost: costData.value,
    })
    downloadAnalyticsCsv(csv)
    toast?.success?.('报表已导出')
  } catch (e) {
    console.error(e)
    toast?.error?.('导出失败')
  } finally {
    exporting.value = false
  }
}
</script>

<template>
  <div class="analytics-page">
    <div v-if="isVisible('hero')" class="robot-hero">
      <div class="r-big">🤖</div>
      <div>
        <div class="r-title">审文绩效 · <strong>统计分析</strong></div>
        <div class="r-sub-text">
          累计审核 {{ kpiData.totalReports }} 份 | 自动通过率 {{ kpiData.autoPassRate }}% | 严重问题拦截 {{ kpiData.dangerIntercept }} 条 | 节省 {{ kpiData.savedHours }} 工时
        </div>
      </div>
      <div class="hero-right">
        <div class="perf-rating">
          <span class="rating-label">绩效评级</span>
          <span class="rating-value">{{ perfRating }}</span>
        </div>
        <select v-model="selectedQuarter" class="quarter-select">
          <option value="">近30天</option>
          <option v-for="q in quarterOptions" :key="q" :value="q">{{ formatQuarter(q) }}</option>
        </select>
        <div class="hero-actions">
          <button class="btn btn-sm" @click="showModulePanel = !showModulePanel" title="模块显示">🧩 模块</button>
          <button class="btn btn-sm btn-primary" :disabled="exporting || loading" @click="handleExport">
            {{ exporting ? '导出中…' : '📤 导出报表' }}
          </button>
          <AnalyticsModulePanel
            v-if="showModulePanel"
            :modules="registryModules"
            :hidden-keys="hiddenModules"
            @toggle="toggleModule"
            @close="showModulePanel = false"
          />
        </div>
      </div>
    </div>

    <!-- hero 隐藏时仍保留筛选/导出工具条 -->
    <div v-else class="toolbar">
      <select v-model="selectedQuarter" class="quarter-select">
        <option value="">近30天</option>
        <option v-for="q in quarterOptions" :key="q" :value="q">{{ formatQuarter(q) }}</option>
      </select>
      <button class="btn btn-sm" @click="showModulePanel = !showModulePanel">🧩 模块</button>
      <button class="btn btn-sm btn-primary" :disabled="exporting || loading" @click="handleExport">
        {{ exporting ? '导出中…' : '📤 导出报表' }}
      </button>
      <div class="toolbar-panel-wrap">
        <AnalyticsModulePanel
          v-if="showModulePanel"
          :modules="registryModules"
          :hidden-keys="hiddenModules"
          @toggle="toggleModule"
          @close="showModulePanel = false"
        />
      </div>
    </div>

    <AnalyticsKpiGrid
      v-if="isVisible('kpi')"
      :kpi="kpiData"
      :deltas="kpiDeltas"
      :intercept-rate="interceptRate"
      :analyst-equiv="analystEquiv"
    />

    <div v-if="isVisible('trend') || isVisible('severity')" class="chart-grid">
      <AnalyticsTrendCard
        v-if="isVisible('trend')"
        :class="{ 'span-full': !isVisible('severity') }"
        :data="trendData"
        :insight="aiInsight"
        :time-range="timeRange"
        :quarter-locked="!!selectedQuarter"
        @update:time-range="timeRange = $event"
        @time-range-blocked="onTimeRangeBlocked"
      />
      <AnalyticsSeverityCard
        v-if="isVisible('severity')"
        :class="{ 'span-full': !isVisible('trend') }"
        :data="stackedData"
      />
    </div>

    <div v-if="isVisible('radar') || isVisible('heatmap')" class="chart-grid">
      <AnalyticsRadarCard
        v-if="isVisible('radar')"
        :class="{ 'span-full': !isVisible('heatmap') }"
        :data="radarData"
      />
      <AnalyticsHeatmapCard
        v-if="isVisible('heatmap')"
        :class="{ 'span-full': !isVisible('radar') }"
        :data="heatmapData"
      />
    </div>

    <AnalyticsTopRulesCard v-if="isVisible('top_rules')" :rules="topRules" />

    <div v-if="isVisible('timeline') || isVisible('cost')" class="chart-grid bottom-grid">
      <AnalyticsTimelineCard
        v-if="isVisible('timeline')"
        :class="{ 'span-full': !isVisible('cost') }"
        :events="timeline"
      />
      <AnalyticsCostSection
        v-if="isVisible('cost')"
        :class="{ 'span-full': !isVisible('timeline') }"
        :items="costData"
      />
    </div>
  </div>
</template>

<style scoped>
.chart-grid {
  display: grid;
  grid-template-columns: repeat(2, 1fr);
  gap: 16px;
  margin-bottom: 16px;
}
.span-full { grid-column: 1 / -1; }
.bottom-grid { margin-top: 16px; }

.hero-right {
  margin-left: auto;
  display: flex;
  align-items: center;
  gap: 12px;
  position: relative;
}
.hero-actions { position: relative; display: flex; gap: 8px; align-items: center; }
.quarter-select {
  padding: 4px 10px;
  border: 1px solid var(--border);
  border-radius: 4px;
  font-size: 12px;
}
.perf-rating {
  display: flex;
  flex-direction: column;
  align-items: center;
  padding: 6px 12px;
  background: linear-gradient(135deg, #EEF2FF, #F3E8FF);
  border-radius: 8px;
}
.rating-label { font-size: 10px; color: var(--text-sub); }
.rating-value { font-size: 20px; font-weight: 800; color: #6366F1; }

.toolbar {
  display: flex;
  gap: 8px;
  align-items: center;
  margin-bottom: 12px;
  position: relative;
}
.toolbar-panel-wrap { position: relative; }

@media (max-width: 1024px) {
  .chart-grid { grid-template-columns: 1fr; }
}
</style>
