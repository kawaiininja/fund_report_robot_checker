<script setup lang="ts">
import { ref, nextTick, watch, onMounted, onUnmounted } from 'vue'
import { useAppStore } from '@/stores/app'
import { useAuditStore } from '@/stores/audit'

const appStore = useAppStore()
const auditStore = useAuditStore()
const inputText = ref('')
const chatBody = ref<HTMLElement | null>(null)

const quickChips = [
  '这份报告有什么问题？',
  '净值增长率是否异常？',
  '检查持仓披露合规性',
  '与上期数据对比',
]

// 执行步骤数据
const execSteps = ref([
  { id: 1, label: 'PDF 解析', status: 'done', detail: '提取 18 个章节' },
  { id: 2, label: '结构化提取', status: 'done', detail: '识别 45 个数据项' },
  { id: 3, label: '规则引擎校验', status: 'done', detail: '执行 51 条规则' },
  { id: 4, label: 'LLM 语义校验', status: 'running', detail: '分析中...' },
  { id: 5, label: '生成审核报告', status: 'pending', detail: '' },
])

// 执行步骤卡显示条件：审核中 或 最近有审文对话且包含执行相关内容
const showExecSteps = ref(false)
watch(
  () => auditStore.auditRunning,
  (running) => {
    if (running) {
      showExecSteps.value = true
    }
  },
  { immediate: true },
)

// 当对话中包含"执行步骤"相关关键词时也显示步骤卡
watch(
  () => auditStore.robotMessages.length,
  () => {
    const lastMsg = auditStore.robotMessages[auditStore.robotMessages.length - 1]
    if (lastMsg?.role === 'assistant') {
      const content = lastMsg.content.toLowerCase()
      if (content.includes('正在') || content.includes('执行') || content.includes('分析') || content.includes('校验') || content.includes('审核中')) {
        showExecSteps.value = true
        // 根据消息内容动态调整步骤状态
        if (content.includes('规则') || content.includes('校验完成')) {
          execSteps.value[2].status = 'done'
          execSteps.value[3].status = 'running'
        }
        if (content.includes('语义') || content.includes('分析完成')) {
          execSteps.value[3].status = 'done'
          execSteps.value[4].status = 'running'
        }
        if (content.includes('完成') || content.includes('审核报告已生成')) {
          execSteps.value[4].status = 'done'
          setTimeout(() => { showExecSteps.value = false }, 3000)
        }
      }
    }
  },
)

function sendMessage(text?: string) {
  const msg = text || inputText.value.trim()
  if (!msg) return
  inputText.value = ''
  auditStore.sendRobotChat(msg)
}

// 自动滚动到底部
watch(
  () => auditStore.robotMessages.length,
  () => {
    nextTick(() => {
      if (chatBody.value) {
        chatBody.value.scrollTop = chatBody.value.scrollHeight
      }
    })
  },
)

// 自由拖动悬浮窗逻辑
const panelRef = ref<HTMLElement | null>(null)
const leftStyle = ref<string | null>(null)
const topStyle = ref<string | null>(null)
const isDragging = ref(false)
const hasManuallyDragged = ref(false)

let startX = 0
let startY = 0
let startLeft = 0
let startTop = 0

// 监听圆形悬浮按钮的位置变化，自动跟随定位（在用户手动拖拽对话框之前）
watch(
  () => appStore.robotPosition,
  (pos) => {
    if (pos && !hasManuallyDragged.value) {
      // 保持对话框在按钮正上方，右侧边缘对齐，并保持 10px 间距
      const calculatedLeft = pos.left - 340
      const calculatedTop = pos.top - 590
      
      const viewportWidth = window.innerWidth
      const viewportHeight = window.innerHeight
      const panelWidth = 400
      const panelHeight = 580
      
      let newLeft = Math.max(10, Math.min(calculatedLeft, viewportWidth - panelWidth - 10))
      let newTop = Math.max(10, Math.min(calculatedTop, viewportHeight - panelHeight - 10))
      
      leftStyle.value = `${newLeft}px`
      topStyle.value = `${newTop}px`
    }
  },
  { deep: true, immediate: true }
)

function startDrag(e: MouseEvent) {
  if (e.button !== 0) return
  if ((e.target as HTMLElement).closest('.h-close')) return
  
  hasManuallyDragged.value = true // 标记用户已手动拖拽对话框，不再自动追随圆形按钮
  
  if (panelRef.value && leftStyle.value === null) {
    const rect = panelRef.value.getBoundingClientRect()
    leftStyle.value = `${rect.left}px`
    topStyle.value = `${rect.top}px`
    startLeft = rect.left
    startTop = rect.top
  } else if (leftStyle.value !== null && topStyle.value !== null) {
    startLeft = parseFloat(leftStyle.value)
    startTop = parseFloat(topStyle.value)
  }
  
  isDragging.value = true
  startX = e.clientX
  startY = e.clientY
  
  document.addEventListener('mousemove', handleDrag)
  document.addEventListener('mouseup', stopDrag)
}

function handleDrag(e: MouseEvent) {
  if (!isDragging.value) return
  
  const dx = e.clientX - startX
  const dy = e.clientY - startY
  
  let newLeft = startLeft + dx
  let newTop = startTop + dy
  
  // 边缘检测与安全留白
  const viewportWidth = window.innerWidth
  const viewportHeight = window.innerHeight
  const panelWidth = 400
  
  const minLeft = -panelWidth + 100
  const maxLeft = viewportWidth - 100
  const minTop = 0
  const maxTop = viewportHeight - 40
  
  newLeft = Math.max(minLeft, Math.min(newLeft, maxLeft))
  newTop = Math.max(minTop, Math.min(newTop, maxTop))
  
  leftStyle.value = `${newLeft}px`
  topStyle.value = `${newTop}px`
}

function stopDrag() {
  isDragging.value = false
  document.removeEventListener('mousemove', handleDrag)
  document.removeEventListener('mouseup', stopDrag)
}

function startTouchDrag(e: TouchEvent) {
  if (e.touches.length !== 1) return
  if ((e.target as HTMLElement).closest('.h-close')) return
  
  hasManuallyDragged.value = true // 标记用户已手动拖拽对话框，不再自动追随圆形按钮
  
  if (panelRef.value && leftStyle.value === null) {
    const rect = panelRef.value.getBoundingClientRect()
    leftStyle.value = `${rect.left}px`
    topStyle.value = `${rect.top}px`
    startLeft = rect.left
    startTop = rect.top
  } else if (leftStyle.value !== null && topStyle.value !== null) {
    startLeft = parseFloat(leftStyle.value)
    startTop = parseFloat(topStyle.value)
  }
  
  isDragging.value = true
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
  
  let newLeft = startLeft + dx
  let newTop = startTop + dy
  
  const viewportWidth = window.innerWidth
  const viewportHeight = window.innerHeight
  const panelWidth = 400
  
  const minLeft = -panelWidth + 100
  const maxLeft = viewportWidth - 100
  const minTop = 0
  const maxTop = viewportHeight - 40
  
  newLeft = Math.max(minLeft, Math.min(newLeft, maxLeft))
  newTop = Math.max(minTop, Math.min(newTop, maxTop))
  
  leftStyle.value = `${newLeft}px`
  topStyle.value = `${newTop}px`
}

function stopTouchDrag() {
  isDragging.value = false
  document.removeEventListener('touchmove', handleTouchDrag)
  document.removeEventListener('touchend', stopTouchDrag)
}

function handleResize() {
  if (leftStyle.value !== null && topStyle.value !== null) {
    const leftVal = parseFloat(leftStyle.value)
    const topVal = parseFloat(topStyle.value)
    const viewportWidth = window.innerWidth
    const viewportHeight = window.innerHeight
    const panelWidth = 400
    
    const minLeft = -panelWidth + 100
    const maxLeft = viewportWidth - 100
    const minTop = 0
    const maxTop = viewportHeight - 40
    
    const newLeft = Math.max(minLeft, Math.min(leftVal, maxLeft))
    const newTop = Math.max(minTop, Math.min(topVal, maxTop))
    
    leftStyle.value = `${newLeft}px`
    topStyle.value = `${newTop}px`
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
    ref="panelRef"
    class="robot-chat-panel"
    :class="{ active: appStore.robotChatOpen, dragging: isDragging }"
    :style="{
      left: leftStyle || undefined,
      top: topStyle || undefined,
      bottom: leftStyle ? 'auto' : undefined,
      right: leftStyle ? 'auto' : undefined
    }"
  >
    <div
      class="robot-chat-head"
      @mousedown="startDrag"
      @touchstart="startTouchDrag"
    >
      <div class="h-avatar">🤖</div>
      <div>
        <div class="h-name">审文 · 数字员工</div>
        <div class="h-sub">● 在线 · 随时为你服务</div>
      </div>
      <div class="h-close" @click="appStore.toggleRobotChat">✕</div>
    </div>
    <div class="robot-chat-body" ref="chatBody">
      <div
        v-for="(msg, idx) in auditStore.robotMessages"
        :key="idx"
        class="robot-msg"
        :class="msg.role"
      >
        <div class="m-avatar">{{ msg.role === 'assistant' ? '🤖' : '👤' }}</div>
        <div class="m-bubble" :class="{ thinking: msg.thinking }">{{ msg.content }}</div>
      </div>
      <div v-if="auditStore.robotMessages.length === 0" class="robot-welcome">
        <div class="welcome-avatar">🤖</div>
        <div>你好！我是审文，你的定期报告审核助手。有什么需要我帮忙的吗？</div>
      </div>
      <!-- 执行步骤卡 -->
      <div v-if="showExecSteps" class="robot-exec-mini">
        <div class="exec-title">🤖 审核执行中...</div>
        <div v-for="step in execSteps" :key="step.id" class="exec-step" :class="step.status">
          <span class="exec-indicator">
            <span v-if="step.status === 'done'" class="exec-check">✓</span>
            <span v-else-if="step.status === 'running'" class="exec-spinner"></span>
            <span v-else class="exec-dot"></span>
          </span>
          <span class="exec-label">{{ step.label }}</span>
          <span class="exec-detail">{{ step.detail }}</span>
        </div>
      </div>
    </div>
    <div class="robot-quick-chips">
      <span
        v-for="chip in quickChips"
        :key="chip"
        class="q-chip"
        @click="sendMessage(chip)"
      >
        {{ chip }}
      </span>
    </div>
    <div class="robot-chat-input">
      <input
        v-model="inputText"
        type="text"
        placeholder="输入你的问题..."
        :disabled="auditStore.robotLoading"
        @keyup.enter="sendMessage()"
      />
      <button class="send-btn" @click="sendMessage()" :disabled="auditStore.robotLoading">➤</button>
    </div>
  </div>
</template>

<style scoped>
.robot-chat-panel {
  position: fixed;
  bottom: 100px;
  right: 24px;
  z-index: 950;
  width: 400px;
  height: 580px;
  background: white;
  border-radius: 16px;
  box-shadow: 0 20px 60px rgba(17, 24, 39, 0.25);
  display: none;
  flex-direction: column;
  overflow: hidden;
  border: 1px solid var(--border);
}

.robot-chat-panel.active {
  display: flex;
  animation: panel-in 0.22s ease;
}

@keyframes panel-in {
  from {
    opacity: 0;
    transform: translateY(20px) scale(0.98);
  }
  to {
    opacity: 1;
    transform: translateY(0) scale(1);
  }
}

.robot-chat-panel.dragging {
  user-select: none;
  box-shadow: 0 30px 80px rgba(17, 24, 39, 0.35);
  transition: none !important;
}

.robot-chat-head {
  padding: 14px 16px;
  background: linear-gradient(135deg, #6366F1, #06B6D4);
  color: white;
  display: flex;
  align-items: center;
  gap: 10px;
  cursor: grab;
  user-select: none;
}

.robot-chat-head:active {
  cursor: grabbing;
}

.robot-chat-head .h-avatar {
  width: 36px;
  height: 36px;
  border-radius: 10px;
  background: rgba(255, 255, 255, 0.22);
  display: flex;
  align-items: center;
  justify-content: center;
  font-size: 20px;
}

.robot-chat-head .h-name {
  font-size: 14px;
  font-weight: 600;
}

.robot-chat-head .h-sub {
  font-size: 11px;
  opacity: 0.9;
  margin-top: 2px;
}

.robot-chat-head .h-close {
  margin-left: auto;
  cursor: pointer;
  width: 26px;
  height: 26px;
  border-radius: 50%;
  display: flex;
  align-items: center;
  justify-content: center;
  color: white;
  font-size: 14px;
}

.robot-chat-head .h-close:hover {
  background: rgba(255, 255, 255, 0.22);
}

.robot-chat-body {
  flex: 1;
  overflow-y: auto;
  padding: 16px;
  background: #F9FAFB;
}

.robot-welcome {
  text-align: center;
  padding: 40px 20px;
  color: var(--text-sub);
}

.welcome-avatar {
  font-size: 40px;
  margin-bottom: 12px;
}

.robot-msg {
  display: flex;
  gap: 8px;
  margin-bottom: 12px;
  max-width: 88%;
}

.robot-msg.user {
  margin-left: auto;
  flex-direction: row-reverse;
}

.robot-msg .m-avatar {
  width: 28px;
  height: 28px;
  border-radius: 8px;
  flex-shrink: 0;
  display: flex;
  align-items: center;
  justify-content: center;
  font-size: 14px;
}

.robot-msg.assistant .m-avatar {
  background: linear-gradient(135deg, #A78BFA, #6366F1);
  color: white;
}

.robot-msg.user .m-avatar {
  background: var(--primary);
  color: white;
}

.robot-msg .m-bubble {
  padding: 9px 13px;
  border-radius: 10px;
  font-size: 13px;
  line-height: 1.7;
  box-shadow: 0 1px 2px rgba(0, 0, 0, 0.05);
}

.robot-msg .m-bubble.thinking {
  background: #F3F4F6;
  color: var(--text-sub);
  font-style: italic;
  font-size: 12px;
}

.robot-msg.assistant .m-bubble {
  background: white;
  border-top-left-radius: 2px;
}

.robot-msg.user .m-bubble {
  background: var(--primary);
  color: white;
  border-top-right-radius: 2px;
}

.robot-quick-chips {
  display: flex;
  gap: 6px;
  flex-wrap: wrap;
  padding: 0 14px 10px;
  background: #F9FAFB;
}

.robot-quick-chips .q-chip {
  padding: 4px 10px;
  border-radius: 12px;
  background: white;
  border: 1px solid var(--border);
  font-size: 12px;
  color: var(--text-sub);
  cursor: pointer;
  transition: all 0.2s;
}

.robot-quick-chips .q-chip:hover {
  border-color: var(--robot);
  color: var(--robot);
  background: var(--robot-light);
}

.robot-chat-input {
  padding: 10px 12px;
  border-top: 1px solid var(--border);
  background: white;
  display: flex;
  gap: 8px;
  align-items: center;
}

.robot-chat-input input {
  flex: 1;
  border: 1px solid var(--border);
  border-radius: 16px;
  padding: 8px 14px;
  font-size: 13px;
  outline: none;
  font-family: inherit;
}

.robot-chat-input input:focus {
  border-color: var(--robot);
}

.robot-chat-input input:disabled {
  background: #F9FAFB;
}

.robot-chat-input .send-btn {
  width: 34px;
  height: 34px;
  border-radius: 50%;
  background: linear-gradient(135deg, #6366F1, #06B6D4);
  color: white;
  display: flex;
  align-items: center;
  justify-content: center;
  cursor: pointer;
  border: none;
  font-size: 16px;
}

.robot-chat-input .send-btn:disabled {
  opacity: 0.5;
  cursor: not-allowed;
}

/* 执行步骤卡 */
.robot-exec-mini {
  background: white;
  border: 1px solid #C7D2FE;
  border-radius: 10px;
  padding: 10px 12px;
  margin: 8px 0;
}

.exec-title {
  font-size: 12px;
  font-weight: 600;
  color: var(--robot);
  margin-bottom: 8px;
}

.exec-step {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 4px 0;
  font-size: 12px;
}

.exec-step.done {
  color: var(--success);
}

.exec-step.running {
  color: var(--primary);
  font-weight: 500;
}

.exec-step.pending {
  color: var(--text-sub);
  opacity: 0.5;
}

.exec-indicator {
  width: 18px;
  height: 18px;
  display: flex;
  align-items: center;
  justify-content: center;
}

.exec-check {
  width: 16px;
  height: 16px;
  border-radius: 50%;
  background: var(--success);
  color: white;
  font-size: 10px;
  display: flex;
  align-items: center;
  justify-content: center;
}

.exec-spinner {
  width: 14px;
  height: 14px;
  border: 2px solid #C7D2FE;
  border-top-color: var(--primary);
  border-radius: 50%;
  animation: spin 0.8s linear infinite;
}

@keyframes spin {
  to { transform: rotate(360deg); }
}

.exec-dot {
  width: 8px;
  height: 8px;
  border-radius: 50%;
  background: var(--border);
}

.exec-label {
  min-width: 80px;
}

.exec-detail {
  color: var(--text-sub);
  font-size: 11px;
}
</style>
