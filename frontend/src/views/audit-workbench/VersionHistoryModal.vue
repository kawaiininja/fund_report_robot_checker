<script setup lang="ts">
/**
 * 历史版本弹窗
 */
defineProps<{
  visible: boolean
  versionHistory: any[]
}>()

const emit = defineEmits<{
  close: []
}>()
</script>

<template>
  <div v-if="visible" class="modal-overlay active" @click.self="emit('close')">
    <div class="modal" style="width: 480px;">
      <div class="modal-header">📜 历史版本</div>
      <div class="modal-body">
        <div class="version-history-list">
          <div v-for="v in versionHistory" :key="v.version" class="vh-item" :class="{ 'vh-current': v.current }">
            <div class="vh-left">
              <span class="vh-dot" :class="v.current ? 'vh-dot-current' : (v.status === '已替换' ? 'vh-dot-replaced' : 'vh-dot-pending')"></span>
              <span v-if="!v.current" class="vh-line"></span>
            </div>
            <div class="vh-right">
              <div class="vh-version">
                <span class="tag" :class="v.version === '初稿' ? 'tag-info' : v.version === '修改稿' ? 'tag-warning' : 'tag-success'">{{ v.version }}</span>
                <span v-if="v.current" class="tag tag-primary" style="margin-left: 4px;">当前</span>
              </div>
              <div class="vh-meta">{{ v.date }} · {{ v.status }}</div>
            </div>
          </div>
        </div>
      </div>
      <div class="modal-footer">
        <button class="btn" @click="emit('close')">关闭</button>
      </div>
    </div>
  </div>
</template>

<style scoped>
.modal-overlay {
  position: fixed;
  inset: 0;
  background: rgba(0, 0, 0, 0.4);
  display: flex;
  align-items: center;
  justify-content: center;
  z-index: 1000;
}

.modal {
  background: white;
  border-radius: 12px;
  max-height: 85vh;
  display: flex;
  flex-direction: column;
  box-shadow: 0 20px 60px rgba(0, 0, 0, 0.15);
}

.modal-header {
  padding: 16px 20px;
  font-size: 16px;
  font-weight: 700;
  border-bottom: 1px solid var(--border);
}

.modal-body {
  padding: 20px;
  overflow-y: auto;
}

.modal-footer {
  padding: 12px 20px;
  border-top: 1px solid var(--border);
  display: flex;
  justify-content: flex-end;
  gap: 8px;
}

.version-history-list {
  padding: 4px 0;
}

.vh-item {
  display: flex;
  gap: 12px;
  padding: 8px 0;
}

.vh-left {
  display: flex;
  flex-direction: column;
  align-items: center;
  width: 20px;
  flex-shrink: 0;
}

.vh-dot {
  width: 12px;
  height: 12px;
  border-radius: 50%;
  flex-shrink: 0;
}

.vh-dot-current {
  background: var(--primary);
}

.vh-dot-replaced {
  background: var(--text-sub);
}

.vh-dot-pending {
  background: var(--warning);
}

.vh-line {
  width: 2px;
  flex: 1;
  background: var(--border);
  margin-top: 4px;
}

.vh-right {
  flex: 1;
}

.vh-version {
  display: flex;
  align-items: center;
  gap: 4px;
  margin-bottom: 2px;
}

.vh-meta {
  font-size: 12px;
  color: var(--text-sub);
}

.vh-item.vh-current {
  background: #EFF6FF;
  border-radius: 6px;
  padding: 8px 12px;
  margin: 0 -12px;
}
</style>
