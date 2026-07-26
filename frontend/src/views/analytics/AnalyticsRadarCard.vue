<script setup lang="ts">
import { computed } from 'vue'
import EChartWidget from '@/components/EChartWidget.vue'
import type { RobotDimension } from '@/api/analytics'
import { buildRadarOption } from './chartOptions'

const props = defineProps<{ data: RobotDimension[] }>()
const option = computed(() => buildRadarOption(props.data))
</script>

<template>
  <div class="card chart-card">
    <div class="card-header">
      <span class="card-title">🕸️ 审文能力雷达图</span>
    </div>
    <div class="chart-body center">
      <EChartWidget :option="option" height="240px" />
    </div>
  </div>
</template>

<style scoped>
.chart-card { min-height: 280px; }
.center { display: flex; justify-content: center; }
</style>
