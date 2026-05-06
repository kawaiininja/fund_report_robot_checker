<script setup lang="ts">
import { useAppStore } from '@/stores/app'

const appStore = useAppStore()
</script>

<template>
  <div class="robot-fab" @click="appStore.toggleRobotChat">
    🤖
    <span class="fab-dot"></span>
    <span class="robot-fab-label">和审文对话</span>
  </div>
</template>

<style scoped>
.robot-fab {
  position: fixed;
  bottom: 24px;
  right: 24px;
  z-index: 900;
  width: 60px;
  height: 60px;
  border-radius: 50%;
  background: linear-gradient(135deg, #A78BFA, #6366F1);
  box-shadow: 0 8px 24px rgba(99, 102, 241, 0.45);
  display: flex;
  align-items: center;
  justify-content: center;
  font-size: 30px;
  color: white;
  cursor: pointer;
  transition: all 0.2s;
  animation: robot-breath 3s ease-in-out infinite;
}

.robot-fab:hover {
  transform: scale(1.08);
}

.robot-fab .fab-dot {
  position: absolute;
  top: 4px;
  right: 4px;
  width: 14px;
  height: 14px;
  border-radius: 50%;
  background: #10B981;
  border: 2px solid white;
}

.robot-fab-label {
  position: absolute;
  right: 74px;
  top: 50%;
  transform: translateY(-50%);
  background: rgba(17, 24, 39, 0.9);
  color: white;
  padding: 6px 12px;
  border-radius: 8px;
  font-size: 12px;
  white-space: nowrap;
  opacity: 0;
  transition: all 0.2s;
  pointer-events: none;
}

.robot-fab:hover .robot-fab-label {
  opacity: 1;
  right: 82px;
}

@keyframes robot-breath {
  0%, 100% {
    box-shadow: 0 0 0 2px rgba(255, 255, 255, 0.18), 0 0 14px rgba(167, 139, 250, 0.55);
  }
  50% {
    box-shadow: 0 0 0 3px rgba(255, 255, 255, 0.24), 0 0 22px rgba(167, 139, 250, 0.9);
  }
}
</style>
