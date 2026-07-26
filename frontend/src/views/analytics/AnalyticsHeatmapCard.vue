<script setup lang="ts">
import { computed } from 'vue'
import EChartWidget from '@/components/EChartWidget.vue'
import { buildHeatmapOption } from './chartOptions'

const props = defineProps<{ data: number[][] }>()
const option = computed(() => buildHeatmapOption(props.data))
const hasData = computed(() => props.data.some((row) => row.some((v) => v > 0)))
</script>

<template>
  <div class="card chart-card">
    <div class="card-header">
      <span class="card-title">🔥 审文处理节奏热力图</span>
    </div>
    <div class="chart-body">
      <EChartWidget v-if="data.length > 0" :option="option" height="220px" />
      <div v-else class="empty">暂无热力数据</div>
      <div v-if="data.length > 0 && !hasData" class="hint">近期待处理量为空，热力图呈灰色基线</div>
    </div>
  </div>
</template>

<style scoped>
.chart-card { min-height: 280px; }
.empty { text-align: center; padding: 60px; color: var(--text-sub); }
.hint { text-align: center; font-size: 11px; color: var(--text-sub); margin-top: 4px; }
</style>
