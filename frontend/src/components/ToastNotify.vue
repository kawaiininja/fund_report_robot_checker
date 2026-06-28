<script setup lang="ts">
/**
 * 全局 Toast 通知组件
 * 通过 provide/inject 使用，在 App.vue 中挂载
 */
import { ref, provide } from 'vue'

export interface Toast {
  id: number
  type: 'success' | 'error' | 'warning' | 'info'
  message: string
  duration: number
}

const toasts = ref<Toast[]>([])
let toastId = 0

function addToast(type: Toast['type'], message: string, duration = 3000) {
  const id = ++toastId
  toasts.value.push({ id, type, message, duration })
  if (duration > 0) {
    setTimeout(() => removeToast(id), duration)
  }
}

function removeToast(id: number) {
  const idx = toasts.value.findIndex((t) => t.id === id)
  if (idx > -1) toasts.value.splice(idx, 1)
}

function success(message: string) { addToast('success', message) }
function error(message: string) { addToast('error', message, 5000) }
function warning(message: string) { addToast('warning', message) }
function info(message: string) { addToast('info', message) }

provide('toast', { success, error, warning, info })
</script>

<template>
  <slot />
  <div class="toast-container">
    <TransitionGroup name="toast">
      <div
        v-for="toast in toasts"
        :key="toast.id"
        class="toast-item"
        :class="'toast-' + toast.type"
        @click="removeToast(toast.id)"
      >
        <span class="toast-icon">
          {{ toast.type === 'success' ? '✓' : toast.type === 'error' ? '✕' : toast.type === 'warning' ? '⚠' : 'ℹ' }}
        </span>
        <span class="toast-msg">{{ toast.message }}</span>
        <span class="toast-close">✕</span>
      </div>
    </TransitionGroup>
  </div>
</template>

<style scoped>
.toast-container {
  position: fixed;
  top: 70px;
  right: 24px;
  z-index: 2000;
  display: flex;
  flex-direction: column;
  gap: 8px;
  pointer-events: none;
}

.toast-item {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 10px 16px;
  border-radius: 8px;
  background: white;
  box-shadow: 0 8px 24px rgba(0, 0, 0, 0.15);
  font-size: 13px;
  min-width: 280px;
  max-width: 420px;
  pointer-events: auto;
  cursor: pointer;
  border-left: 4px solid transparent;
}

.toast-success { border-left-color: #16A34A; }
.toast-error { border-left-color: #DC2626; }
.toast-warning { border-left-color: #EA580C; }
.toast-info { border-left-color: #3B82F6; }

.toast-icon {
  font-weight: 700;
  font-size: 14px;
  width: 20px;
  text-align: center;
}

.toast-success .toast-icon { color: #16A34A; }
.toast-error .toast-icon { color: #DC2626; }
.toast-warning .toast-icon { color: #EA580C; }
.toast-info .toast-icon { color: #3B82F6; }

.toast-msg {
  flex: 1;
  line-height: 1.5;
}

.toast-close {
  font-size: 12px;
  color: var(--text-sub);
  opacity: 0;
  transition: opacity 0.15s;
}

.toast-item:hover .toast-close {
  opacity: 1;
}

.toast-enter-active {
  transition: all 0.3s ease;
}
.toast-leave-active {
  transition: all 0.2s ease;
}
.toast-enter-from {
  opacity: 0;
  transform: translateX(100%);
}
.toast-leave-to {
  opacity: 0;
  transform: translateX(100%);
}
</style>
