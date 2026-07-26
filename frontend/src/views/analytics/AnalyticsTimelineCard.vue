<script setup lang="ts">
import { computed, ref } from 'vue'
import type { GrowthTimelineEvent } from '@/api/analytics'

const props = defineProps<{ events: GrowthTimelineEvent[] }>()
const expanded = ref(false)

const visible = computed(() => (expanded.value ? props.events : props.events.slice(0, 5)))
const hasMore = computed(() => props.events.length > 5)
</script>

<template>
  <div class="card">
    <div class="card-header">
      <span class="card-title">📅 审文成长时间线</span>
      <span class="timeline-subtitle">系统动态 · 里程碑</span>
    </div>
    <div class="chart-body">
      <div class="timeline">
        <div v-for="(item, i) in visible" :key="i" class="timeline-item">
          <div class="timeline-dot" :class="item.type === 'update' ? 'timeline-dot-update' : ''"></div>
          <div class="timeline-content">
            <div class="timeline-date">{{ item.date }}</div>
            <div class="timeline-event">
              <span v-if="item.type === 'update'" class="timeline-type-tag">动态</span>
              <span v-else class="timeline-type-tag timeline-type-milestone">里程碑</span>
              {{ item.event }}
            </div>
          </div>
        </div>
      </div>
      <div v-if="hasMore" class="timeline-more">
        <button class="btn btn-sm" @click="expanded = !expanded">
          {{ expanded ? '收起 ↑' : '更多 ↓' }}
        </button>
      </div>
    </div>
  </div>
</template>

<style scoped>
.timeline-subtitle { font-size: 11px; color: var(--text-sub); font-weight: 400; }
.timeline { position: relative; padding-left: 20px; }
.timeline::before {
  content: ''; position: absolute; left: 6px; top: 0; bottom: 0; width: 2px; background: var(--border);
}
.timeline-item { position: relative; padding-bottom: 16px; padding-left: 16px; }
.timeline-dot {
  position: absolute; left: -18px; top: 4px; width: 10px; height: 10px; border-radius: 50%;
  background: #6366F1; border: 2px solid white; box-shadow: 0 0 0 2px #C7D2FE;
}
.timeline-dot-update { background: #10B981; box-shadow: 0 0 0 2px #A7F3D0; }
.timeline-date { font-size: 12px; font-weight: 600; color: var(--primary); margin-bottom: 2px; }
.timeline-event { font-size: 13px; color: var(--text-main); }
.timeline-type-tag {
  display: inline-block; font-size: 10px; font-weight: 500; padding: 0 5px; border-radius: 3px;
  margin-right: 4px; vertical-align: middle; background: #ECFDF5; color: #059669;
}
.timeline-type-milestone { background: #EEF2FF; color: #6366F1; }
.timeline-more {
  display: flex; justify-content: center; margin-top: 12px; padding-top: 8px; border-top: 1px solid var(--border);
}
</style>
