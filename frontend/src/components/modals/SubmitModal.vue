<template>
  <div class="modal-overlay" :class="{ active: visible }" @click.self="close">
    <div class="modal" style="width: 520px">
      <div class="modal-header">
        <span style="font-weight: 600">✅ 提交复核</span>
        <span style="cursor: pointer; color: var(--text-sub)" @click="close">✕</span>
      </div>
      <div class="modal-body">
        <div class="form-row">
          <label class="form-label">复核人 <span style="color: var(--danger)">*</span></label>
          <select v-model="form.reviewer" class="form-control" :class="{ error: errors.reviewer }">
            <option value="">请选择复核人</option>
            <option v-for="r in reviewers" :key="r.id" :value="r.id">{{ r.name }}</option>
          </select>
          <span v-if="errors.reviewer" class="error-msg">请选择复核人</span>
        </div>
        <div class="form-row">
          <label class="form-label">复核备注</label>
          <textarea v-model="form.note" class="form-control" rows="4" placeholder="请填写复核意见或备注信息…"></textarea>
        </div>
        <div class="form-row">
          <label class="form-label">紧急程度</label>
          <div style="display: flex; gap: 16px">
            <label style="display: flex; align-items: center; gap: 6px; cursor: pointer; font-size: 13px">
              <input v-model="form.urgency" type="radio" name="urgent" value="normal" /> <span>普通</span>
            </label>
            <label style="display: flex; align-items: center; gap: 6px; cursor: pointer; font-size: 13px">
              <input v-model="form.urgency" type="radio" name="urgent" value="urgent" /> <span>加急</span>
            </label>
          </div>
        </div>
      </div>
      <div class="modal-footer">
        <button class="btn" @click="close">取消</button>
        <button class="btn btn-primary" @click="handleSubmit">提交复核</button>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { reactive, ref, onMounted, watch } from 'vue'
import client from '@/api/client'

export interface SubmitForm {
  reviewer: string
  note: string
  urgency: 'normal' | 'urgent'
}

const props = defineProps<{ visible: boolean; reportId?: string }>()
const emit = defineEmits<{
  (e: 'update:visible', v: boolean): void
  (e: 'submit', form: SubmitForm): void
}>()

const form = reactive<SubmitForm>({ reviewer: '', note: '', urgency: 'normal' })
const errors = reactive({ reviewer: false })
const reviewers = ref<{ id: string; name: string }[]>([])

async function fetchReviewers() {
  try {
    const resp = await client.get('/admin/users', { params: { role: 'reviewer' } })
    reviewers.value = resp.data.items || []
  } catch {
    reviewers.value = [
      { id: 'reviewer1', name: '张合规' },
      { id: 'reviewer2', name: '王会计' },
      { id: 'reviewer3', name: '李审核' },
    ]
  }
}

onMounted(fetchReviewers)
watch(() => props.visible, (v) => { if (v) fetchReviewers() })

function close() { emit('update:visible', false); reset() }
function reset() { form.reviewer = ''; form.note = ''; form.urgency = 'normal'; errors.reviewer = false }

function handleSubmit() {
  errors.reviewer = !form.reviewer
  if (errors.reviewer) return
  emit('submit', { ...form })
  reset()
  close()
}
</script>

<style scoped>
.form-row { margin-bottom: 16px; }
.form-label { display: block; font-size: 13px; font-weight: 500; margin-bottom: 6px; color: var(--text-main); }
.form-control { width: 100%; padding: 8px 10px; border: 1px solid var(--border); border-radius: 6px; font-size: 13px; outline: none; font-family: inherit; }
.form-control:focus { border-color: var(--primary); }
.form-control.error { border-color: var(--danger); }
.error-msg { font-size: 12px; color: var(--danger); margin-top: 4px; display: block; }
</style>
