<template>
  <div class="modal-overlay" :class="{ active: visible }" @click.self="close">
    <div class="modal">
      <div class="modal-header">
        <span style="font-weight: 600">📤 批量上传报告</span>
        <span style="cursor: pointer; color: var(--text-sub)" @click="close">✕</span>
      </div>
      <div class="modal-body">
        <div
          class="upload-dropzone"
          :class="{ dragover: isDragOver }"
          @click="fileInputRef?.click()"
          @dragover.prevent="isDragOver = true"
          @dragleave="isDragOver = false"
          @drop.prevent="handleDrop"
        >
          <div style="font-size: 32px; margin-bottom: 8px">📂</div>
          <div style="font-weight: 500; margin-bottom: 4px">拖拽文件到此处，或点击选择文件</div>
          <div style="font-size: 12px; color: var(--text-sub)">支持 PDF、Word 格式，单个文件不超过 50 MB</div>
          <div style="font-size: 11px; color: var(--warning, #e67e22); margin-top: 6px">
            Excel 驱动数据稽核（Channel U）仅支持 Word（.doc/.docx）；PDF 可上传审核，但不执行表格提取与钩稽公式比对。
          </div>
          <input ref="fileInputRef" type="file" multiple accept=".pdf,.doc,.docx" style="display: none" @change="handleFileSelect" />
        </div>
        <div v-if="fileList.length > 0" class="upload-queue">
          <div style="display: flex; justify-content: space-between; align-items: center; margin-bottom: 8px">
            <span style="font-weight: 500; font-size: 13px">上传队列（{{ fileList.length }}）</span>
          </div>
          <div
            v-for="(file, idx) in fileList"
            :key="idx"
            class="upload-item"
            :class="{ uploading: file.status === 'uploading', done: file.status === 'done', error: file.status === 'error' }"
          >
            <div style="display: flex; align-items: center; gap: 8px; flex: 1; min-width: 0">
              <span>📄</span>
              <span style="overflow: hidden; text-overflow: ellipsis; white-space: nowrap">{{ file.name }}</span>
              <span style="font-size: 11px; color: var(--text-sub); flex-shrink: 0">{{ formatSize(file.size) }}</span>
            </div>
            <div style="display: flex; align-items: center; gap: 8px; flex-shrink: 0">
              <span v-if="file.status === 'waiting'" style="font-size: 12px; color: var(--text-sub)">等待上传</span>
              <span v-if="file.status === 'done'" style="font-size: 12px; color: var(--success)">✅ 完成</span>
              <span v-if="file.status === 'error'" style="font-size: 12px; color: var(--danger)">❌ 失败</span>
              <button class="btn btn-sm" style="padding: 2px 6px; font-size: 11px" @click.stop="removeFile(idx)">删除</button>
            </div>
          </div>
        </div>
      </div>
      <div class="modal-footer">
        <button class="btn" @click="close">取消</button>
        <button class="btn btn-primary" :disabled="fileList.length === 0 || isUploading" @click="handleSubmit">
          {{ isUploading ? '上传中…' : '开始上传' }}
        </button>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { ref } from 'vue'

export interface UploadFileItem {
  raw: File
  name: string
  size: number
  status: 'waiting' | 'uploading' | 'done' | 'error'
  progress: number
}

const props = defineProps<{ visible: boolean }>()
const emit = defineEmits<{
  (e: 'update:visible', v: boolean): void
  (e: 'submit', files: UploadFileItem[]): void
}>()

const fileInputRef = ref<HTMLInputElement>()
const isDragOver = ref(false)
const fileList = ref<UploadFileItem[]>([])
const isUploading = ref(false)

function formatSize(bytes: number) {
  if (bytes < 1024) return `${bytes} B`
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`
}

function close() { emit('update:visible', false); reset() }
function reset() { fileList.value = []; isUploading.value = false; isDragOver.value = false; if (fileInputRef.value) fileInputRef.value.value = '' }

function handleFileSelect(e: Event) {
  const target = e.target as HTMLInputElement
  if (target.files) addFiles(Array.from(target.files))
}
function handleDrop(e: DragEvent) { isDragOver.value = false; if (e.dataTransfer?.files) addFiles(Array.from(e.dataTransfer.files)) }

function addFiles(files: File[]) {
  for (const f of files) {
    const ext = f.name.split('.').pop()?.toLowerCase()
    if (!['pdf', 'doc', 'docx'].includes(ext || '')) continue
    if (f.size > 50 * 1024 * 1024) continue
    fileList.value.push({ raw: f, name: f.name, size: f.size, status: 'waiting', progress: 0 })
  }
}
function removeFile(idx: number) { fileList.value.splice(idx, 1) }

async function handleSubmit() {
  if (fileList.value.length === 0) return
  isUploading.value = true
  emit('submit', fileList.value)
}
</script>

<style scoped>
.upload-dropzone { border: 2px dashed var(--border); border-radius: 8px; padding: 32px; text-align: center; color: var(--text-sub); transition: all 0.2s; cursor: pointer; }
.upload-dropzone:hover, .upload-dropzone.dragover { border-color: var(--primary); background: #f8fafc; }
.upload-queue { margin-top: 16px; }
.upload-item { display: flex; justify-content: space-between; align-items: center; padding: 10px 12px; background: var(--bg-base); border-radius: 6px; margin-bottom: 8px; font-size: 13px; border-left: 3px solid transparent; }
.upload-item.uploading { border-left-color: var(--primary); }
.upload-item.done { border-left-color: var(--success); }
.upload-item.error { border-left-color: var(--danger); }
</style>
