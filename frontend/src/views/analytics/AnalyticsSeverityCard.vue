<script setup lang="ts">
import { computed } from 'vue'
import EChartWidget from '@/components/EChartWidget.vue'
import type { IssueSeverityStack } from '@/api/analytics'
import { buildSeverityOption } from './chartOptions'

const props = defineProps<{ data: IssueSeverityStack[] }>()

const total = computed(() =>
  props.data.reduce((s, i) => s + (i.danger || 0) + (i.warning || 0) + (i.info || 0), 0),
)
const option = computed(() => buildSeverityOption(props.data))
</script>

<template>
  <div class="card chart-card severity-card">
    <div class="card-header">
      <span class="card-title">📊 问题严重度按类型分布</span>
      <span class="severity-summary">共 {{ total }} 个问题</span>
    </div>
    <div class="chart-body">
      <EChartWidget v-if="data.length > 0" :option="option" height="240px" />
      <div v-else class="empty">暂无分布数据</div>
    </div>
  </div>
</template>

<style scoped>
.severity-card { min-height: auto; }
.severity-summary { font-size: 11px; color: var(--text-sub); font-weight: 400; }
.empty { text-align: center; padding: 60px; color: var(--text-sub); }
</style>
