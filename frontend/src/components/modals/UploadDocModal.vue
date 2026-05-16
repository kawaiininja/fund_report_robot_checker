<template>
  <div class="modal-overlay" :class="{ active: visible }" @click.self="close">
    <div class="modal">
      <div class="modal-header">
        <span style="font-weight: 600">📤 上传文档</span>
        <span style="cursor: pointer; color: var(--text-sub)" @click="close">✕</span>
      </div>
      <div class="modal-body">
        <div class="form-row">
          <label class="form-label">文档类型 <span style="color: var(--danger)">*</span></label>
          <select v-model="form.type" class="form-control" :class="{ error: errors.type }">
            <option value="">请选择</option>
            <option>定期报告</option>
            <option>基金合同</option>
            <option>托管协议</option>
            <option>招募说明书</option>
            <option>产品资料概要</option>
            <option>临时公告</option>
            <option>审核底稿</option>
          </select>
        </div>
        <div class="form-row">
          <label class="form-label">版本</label>
          <input v-model="form.version" class="form-control" placeholder="如：初稿 / 修改稿 / 终稿" />
        </div>
        <div class="form-row">
          <label class="form-label">上传文件 <span style="color: var(--danger)">*</span></label>
          <div
            class="upload-dropzone-small"
            :class="{ dragover: isDragOver, error: errors.file }"
            @click="fileInputRef?.click()"
            @dragover.prevent="isDragOver = true"
            @dragleave="isDragOver = false"
            @drop.prevent="handleDrop"
          >
            <div v-if="!form.file">
              <div style="font-size: 24px; margin-bottom: 4px">📂</div>
              <div style="font-size: 13px; color: var(--text-sub)">点击或拖拽文件到此处</div>
            </div>
            <div v-else style="display: flex; align-items: center; gap: 8px; color: var(--text-main)">
              <span>📄</span>
              <span style="overflow: hidden; text-overflow: ellipsis; white-space: nowrap; max-width: 280px">{{ form.file.name }}</span>
              <button class="btn btn-sm" style="padding: 2px 8px; font-size: 11px" @click.stop="removeFile">移除</button>
            </div>
            <input ref="fileInputRef" type="file" accept=".pdf,.doc,.docx" style="display: none" @change="handleFileSelect" />
          </div>
        </div>
      </div>
      <div class="modal-footer">
        <button class="btn" @click="close">取消</button>
        <button class="btn btn-primary" :disabled="isUploading" @click="handleSubmit">
          {{ isUploading ? '上传中…' : '确认上传' }}
        </button>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { reactive, ref } from 'vue'

export interface UploadDocForm {
  type: string
  version: string
  file: File | null
}

const props = defineProps<{ visible: boolean }>()
const emit = defineEmits<{
  (e: 'update:visible', v: boolean): void
  (e: 'submit', form: UploadDocForm): void
}>()

const fileInputRef = ref<HTMLInputElement>()
const isDragOver = ref(false)
const isUploading = ref(false)

const form = reactive<UploadDocForm>({ type: '', version: '', file: null })
const errors = reactive({ type: false, file: false })

function close() { emit('update:visible', false); reset() }
function reset() { form.type = ''; form.version = ''; form.file = null; isDragOver.value = false; isUploading.value = false; errors.type = false; errors.file = false; if (fileInputRef.value) fileInputRef.value.value = '' }

function handleFileSelect(e: Event) {
  const target = e.target as HTMLInputElement
  if (target.files && target.files[0]) { form.file = target.files[0]; errors.file = false }
}
function handleDrop(e: DragEvent) {
  isDragOver.value = false
  if (e.dataTransfer?.files && e.dataTransfer.files[0]) { form.file = e.dataTransfer.files[0]; errors.file = false }
}
function removeFile() { form.file = null; if (fileInputRef.value) fileInputRef.value.value = '' }

async function handleSubmit() {
  errors.type = !form.type; errors.file = !form.file
  if (errors.type || errors.file) return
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
.upload-dropzone-small { border: 2px dashed var(--border); border-radius: 8px; padding: 20px; text-align: center; color: var(--text-sub); transition: all 0.2s; cursor: pointer; }
.upload-dropzone-small:hover, .upload-dropzone-small.dragover { border-color: var(--primary); background: #f8fafc; }
.upload-dropzone-small.error { border-color: var(--danger); background: #fef2f2; }
</style>
