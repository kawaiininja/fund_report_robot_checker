<script setup lang="ts">
/**
 * 我的记忆面板：待确认/已生效/已归档三态列表 + 详情 + 确认/废弃/编辑/新建
 * 权限：canEdit（rule_admin+）由父组件传入；只读角色仅浏览。
 */
import { inject, onMounted, ref } from 'vue'
import {
  listMemories, getMemory, createMemory, updateMemory, confirmMemory, archiveMemory,
  type MemoryDetail, type MemoryItem, type MemoryScope, type MemoryState,
} from '@/api/memory'

const props = defineProps<{ canEdit: boolean }>()
const emit = defineEmits<{(e: 'mutated'): void}>()
const toast: any = inject('toast')

const STATE_TABS: { key: MemoryState; label: string }[] = [
  { key: 'pending', label: '待确认' },
  { key: 'confirmed', label: '已生效' },
  { key: 'archived', label: '已归档' },
]
const SCOPE_LABELS: Record<string, string> = { chat: '💬 对话', text_audit: '✍️ 文字审核', channel_l: '🤖 技能' }
const SOURCE_LABELS: Record<string, string> = { issue_resolution: '问题处理', chat_feedback: '对话反馈', manual: '手动新建' }

const state = ref<MemoryState>('pending')
const items = ref<MemoryItem[]>([])
const loading = ref(false)
const detail = ref<MemoryDetail | null>(null)

const showEditor = ref(false)
const editingName = ref<string | null>(null)  // null = 新建
const formTitle = ref('')
const formTags = ref('')
const formScopes = ref<MemoryScope[]>(['chat', 'text_audit', 'channel_l'])
const formContent = ref('')

async function load() {
  loading.value = true
  try {
    const data = await listMemories(state.value)
    items.value = data.items
  } catch (e) {
    toast?.error?.('加载记忆列表失败')
  } finally {
    loading.value = false
  }
}

function switchState(s: MemoryState) {
  state.value = s
  detail.value = null
  load()
}

async function openDetail(item: MemoryItem) {
  try {
    detail.value = await getMemory(item.name)
  } catch (e) {
    toast?.error?.('加载记忆详情失败')
  }
}

async function handleConfirm(item: MemoryItem) {
  try {
    await confirmMemory(item.name)
    toast?.success?.('记忆已确认生效')
    detail.value = null
    emit('mutated')
    load()
  } catch (e) {
    toast?.error?.('确认失败，请刷新后重试')
  }
}

async function handleArchive(item: MemoryItem) {
  try {
    await archiveMemory(item.name)
    toast?.success?.(state.value === 'confirmed' ? '记忆已归档' : '记忆已废弃')
    detail.value = null
    emit('mutated')
    load()
  } catch (e) {
    toast?.error?.(state.value === 'confirmed' ? '归档失败，请刷新后重试' : '废弃失败，请刷新后重试')
  }
}

function openCreate() {
  editingName.value = null
  formTitle.value = ''
  formTags.value = ''
  formScopes.value = ['chat', 'text_audit', 'channel_l']
  formContent.value = ''
  showEditor.value = true
}

function openEdit() {
  if (!detail.value) return
  editingName.value = detail.value.name
  formTitle.value = detail.value.title
  formTags.value = detail.value.tags.join(', ')
  formScopes.value = [...detail.value.scopes]
  formContent.value = detail.value.content
  showEditor.value = true
}

async function handleSave() {
  const payload = {
    title: formTitle.value.trim(),
    tags: formTags.value.split(/[,，]/).map((t) => t.trim()).filter(Boolean),
    scopes: formScopes.value,
    content: formContent.value.trim(),
  }
  if (!payload.title || !payload.content) {
    toast?.error?.('标题与正文不能为空')
    return
  }
  try {
    if (editingName.value) {
      await updateMemory(editingName.value, payload)
    } else {
      await createMemory(payload)
    }
    toast?.success?.('记忆已保存')
    showEditor.value = false
    detail.value = null
    emit('mutated')
    load()
  } catch (e) {
    toast?.error?.('保存失败')
  }
}

function scopeText(scopes: MemoryScope[]) {
  const all: MemoryScope[] = ['chat', 'text_audit', 'channel_l']
  if (all.every((s) => scopes.includes(s))) return '全部场景'
  return scopes.map((s) => SCOPE_LABELS[s] || s).join(' ')
}

onMounted(load)
</script>

<template>
  <div class="memory-panel">
    <div class="mem-toolbar">
      <span
        v-for="t in STATE_TABS" :key="t.key"
        class="mem-chip" :class="{ active: state === t.key }"
        @click="switchState(t.key)"
      >{{ t.label }}</span>
      <span class="mem-spacer" />
      <button v-if="props.canEdit" class="mem-btn mem-create" @click="openCreate">+ 手动新建</button>
    </div>

    <div v-if="loading" class="mem-empty">加载中…</div>
    <div v-else-if="!items.length" class="mem-empty">暂无记忆</div>

    <div v-for="item in items" :key="item.name" class="mem-item" @click="openDetail(item)">
      <div class="mem-title">● {{ item.title }}</div>
      <div class="mem-meta">
        标签: {{ item.tags.join('/') || '—' }}　场景: {{ scopeText(item.scopes) }}　来源: {{ SOURCE_LABELS[item.source?.type || ''] || '其他' }}　{{ item.updated_at }}
        <template v-if="item.confirmed_by">　确认人: {{ item.confirmed_by }}</template>
      </div>
      <div v-if="detail?.name === item.name" class="mem-detail" @click.stop>
        <pre class="mem-content">{{ detail.content }}</pre>
        <div class="mem-actions" v-if="props.canEdit">
          <button v-if="state === 'pending'" class="mem-btn mem-confirm" @click="handleConfirm(item)">✓ 确认生效</button>
          <button class="mem-btn" @click="openEdit">编辑</button>
          <button v-if="state !== 'archived'" class="mem-btn mem-archive" @click="handleArchive(item)">{{ state === 'confirmed' ? '归档' : '✗ 废弃' }}</button>
        </div>
      </div>
    </div>

    <div v-if="showEditor" class="mem-modal-mask" @click.self="showEditor = false">
      <div class="mem-modal">
        <h3>{{ editingName ? '编辑记忆' : '新建记忆' }}</h3>
        <label>标题</label>
        <input v-model="formTitle" maxlength="200" placeholder="一句话经验总结" />
        <label>标签（逗号分隔）</label>
        <input v-model="formTags" placeholder="净值披露, 口径" />
        <label>注入场景</label>
        <div class="mem-scope-row">
          <label v-for="s in (['chat', 'text_audit', 'channel_l'] as MemoryScope[])" :key="s" class="mem-scope">
            <input type="checkbox" :value="s" v-model="formScopes" /> {{ SCOPE_LABELS[s] }}
          </label>
        </div>
        <label>正文</label>
        <textarea v-model="formContent" rows="8" maxlength="4000" placeholder="经验内容（Markdown）" />
        <div class="mem-actions">
          <button class="mem-btn mem-confirm" @click="handleSave">保存</button>
          <button class="mem-btn" @click="showEditor = false">取消</button>
        </div>
      </div>
    </div>
  </div>
</template>

<style scoped>
.mem-toolbar { display: flex; align-items: center; gap: 8px; margin-bottom: 12px; }
.mem-spacer { flex: 1; }
.mem-chip { padding: 4px 12px; border-radius: 12px; cursor: pointer; background: #f0f2f5; font-size: 13px; }
.mem-chip.active { background: #409eff; color: #fff; }
.mem-empty { color: #909399; padding: 24px 0; text-align: center; }
.mem-item { border: 1px solid #e4e7ed; border-radius: 8px; padding: 10px 14px; margin-bottom: 8px; cursor: pointer; }
.mem-item:hover { border-color: #409eff; }
.mem-title { font-weight: 600; margin-bottom: 4px; }
.mem-meta { font-size: 12px; color: #909399; }
.mem-detail { margin-top: 8px; border-top: 1px dashed #e4e7ed; padding-top: 8px; }
.mem-content { white-space: pre-wrap; font-size: 13px; background: #fafafa; padding: 8px; border-radius: 6px; }
.mem-actions { display: flex; gap: 8px; margin-top: 8px; }
.mem-btn { padding: 4px 12px; border: 1px solid #dcdfe6; border-radius: 6px; background: #fff; cursor: pointer; font-size: 13px; }
.mem-btn:hover { border-color: #409eff; color: #409eff; }
.mem-confirm { background: #409eff; color: #fff; border-color: #409eff; }
.mem-archive:hover { border-color: #f56c6c; color: #f56c6c; }
.mem-modal-mask { position: fixed; inset: 0; background: rgba(0,0,0,.4); display: flex; align-items: center; justify-content: center; z-index: 100; }
.mem-modal { background: #fff; border-radius: 10px; padding: 20px; width: 560px; max-width: 90vw; display: flex; flex-direction: column; gap: 6px; }
.mem-modal label { font-size: 13px; color: #606266; }
.mem-modal input, .mem-modal textarea { border: 1px solid #dcdfe6; border-radius: 6px; padding: 6px 8px; font-size: 13px; }
.mem-scope-row { display: flex; gap: 16px; }
.mem-scope { display: flex; align-items: center; gap: 4px; }
</style>
