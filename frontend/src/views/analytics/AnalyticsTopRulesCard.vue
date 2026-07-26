<script setup lang="ts">
import type { AnalyticsTopRule } from './useAnalyticsData'

defineProps<{ rules: AnalyticsTopRule[] }>()

function barWidth(hits: number, rules: AnalyticsTopRule[]): string {
  const max = Math.max(...rules.map((r) => r.hits), 1)
  return `${Math.min(100, (hits / max) * 100)}%`
}
</script>

<template>
  <div class="card chart-card auto-height">
    <div class="card-header">
      <span class="card-title">🏆 Top 规则命中排行</span>
    </div>
    <div class="table-container">
      <table class="rules-table">
        <thead>
          <tr><th>排名</th><th>规则编号</th><th>规则名称</th><th>命中次数</th><th>命中柱状</th></tr>
        </thead>
        <tbody>
          <tr v-if="rules.length === 0">
            <td colspan="5" class="empty">暂无数据</td>
          </tr>
          <tr v-for="(rule, i) in rules" :key="rule.id">
            <td><span class="rank-badge" :class="{ top3: i < 3 }">{{ i + 1 }}</span></td>
            <td><span class="tag tag-primary">{{ rule.id }}</span></td>
            <td>{{ rule.name }}</td>
            <td>{{ rule.hits }}</td>
            <td class="bar-cell">
              <div class="mini-bar">
                <div class="mini-bar-fill" :style="{ width: barWidth(rule.hits, rules) }"></div>
              </div>
            </td>
          </tr>
        </tbody>
      </table>
    </div>
  </div>
</template>

<style scoped>
.auto-height { height: auto; margin-top: 16px; }
.rules-table { font-size: 12px; width: 100%; }
.empty { text-align: center; color: var(--text-sub); padding: 20px; }
.rank-badge {
  display: inline-flex; width: 20px; height: 20px; border-radius: 50%;
  align-items: center; justify-content: center; font-size: 11px; font-weight: 600;
  background: var(--bg-base); color: var(--text-sub);
}
.rank-badge.top3 { background: #DBEAFE; color: var(--primary); }
.bar-cell { width: 120px; }
.mini-bar { height: 8px; background: var(--bg-base); border-radius: 4px; overflow: hidden; }
.mini-bar-fill {
  height: 100%; background: linear-gradient(90deg, #6366F1, #A78BFA);
  border-radius: 4px; transition: width 0.3s;
}
</style>
