<script setup lang="ts">
/**
 * 审文工作日记 · 完整列表
 */
import { ref, onMounted } from 'vue'
import { useRouter } from 'vue-router'
import { getRobotDiary } from '@/api/robot'
import { sanitizeChatHtml } from '@/utils/sanitize'

const router = useRouter()
const diaryEntries = ref<{ time: string; content: string; thinking: string; expanded: boolean }[]>([])
const loading = ref(false)

function renderDiaryContent(text: string): string {
  const html = text
    .replace(/\*\*(.+?)\*\*/g, '<strong class="diary-highlight">$1</strong>')
  return sanitizeChatHtml(html)
}

onMounted(async () => {
  loading.value = true
  try {
    const entries = await getRobotDiary()
    diaryEntries.value = entries.map(e => ({ ...e, expanded: false }))
  } catch {
    // 加载失败
  } finally {
    loading.value = false
  }
})
</script>

<template>
  <div class="diary-page">
    <div class="page-toolbar">
      <h1 class="page-title">📓 审文的工作日记</h1>
      <button class="btn btn-sm" @click="router.push('/dashboard')">← 返回仪表盘</button>
    </div>

    <div v-if="loading" style="padding: 24px; text-align: center; color: var(--text-sub);">加载中…</div>

    <div v-else-if="diaryEntries.length === 0" style="padding: 24px; text-align: center; color: var(--text-sub);">暂无日记记录</div>

    <div v-else class="diary-full-list">
      <div v-for="entry in diaryEntries" :key="entry.time" class="diary-full-item">
        <div class="diary-full-header" @click="entry.expanded = !entry.expanded">
          <div class="diary-full-time">🕚 {{ entry.time }}</div>
          <button class="diary-full-toggle" :class="{ expanded: entry.expanded }">💭 思维链</button>
        </div>
        <div class="diary-full-content" v-html="renderDiaryContent(entry.content)"></div>
        <div v-if="entry.expanded && entry.thinking" class="diary-full-thinking">
          {{ entry.thinking }}
        </div>
      </div>
    </div>
  </div>
</template>

<style scoped>
.diary-page {
  padding: 20px;
  max-width: 800px;
  margin: 0 auto;
}

.page-toolbar {
  display: flex;
  justify-content: space-between;
  align-items: center;
  margin-bottom: 16px;
}

.page-title {
  font-size: 18px;
  font-weight: 600;
  margin: 0;
}

.diary-full-list {
  display: flex;
  flex-direction: column;
  gap: 0;
}

.diary-full-item {
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: 8px;
  padding: 14px 16px;
  margin-bottom: 12px;
}

.diary-full-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  cursor: pointer;
}

.diary-full-time {
  font-size: 12px;
  font-weight: 600;
  color: var(--text-sub);
}

.diary-full-toggle {
  font-size: 10px;
  padding: 2px 6px;
  border: 1px solid var(--border);
  border-radius: 10px;
  background: var(--bg-base);
  cursor: pointer;
  color: var(--text-sub);
  transition: all 0.2s;
}

.diary-full-toggle:hover {
  border-color: var(--primary);
  color: var(--primary);
}

.diary-full-toggle.expanded {
  background: #EEF2FF;
  border-color: var(--primary);
  color: var(--primary);
}

.diary-full-content {
  font-size: 13px;
  color: var(--text-sub);
  line-height: 1.8;
  margin-top: 8px;
}

.diary-full-content :deep(.diary-highlight) {
  color: var(--text-main);
  font-weight: 600;
}

.diary-full-content :deep(.diary-highlight:last-child) {
  color: var(--warning);
}

.diary-full-thinking {
  margin-top: 8px;
  padding: 8px 12px;
  background: #F9FAFB;
  border: 1px dashed #E2E8F0;
  border-radius: 6px;
  font-size: 12px;
  font-style: italic;
  color: var(--text-sub);
  line-height: 1.7;
}
</style>
