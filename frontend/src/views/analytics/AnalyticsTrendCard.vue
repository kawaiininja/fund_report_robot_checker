<script setup lang="ts">
import { computed } from 'vue'
import EChartWidget from '@/components/EChartWidget.vue'
import type { TrendPoint } from '@/api/analytics'
import { buildTrendOption } from './chartOptions'

const props = defineProps<{
  data: TrendPoint[]
  insight: string
  timeRange: string
  quarterLocked: boolean
}>()

const emit = defineEmits<{
  'update:timeRange': [value: string]
  timeRangeBlocked: []
}>()

const option = computed(() => buildTrendOption(props.data))

function onClick(range: string) {
  if (props.quarterLocked) {
    emit('timeRangeBlocked')
    return
  }
  emit('update:timeRange', range)
}
</script>

<template>
  <div class="card chart-card">
    <div class="card-header">
      <span class="card-title">📈 审核量趋势</span>
      <div class="time-btns">
        <button
          v-for="t in ['7天', '30天', '90天']"
          :key="t"
          class="btn btn-sm"
          :class="{ 'btn-primary': timeRange === t.replace('天', 'd'), 'btn-disabled': quarterLocked }"
          :disabled="quarterLocked"
          @click="onClick(t.replace('天', 'd'))"
        >{{ t }}</button>
      </div>
    </div>
    <div class="chart-body">
      <EChartWidget v-if="data.length > 0" :option="option" height="220px" />
      <div v-else class="empty">暂无趋势数据</div>
      <div class="robot-thinking-note">
        <span class="rtn-icon">🤖</span>
        <span>{{ insight }}</span>
      </div>
    </div>
  </div>
</template>

<style scoped>
.chart-card { min-height: 280px; }
.chart-body { padding: 8px 0; }
.time-btns { display: flex; gap: 4px; }
.btn-disabled:disabled { opacity: 0.5; cursor: not-allowed; }
.empty { text-align: center; padding: 60px; color: var(--text-sub); }
.robot-thinking-note {
  display: flex; align-items: flex-start; gap: 6px; margin-top: 10px;
  padding: 8px 12px; background: #F8FAFC; border: 1px solid #E2E8F0;
  border-radius: 6px; font-size: 12px; color: var(--text-sub); line-height: 1.5;
}
.rtn-icon { flex-shrink: 0; font-size: 14px; }
</style>
