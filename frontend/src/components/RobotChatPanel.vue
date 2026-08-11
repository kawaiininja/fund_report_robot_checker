<script setup lang="ts">
import { ref, computed, nextTick, watch, onMounted, onUnmounted } from 'vue'
import { marked } from 'marked'
import DOMPurify from 'dompurify'
import { useAppStore } from '@/stores/app'
import { useAuditStore } from '@/stores/audit'
import { proposeFromChat } from '@/api/memory'
import { DAILY_BRIEF_PROMPT } from '@/views/analytics/formatDailyBrief'
import { EXTRACT_LOG_PROMPT } from '@/views/audit-workbench/formatExtractLog'

const appStore = useAppStore()
const auditStore = useAuditStore()
const inputText = ref('')
const chatBody = ref<HTMLElement | null>(null)
const showHistory = ref(false)
const pendingDeleteId = ref<string | null>(null)
const deletingSessionId = ref<string | null>(null)
const historyError = ref('')
const sessionsLoading = ref(false)
const collapsedDates = ref<Set<string>>(new Set())

const memoryProposing = ref(false)
const memoryHint = ref('')

async function proposeMemory() {
  const sid = auditStore.robotSessionId
  if (!sid || memoryProposing.value) return
  memoryProposing.value = true
  try {
    const res = await proposeFromChat(sid)
    memoryHint.value = res.proposed
      ? '已提炼为待确认记忆，请到能力中心「我的记忆」确认'
      : '本次对话没有可沉淀的经验'
  } catch (e: any) {
    memoryHint.value = e?.response?.status === 409
      ? '正在提炼中，请稍候'
      : (e?.response?.data?.detail || '提炼失败，请重试')
  } finally {
    memoryProposing.value = false
  }
}

// ---- 日期分组 ----

function formatDateKey(iso: string | null): string {
  if (!iso) return 'unknown'
  const d = new Date(iso)
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`
}

function formatDateLabel(dateKey: string): string {
  if (dateKey === 'unknown') return '未知日期'
  const [y, m, d] = dateKey.split('-').map(Number)
  const today = new Date()
  const todayKey = `${today.getFullYear()}-${String(today.getMonth() + 1).padStart(2, '0')}-${String(today.getDate()).padStart(2, '0')}`
  if (dateKey === todayKey) return '今天'
  const yesterday = new Date(today)
  yesterday.setDate(yesterday.getDate() - 1)
  const yesterdayKey = `${yesterday.getFullYear()}-${String(yesterday.getMonth() + 1).padStart(2, '0')}-${String(yesterday.getDate()).padStart(2, '0')}`
  if (dateKey === yesterdayKey) return '昨天'
  if (y === today.getFullYear()) return `${m}月${d}日`
  return `${y}年${m}月${d}日`
}

const groupedSessions = computed(() => {
  const sessions = [...auditStore.robotSessions].sort((a, b) => {
    const at = a.last_active_at ? new Date(a.last_active_at).getTime() : 0
    const bt = b.last_active_at ? new Date(b.last_active_at).getTime() : 0
    return bt - at
  })
  const map = new Map<string, typeof sessions>()
  for (const s of sessions) {
    const key = formatDateKey(s.last_active_at)
    if (!map.has(key)) map.set(key, [])
    map.get(key)!.push(s)
  }
  const groups = Array.from(map.entries()).map(([dateKey, sessions]) => ({
    dateKey,
    dateLabel: formatDateLabel(dateKey),
    sessions,
  }))
  groups.sort((a, b) => b.dateKey.localeCompare(a.dateKey))
  return groups
})

function initCollapsedGroups() {
  const groups = groupedSessions.value
  collapsedDates.value = new Set(groups.slice(1).map((g) => g.dateKey))
}

function toggleGroup(dateKey: string) {
  const next = new Set(collapsedDates.value)
  if (next.has(dateKey)) {
    next.delete(dateKey)
  } else {
    next.add(dateKey)
  }
  collapsedDates.value = next
}

async function toggleHistory() {
  showHistory.value = !showHistory.value
  pendingDeleteId.value = null
  historyError.value = ''
  if (showHistory.value) {
    sessionsLoading.value = true
    try {
      await auditStore.loadRobotSessions()
      initCollapsedGroups()
    } catch (e: any) {
      historyError.value = e?.response?.data?.detail || e?.message || '加载历史会话失败'
    } finally {
      sessionsLoading.value = false
    }
  }
}

async function pickSession(sessionId: string) {
  if (pendingDeleteId.value === sessionId) return
  await auditStore.switchRobotSession(sessionId)
  showHistory.value = false
  pendingDeleteId.value = null
}

async function removeSession(sessionId: string) {
  historyError.value = ''
  if (pendingDeleteId.value !== sessionId) {
    pendingDeleteId.value = sessionId
    return
  }
  deletingSessionId.value = sessionId
  try {
    await auditStore.deleteRobotSession(sessionId)
    pendingDeleteId.value = null
  } catch (e: any) {
    historyError.value = e?.response?.data?.detail || e?.message || '删除失败'
  } finally {
    deletingSessionId.value = null
  }
}

function cancelPendingDelete() {
  pendingDeleteId.value = null
}

function formatSessionTime(iso: string | null): string {
  if (!iso) return ''
  const d = new Date(iso)
  const mm = String(d.getMonth() + 1).padStart(2, '0')
  const dd = String(d.getDate()).padStart(2, '0')
  const hh = String(d.getHours()).padStart(2, '0')
  const mi = String(d.getMinutes()).padStart(2, '0')
  return `${mm}-${dd} ${hh}:${mi}`
}

marked.setOptions({ breaks: true, gfm: true })

// 助手消息的 markdown 渲染（LLM 输出不可信，经 DOMPurify 消毒）
function renderMarkdown(content: string): string {
  return DOMPurify.sanitize(marked.parse(content, { async: false }))
}

// 通道 L 运行状态标签（内联状态条）
function channelLStatusText(status: string): string {
  const labels: Record<string, string> = {
    running: '运行中',
    succeeded: '已完成',
    partial: '部分完成',
    failed: '失败',
    cancelled: '已取消',
  }
  return labels[status] || status
}

const quickChips = [
  '这份报告有什么问题？',
  '最近审核质量怎么样？',
  '用通道 L 复核一下',
  EXTRACT_LOG_PROMPT,
  DAILY_BRIEF_PROMPT,
]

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
  if ((e.target as HTMLElement).closest('.h-actions')) return
  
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
  if ((e.target as HTMLElement).closest('.h-actions')) return
  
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
  auditStore.restoreRobotChat()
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
      <div class="h-actions">
        <div class="h-btn" title="历史会话" @click="toggleHistory">🕐</div>
        <div class="h-btn mem-propose-btn" title="提炼为记忆" @click="proposeMemory">🧠</div>
        <div class="h-btn" title="新对话" @click="auditStore.newRobotChat">✚</div>
        <div class="h-btn h-close" title="关闭" @click="appStore.toggleRobotChat">✕</div>
      </div>
    </div>
    <div v-if="auditStore.robotPanelIssueId" class="triage-context">
      <span class="triage-label">正在排查：{{ auditStore.robotPanelIssueTitle || '未命名问题' }}</span>
      <span class="triage-clear" title="清除排查绑定" @click="auditStore.setRobotPanelIssueId(null)">✕</span>
    </div>
    <div v-if="memoryHint" class="memory-hint" @click="memoryHint = ''">{{ memoryHint }} ✕</div>
    <div class="robot-chat-body" ref="chatBody">
      <template v-for="(msg, idx) in auditStore.robotMessages" :key="idx">
        <div v-if="msg.role === 'system'" class="robot-sysnote">{{ msg.content }}</div>
        <div v-else class="robot-msg" :class="msg.role">
          <div class="m-avatar">{{ msg.role === 'assistant' ? '🤖' : '👤' }}</div>
          <div
            v-if="msg.role === 'assistant' && !msg.thinking"
            class="m-bubble markdown-body"
            v-html="renderMarkdown(msg.content)"
          ></div>
          <div v-else class="m-bubble" :class="{ thinking: msg.thinking }">{{ msg.content }}</div>
        </div>
      </template>
      <div
        v-if="auditStore.robotChannelL"
        class="channel-l-status"
        :class="`st-${auditStore.robotChannelL.status}`"
        role="status"
        aria-live="polite"
      >
        <span class="cls-dot" aria-hidden="true"></span>
        <span class="cls-text">
          通道 L · {{ channelLStatusText(auditStore.robotChannelL.status) }}
          <template v-if="auditStore.robotChannelL.total > 0">
            {{ auditStore.robotChannelL.done }}/{{ auditStore.robotChannelL.total }}
          </template>
          {{ auditStore.robotChannelL.message }}
        </span>
      </div>
      <div v-if="auditStore.robotMessages.length === 0" class="robot-welcome">
        <div class="welcome-avatar">🤖</div>
        <div>你好！我是审文，你的定期报告审核助手。</div>
        <div class="welcome-hint">
          主审核请在审核工作台上传报告或由流水线自动执行——我不是一键全量审核。
          可问我：报告问题统计、审核简报、勾稽排查、按需通道 L（需启动 worker）。
        </div>
      </div>
    </div>
    <transition name="drawer">
      <div v-if="showHistory" class="history-drawer" @click="cancelPendingDelete">
        <div class="d-head">
          <span>历史会话</span>
          <span class="d-close" @click.stop="showHistory = false">✕</span>
        </div>
        <div v-if="historyError" class="d-error">{{ historyError }}</div>
        <div class="d-list">
          <div v-if="sessionsLoading" class="d-loading">
            <div class="d-loading-spinner"></div>
            <span>加载中...</span>
          </div>
          <div v-else-if="groupedSessions.length === 0" class="d-empty">暂无历史会话</div>
          <template v-else>
            <div
              v-for="group in groupedSessions"
              :key="group.dateKey"
              class="d-group"
            >
              <div
                class="d-group-head"
                role="button"
                tabindex="0"
                :aria-expanded="!collapsedDates.has(group.dateKey)"
                :aria-label="`${group.dateLabel} 分组，${group.sessions.length} 个会话`"
                @click.stop="toggleGroup(group.dateKey)"
                @keydown.enter.stop="toggleGroup(group.dateKey)"
                @keydown.space.prevent.stop="toggleGroup(group.dateKey)"
              >
                <svg
                  class="d-group-arrow"
                  :class="{ collapsed: collapsedDates.has(group.dateKey) }"
                  viewBox="0 0 24 24"
                  width="12"
                  height="12"
                  aria-hidden="true"
                >
                  <path d="M9 6l6 6-6 6" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round"></path>
                </svg>
                <span class="d-group-label">{{ group.dateLabel }}</span>
                <span class="d-group-count">{{ group.sessions.length }}</span>
              </div>
              <div v-show="!collapsedDates.has(group.dateKey)" class="d-group-body">
                <div
                  v-for="s in group.sessions"
                  :key="s.session_id"
                  class="d-item"
                  :class="{ current: s.session_id === auditStore.robotSessionId }"
                  @click.stop="pickSession(s.session_id)"
                >
                  <div class="d-item-main">
                    <div class="d-title">{{ s.title }}</div>
                    <div class="d-meta">{{ formatSessionTime(s.last_active_at) }} · {{ s.message_count }}条</div>
                  </div>
                  <button
                    type="button"
                    class="d-del"
                    :class="{ confirm: pendingDeleteId === s.session_id }"
                    :disabled="deletingSessionId === s.session_id"
                    :title="pendingDeleteId === s.session_id ? '再次点击确认删除' : '删除会话'"
                    :aria-label="pendingDeleteId === s.session_id ? '再次点击确认删除' : '删除会话'"
                    @click.stop="removeSession(s.session_id)"
                  >
                    <svg
                      v-if="deletingSessionId !== s.session_id && pendingDeleteId !== s.session_id"
                      class="d-del-icon"
                      xmlns="http://www.w3.org/2000/svg"
                      width="14"
                      height="14"
                      viewBox="0 0 24 24"
                      fill="none"
                      stroke="currentColor"
                      stroke-width="2"
                      stroke-linecap="round"
                      stroke-linejoin="round"
                      aria-hidden="true"
                    >
                      <polyline points="3 6 5 6 21 6"></polyline>
                      <path d="M19 6l-1 14a2 2 0 0 1-2 2H8a2 2 0 0 1-2-2L5 6"></path>
                      <path d="M10 11v6"></path>
                      <path d="M14 11v6"></path>
                      <path d="M9 6V4a1 1 0 0 1 1-1h4a1 1 0 0 1 1 1v2"></path>
                    </svg>
                    <span v-else>{{
                      deletingSessionId === s.session_id ? '删除中' : '确认?'
                    }}</span>
                  </button>
                </div>
              </div>
            </div>
          </template>
        </div>
      </div>
    </transition>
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
        :placeholder="auditStore.robotLoading ? '正在回答...' : '输入你的问题...'"
        :disabled="auditStore.robotLoading"
        @keyup.enter="sendMessage()"
      />
      <button
        v-if="auditStore.robotLoading"
        class="stop-btn"
        title="中止对话"
        @click="auditStore.stopRobotChat"
      >■</button>
      <button v-else class="send-btn" @click="sendMessage()">➤</button>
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

.robot-chat-head .h-actions {
  margin-left: auto;
  display: flex;
  gap: 6px;
  align-items: center;
}

.robot-chat-head .h-btn {
  cursor: pointer;
  width: 26px;
  height: 26px;
  border-radius: 50%;
  display: flex;
  align-items: center;
  justify-content: center;
  color: white;
  font-size: 13px;
}

.robot-chat-head .h-btn:hover {
  background: rgba(255, 255, 255, 0.22);
}

.robot-sysnote {
  text-align: center;
  font-size: 12px;
  color: var(--text-sub);
  margin: 8px 0;
}

.history-drawer {
  position: absolute;
  top: 0;
  right: 0;
  bottom: 0;
  width: 78%;
  background: white;
  border-left: 1px solid var(--border);
  box-shadow: -8px 0 24px rgba(17, 24, 39, 0.12);
  display: flex;
  flex-direction: column;
  z-index: 5;
}

.drawer-enter-active,
.drawer-leave-active {
  transition: transform 0.2s ease, opacity 0.2s ease;
}

.drawer-enter-from,
.drawer-leave-to {
  transform: translateX(100%);
  opacity: 0;
}

.history-drawer .d-head {
  padding: 14px 16px;
  font-size: 14px;
  font-weight: 600;
  border-bottom: 1px solid var(--border);
  display: flex;
  justify-content: space-between;
  align-items: center;
}

.history-drawer .d-close {
  cursor: pointer;
  color: var(--text-sub);
  font-size: 13px;
}

.history-drawer .d-list {
  flex: 1;
  overflow-y: auto;
}

.history-drawer .d-item {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 12px 16px;
  border-bottom: 1px solid var(--border);
  cursor: pointer;
}

.history-drawer .d-item:hover {
  background: #F9FAFB;
}

.history-drawer .d-item.current {
  background: var(--robot-light, #EEF2FF);
  border-left: 3px solid var(--robot, #6366F1);
}

.history-drawer .d-item-main {
  flex: 1;
  min-width: 0;
}

.history-drawer .d-title {
  font-size: 13px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.history-drawer .d-meta {
  font-size: 11px;
  color: var(--text-sub);
  margin-top: 4px;
}

.history-drawer .d-del {
  flex-shrink: 0;
  border: 1px solid var(--border);
  background: #fff;
  color: var(--text-sub);
  font-size: 12px;
  padding: 4px 8px;
  border-radius: 4px;
  cursor: pointer;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-width: 36px;
  transition: all 0.2s ease;
}

.history-drawer .d-del .d-del-icon {
  display: block;
  flex-shrink: 0;
}

.history-drawer .d-del:hover {
  background: #FEE2E2;
  border-color: #FECACA;
  color: #DC2626;
}

.history-drawer .d-del.confirm {
  background: #DC2626;
  border-color: #DC2626;
  color: #fff;
}

.history-drawer .d-del:disabled {
  opacity: 0.6;
  cursor: wait;
}

.history-drawer .d-error {
  padding: 8px 16px;
  font-size: 12px;
  color: #DC2626;
  background: #FEF2F2;
  border-bottom: 1px solid #FECACA;
}

.history-drawer .d-empty {
  padding: 40px 16px;
  text-align: center;
  color: var(--text-sub);
  font-size: 13px;
}

/* 加载态 */
.history-drawer .d-loading {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 8px;
  padding: 40px 16px;
  color: var(--text-sub);
  font-size: 13px;
}

.history-drawer .d-loading-spinner {
  width: 16px;
  height: 16px;
  border: 2px solid var(--border);
  border-top-color: var(--robot, #6366F1);
  border-radius: 50%;
  animation: d-spin 0.6s linear infinite;
}

@keyframes d-spin {
  to {
    transform: rotate(360deg);
  }
}

/* 日期分组 */
.history-drawer .d-group {
  border-bottom: 1px solid var(--border);
}

.history-drawer .d-group:last-child {
  border-bottom: none;
}

.history-drawer .d-group-head {
  display: flex;
  align-items: center;
  gap: 6px;
  padding: 8px 16px;
  background: #F9FAFB;
  cursor: pointer;
  user-select: none;
  position: sticky;
  top: 0;
  z-index: 1;
  transition: background 0.15s ease;
}

.history-drawer .d-group-head:hover {
  background: #F3F4F6;
}

.history-drawer .d-group-head:focus-visible {
  outline: 2px solid var(--robot, #6366F1);
  outline-offset: -2px;
}

.history-drawer .d-group-arrow {
  flex-shrink: 0;
  color: var(--text-sub);
  transition: transform 0.2s ease;
  transform: rotate(90deg);
}

.history-drawer .d-group-arrow.collapsed {
  transform: rotate(0deg);
}

.history-drawer .d-group-label {
  font-size: 12px;
  font-weight: 600;
  color: var(--text-sub);
}

.history-drawer .d-group-count {
  margin-left: auto;
  font-size: 11px;
  color: var(--text-sub);
  background: #E5E7EB;
  border-radius: 8px;
  padding: 1px 7px;
  min-width: 16px;
  text-align: center;
}

.history-drawer .d-group-body .d-item {
  padding-left: 28px;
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

.welcome-hint {
  margin-top: 12px;
  font-size: 12px;
  line-height: 1.5;
  color: var(--text-sub);
  text-align: left;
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

/* 通道 L 运行内联状态条 */
.channel-l-status {
  display: flex;
  align-items: center;
  gap: 8px;
  margin: 4px 0 12px 36px;
  padding: 8px 12px;
  border-radius: 10px;
  font-size: 12px;
  background: #EEF2FF;
  color: #4338CA;
  border: 1px solid #E0E7FF;
}

.channel-l-status .cls-dot {
  width: 8px;
  height: 8px;
  border-radius: 50%;
  background: currentColor;
  flex-shrink: 0;
}

.channel-l-status.st-running .cls-dot {
  animation: cls-pulse 1s ease-in-out infinite;
}

.channel-l-status.st-succeeded {
  background: #ECFDF5;
  color: #047857;
  border-color: #D1FAE5;
}

.channel-l-status.st-partial {
  background: #FFFBEB;
  color: #B45309;
  border-color: #FEF3C7;
}

.channel-l-status.st-failed {
  background: #FEF2F2;
  color: #B91C1C;
  border-color: #FEE2E2;
}

.channel-l-status.st-cancelled {
  background: #F3F4F6;
  color: #4B5563;
  border-color: #E5E7EB;
}

@keyframes cls-pulse {
  0%, 100% {
    opacity: 1;
  }
  50% {
    opacity: 0.3;
  }
}

/* 助手 markdown 渲染样式（v-html 内容需 :deep 穿透 scoped） */
.m-bubble.markdown-body {
  line-height: 1.65;
}

.m-bubble.markdown-body :deep(p) {
  margin: 0 0 8px;
}

.m-bubble.markdown-body :deep(p:last-child) {
  margin-bottom: 0;
}

.m-bubble.markdown-body :deep(h1),
.m-bubble.markdown-body :deep(h2),
.m-bubble.markdown-body :deep(h3),
.m-bubble.markdown-body :deep(h4) {
  font-size: 14px;
  font-weight: 600;
  margin: 10px 0 6px;
}

.m-bubble.markdown-body :deep(h1:first-child),
.m-bubble.markdown-body :deep(h2:first-child),
.m-bubble.markdown-body :deep(h3:first-child) {
  margin-top: 0;
}

.m-bubble.markdown-body :deep(ul),
.m-bubble.markdown-body :deep(ol) {
  margin: 6px 0;
  padding-left: 18px;
}

.m-bubble.markdown-body :deep(li) {
  margin: 2px 0;
}

.m-bubble.markdown-body :deep(table) {
  border-collapse: collapse;
  margin: 8px 0;
  font-size: 12px;
  width: 100%;
}

.m-bubble.markdown-body :deep(th),
.m-bubble.markdown-body :deep(td) {
  border: 1px solid var(--border);
  padding: 4px 8px;
  text-align: left;
}

.m-bubble.markdown-body :deep(th) {
  background: #F3F4F6;
  font-weight: 600;
}

.m-bubble.markdown-body :deep(code) {
  background: #F3F4F6;
  border-radius: 4px;
  padding: 1px 5px;
  font-size: 12px;
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
}

.m-bubble.markdown-body :deep(pre) {
  background: #1F2937;
  color: #F9FAFB;
  border-radius: 8px;
  padding: 10px 12px;
  overflow-x: auto;
  margin: 8px 0;
}

.m-bubble.markdown-body :deep(pre code) {
  background: transparent;
  color: inherit;
  padding: 0;
}

.m-bubble.markdown-body :deep(blockquote) {
  border-left: 3px solid var(--robot);
  margin: 6px 0;
  padding: 2px 10px;
  color: var(--text-sub);
}

.m-bubble.markdown-body :deep(a) {
  color: var(--robot);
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

.robot-chat-input .stop-btn {
  width: 34px;
  height: 34px;
  border-radius: 50%;
  background: #EF4444;
  color: white;
  display: flex;
  align-items: center;
  justify-content: center;
  cursor: pointer;
  border: none;
  font-size: 12px;
}

.robot-chat-input .stop-btn:hover {
  background: #DC2626;
}

.triage-context {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 6px 12px;
  font-size: 12px;
  color: var(--primary, #2563eb);
  background: rgba(37, 99, 235, 0.08);
  border-bottom: 1px solid var(--border, #e5e7eb);
}
.triage-label {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.triage-clear {
  cursor: pointer;
  flex-shrink: 0;
  opacity: 0.6;
}
.triage-clear:hover {
  opacity: 1;
}

.memory-hint {
  font-size: 12px;
  color: #409eff;
  padding: 4px 12px;
  cursor: pointer;
  background: #ecf5ff;
  border-radius: 6px;
  margin: 4px 8px;
}
</style>
