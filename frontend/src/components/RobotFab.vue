<script setup lang="ts">
import { ref, onMounted, onUnmounted } from 'vue'
import { useAppStore } from '@/stores/app'

const appStore = useAppStore()

const fabRef = ref<HTMLElement | null>(null)
const leftStyle = ref<string | null>(null)
const topStyle = ref<string | null>(null)
const isDragging = ref(false)

let startX = 0
let startY = 0
let startLeft = 0
let startTop = 0
const dragThreshold = 5
let hasMoved = false

// 同步位置到 appStore
function setPosition(left: number, top: number) {
  leftStyle.value = `${left}px`
  topStyle.value = `${top}px`
  appStore.updateRobotPosition(left, top)
}

function startDrag(e: MouseEvent) {
  if (e.button !== 0) return
  
  if (fabRef.value && leftStyle.value === null) {
    const rect = fabRef.value.getBoundingClientRect()
    setPosition(rect.left, rect.top)
    startLeft = rect.left
    startTop = rect.top
  } else if (leftStyle.value !== null && topStyle.value !== null) {
    startLeft = parseFloat(leftStyle.value)
    startTop = parseFloat(topStyle.value)
  }
  
  isDragging.value = true
  hasMoved = false
  startX = e.clientX
  startY = e.clientY
  
  document.addEventListener('mousemove', handleDrag)
  document.addEventListener('mouseup', stopDrag)
}

function handleDrag(e: MouseEvent) {
  if (!isDragging.value) return
  
  const dx = e.clientX - startX
  const dy = e.clientY - startY
  
  if (Math.abs(dx) > dragThreshold || Math.abs(dy) > dragThreshold) {
    hasMoved = true
  }
  
  let newLeft = startLeft + dx
  let newTop = startTop + dy
  
  // 边缘限制
  const viewportWidth = window.innerWidth
  const viewportHeight = window.innerHeight
  const fabSize = 60
  
  newLeft = Math.max(0, Math.min(newLeft, viewportWidth - fabSize))
  newTop = Math.max(0, Math.min(newTop, viewportHeight - fabSize))
  
  setPosition(newLeft, newTop)
}

function stopDrag(_e: MouseEvent) {
  isDragging.value = false
  document.removeEventListener('mousemove', handleDrag)
  document.removeEventListener('mouseup', stopDrag)
  
  if (!hasMoved) {
    appStore.toggleRobotChat()
  }
}

function startTouchDrag(e: TouchEvent) {
  if (e.touches.length !== 1) return
  
  if (fabRef.value && leftStyle.value === null) {
    const rect = fabRef.value.getBoundingClientRect()
    setPosition(rect.left, rect.top)
    startLeft = rect.left
    startTop = rect.top
  } else if (leftStyle.value !== null && topStyle.value !== null) {
    startLeft = parseFloat(leftStyle.value)
    startTop = parseFloat(topStyle.value)
  }
  
  isDragging.value = true
  hasMoved = false
  const touch = e.touches[0]
  startX = touch.clientX
  startY = touch.clientY
  
  document.addEventListener('touchmove', handleTouchDrag, { passive: false })
  document.addEventListener('touchend', stopTouchDrag)
}

function handleTouchDrag(e: TouchEvent) {
  if (!isDragging.value) return
  e.preventDefault()
  
  const touch = e.touches[0]
  const dx = touch.clientX - startX
  const dy = touch.clientY - startY
  
  if (Math.abs(dx) > dragThreshold || Math.abs(dy) > dragThreshold) {
    hasMoved = true
  }
  
  let newLeft = startLeft + dx
  let newTop = startTop + dy
  
  const viewportWidth = window.innerWidth
  const viewportHeight = window.innerHeight
  const fabSize = 60
  
  newLeft = Math.max(0, Math.min(newLeft, viewportWidth - fabSize))
  newTop = Math.max(0, Math.min(newTop, viewportHeight - fabSize))
  
  setPosition(newLeft, newTop)
}

function stopTouchDrag(_e: TouchEvent) {
  isDragging.value = false
  document.removeEventListener('touchmove', handleTouchDrag)
  document.removeEventListener('touchend', stopTouchDrag)
  
  if (!hasMoved) {
    appStore.toggleRobotChat()
  }
}

function handleResize() {
  if (leftStyle.value !== null && topStyle.value !== null) {
    const leftVal = parseFloat(leftStyle.value)
    const topVal = parseFloat(topStyle.value)
    const viewportWidth = window.innerWidth
    const viewportHeight = window.innerHeight
    const fabSize = 60
    
    const newLeft = Math.max(0, Math.min(leftVal, viewportWidth - fabSize))
    const newTop = Math.max(0, Math.min(topVal, viewportHeight - fabSize))
    
    setPosition(newLeft, newTop)
  }
}

onMounted(() => {
  window.addEventListener('resize', handleResize)
})

onUnmounted(() => {
  window.removeEventListener('resize', handleResize)
})
</script>

<template>
  <div
    ref="fabRef"
    class="robot-fab"
    :class="{ dragging: isDragging }"
    :style="{
      left: leftStyle || undefined,
      top: topStyle || undefined,
      bottom: leftStyle ? 'auto' : undefined,
      right: leftStyle ? 'auto' : undefined
    }"
    @mousedown="startDrag"
    @touchstart="startTouchDrag"
  >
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
  cursor: grab;
  user-select: none;
  transition: transform 0.2s, box-shadow 0.2s;
  animation: robot-breath 3s ease-in-out infinite;
}

.robot-fab:active {
  cursor: grabbing;
}

.robot-fab.dragging {
  box-shadow: 0 16px 36px rgba(99, 102, 241, 0.6);
  animation: none;
}

.robot-fab:hover:not(.dragging) {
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
