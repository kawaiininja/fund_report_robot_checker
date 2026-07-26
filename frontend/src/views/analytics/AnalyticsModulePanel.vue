<script setup lang="ts">
import type { AnalyticsModuleKey, AnalyticsModuleMeta } from './constants'

defineProps<{
  modules: AnalyticsModuleMeta[]
  hiddenKeys: string[]
}>()

defineEmits<{
  toggle: [key: AnalyticsModuleKey]
  close: []
}>()
</script>

<template>
  <div class="module-panel">
    <div class="panel-header">
      <span>模块显示</span>
      <button class="btn btn-sm" @click="$emit('close')">关闭</button>
    </div>
    <p class="hint">停用由管理员在「页面配置」控制；此处仅个人隐藏（至少保留一个）。</p>
    <label v-for="m in modules" :key="m.key" class="mod-row">
      <input
        type="checkbox"
        :checked="!hiddenKeys.includes(m.key)"
        @change="$emit('toggle', m.key)"
      />
      <span class="mod-icon">{{ m.icon }}</span>
      <span>{{ m.label }}</span>
    </label>
  </div>
</template>

<style scoped>
.module-panel {
  position: absolute; right: 0; top: 40px; z-index: 20; width: 260px;
  background: white; border: 1px solid var(--border); border-radius: 8px;
  box-shadow: 0 8px 24px rgba(15, 23, 42, 0.12); padding: 12px;
}
.panel-header {
  display: flex; justify-content: space-between; align-items: center;
  font-weight: 600; font-size: 13px; margin-bottom: 8px;
}
.hint { font-size: 11px; color: var(--text-sub); margin: 0 0 10px; line-height: 1.4; }
.mod-row {
  display: flex; align-items: center; gap: 8px; font-size: 13px;
  padding: 6px 0; cursor: pointer;
}
.mod-icon { width: 18px; text-align: center; }
</style>
