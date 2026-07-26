<script setup lang="ts">
import type { AnalyticsCostCard } from './useAnalyticsData'

defineProps<{ items: AnalyticsCostCard[] }>()
</script>

<template>
  <div class="card">
    <div class="card-header">
      <span class="card-title">💰 节省人工成本</span>
    </div>
    <div class="chart-body">
      <div class="cost-grid">
        <div v-for="item in items" :key="item.label" class="cost-card">
          <div class="cost-icon">{{ item.icon }}</div>
          <div class="cost-value">{{ item.value }}</div>
          <div class="cost-label">{{ item.label }}</div>
        </div>
      </div>
    </div>
  </div>
</template>

<style scoped>
.cost-grid { display: grid; grid-template-columns: repeat(2, 1fr); gap: 12px; }
.cost-card {
  background: var(--bg-base); border-radius: 8px; padding: 16px; text-align: center;
}
.cost-icon { font-size: 24px; margin-bottom: 6px; }
.cost-value { font-size: 22px; font-weight: 700; color: var(--primary); }
.cost-label { font-size: 12px; color: var(--text-sub); margin-top: 4px; }
</style>
