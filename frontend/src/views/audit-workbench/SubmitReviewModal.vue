<script setup lang="ts">
/**
 * 提交复核弹窗
 */
import { ref } from 'vue'

const props = defineProps<{
  visible: boolean
  submitting: boolean
  issueStats: { danger: number; warning: number; info: number; skip: number }
  issuesTotal: number
  handledCount: number
}>()

const emit = defineEmits<{
  close: []
  submit: [data: { reviewer: string; conclusion: string; comment: string }]
}>()

const submitData = ref({ reviewer: '李四（合规岗）', conclusion: '基本合规，存在需关注问题', comment: '' })

function handleSubmit() {
  emit('submit', { ...submitData.value })
}
</script>

<template>
  <div v-if="visible" class="modal-overlay active" @click.self="!submitting && emit('close')">
    <div class="modal">
      <div class="modal-header">📋 提交复核</div>
      <div class="modal-body">
        <div style="padding: 8px 12px; background: #FEF3C7; border-radius: 6px; margin-bottom: 12px; font-size: 12px; color: #92400E;">
          ⚠️ 提交前请确认所有严重问题已处理
        </div>
        <div class="form-row">
          <label class="form-label">复核人</label>
          <select v-model="submitData.reviewer" class="form-select">
            <option>李四（合规岗）</option>
            <option>赵六（风控岗）</option>
          </select>
        </div>
        <div class="form-row">
          <label class="form-label">审核结论</label>
          <select v-model="submitData.conclusion" class="form-select">
            <option>基本合规，存在需关注问题</option>
            <option>合规，无重大问题</option>
            <option>存在重大合规问题</option>
          </select>
        </div>
        <div class="form-row">
          <label class="form-label">备注</label>
          <textarea v-model="submitData.comment" class="form-textarea" placeholder="补充说明..."></textarea>
        </div>
        <div class="submit-summary">
          <div>问题统计：严重 {{ issueStats.danger }} / 警告 {{ issueStats.warning }} / 提示 {{ issueStats.info }}</div>
          <div>已处理：{{ handledCount }} / {{ issuesTotal }}</div>
        </div>
      </div>
      <div class="modal-footer">
        <button class="btn" :disabled="submitting" @click="emit('close')">取消</button>
        <button class="btn btn-primary" :disabled="submitting" @click="handleSubmit">
          {{ submitting ? '提交中...' : '确认提交' }}
        </button>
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
  width: 560px;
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

.form-row {
  margin-bottom: 12px;
}

.form-label {
  display: block;
  font-size: 13px;
  font-weight: 600;
  margin-bottom: 4px;
}

.form-select {
  width: 100%;
  padding: 8px 12px;
  border: 1px solid var(--border);
  border-radius: 6px;
  font-size: 13px;
  font-family: inherit;
}

.form-textarea {
  width: 100%;
  padding: 8px 12px;
  border: 1px solid var(--border);
  border-radius: 6px;
  font-size: 13px;
  font-family: inherit;
  min-height: 80px;
  resize: vertical;
}

.submit-summary {
  font-size: 12px;
  color: var(--text-sub);
  padding: 8px 12px;
  background: var(--bg-base);
  border-radius: 6px;
  line-height: 1.8;
}
</style>
