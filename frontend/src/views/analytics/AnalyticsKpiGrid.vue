<script setup lang="ts">
import type { AnalyticsDeltas } from '@/api/analytics'
import type { AnalyticsKpiData } from './useAnalyticsData'

defineProps<{
  kpi: AnalyticsKpiData
  deltas: AnalyticsDeltas
  interceptRate: number
  analystEquiv: number
}>()

function formatDelta(value: number, suffix: string = ''): string {
  if (value === 0) return '-'
  const sign = value > 0 ? '↑' : '↓'
  return `${sign} ${Math.abs(value)}${suffix}`
}

function durationDeltaClass(sec: number): 'up' | 'down' {
  return sec >= 0 ? 'down' : 'up'
}
</script>

<template>
  <div class="kpi-grid kpi-grid-6">
    <div class="kpi-card">
      <div class="kpi-label">📄 本周期审核</div>
      <div class="kpi-value">{{ kpi.periodReports }}</div>
      <div class="kpi-trend" :class="deltas.reportsDeltaPct >= 0 ? 'up' : 'down'">{{ formatDelta(deltas.reportsDeltaPct, '%') }}</div>
    </div>
    <div class="kpi-card">
      <div class="kpi-label">✅ 自动通过率</div>
      <div class="kpi-value">{{ kpi.autoPassRate }}%</div>
      <div class="kpi-trend" :class="deltas.autoPassDeltaPp >= 0 ? 'up' : 'down'">{{ formatDelta(deltas.autoPassDeltaPp, 'pp') }}</div>
    </div>
    <div class="kpi-card">
      <div class="kpi-label">⏱️ 平均审核用时</div>
      <div class="kpi-value">{{ kpi.avgDuration }}</div>
      <div class="kpi-trend" :class="durationDeltaClass(deltas.durationDeltaSec)">{{ formatDelta(deltas.durationDeltaSec, 's') }}</div>
    </div>
    <div class="kpi-card">
      <div class="kpi-label">🚨 严重问题拦截</div>
      <div class="kpi-value">{{ kpi.dangerIntercept }}</div>
      <div class="kpi-trend up">拦截度 {{ interceptRate }}%</div>
    </div>
    <div class="kpi-card">
      <div class="kpi-label">🤝 人工确认率</div>
      <div class="kpi-value">{{ kpi.humanMachineConfirmRate }}%</div>
      <div class="kpi-sub">已处理问题中标记为「已确认」的比例</div>
      <div class="kpi-trend" :class="deltas.agreeDeltaPp >= 0 ? 'up' : 'down'">{{ formatDelta(deltas.agreeDeltaPp, 'pp') }}</div>
    </div>
    <div class="kpi-card">
      <div class="kpi-label">⏰ 节省工时</div>
      <div class="kpi-value">{{ kpi.savedHours }}h</div>
      <div class="kpi-trend up">≈{{ analystEquiv }}位分析师</div>
    </div>
  </div>
</template>

<style scoped>
.kpi-grid-6 {
  display: grid;
  grid-template-columns: repeat(6, 1fr);
  gap: 12px;
  margin-bottom: 16px;
}
.kpi-trend { font-size: 11px; margin-top: 4px; }
.kpi-sub { font-size: 10px; color: var(--text-sub); margin-top: 2px; line-height: 1.3; }
.kpi-trend.up { color: var(--danger); }
.kpi-trend.down { color: var(--success); }
@media (max-width: 1024px) {
  .kpi-grid-6 { grid-template-columns: repeat(3, 1fr); }
}
@media (max-width: 640px) {
  .kpi-grid-6 { grid-template-columns: repeat(2, 1fr); }
}
</style>
