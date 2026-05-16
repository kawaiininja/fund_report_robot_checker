<template>
  <div v-if="modelValue" class="modal-overlay active">
    <div class="modal" style="width: 640px">
      <div class="modal-header">
        <span>📥 批量导出问题清单</span>
        <span class="close-btn" @click="close">✕</span>
      </div>

      <div class="step-bar">
        <div v-for="(step, idx) in steps" :key="idx" class="step-item" :class="{ active: currentStep === idx, done: currentStep > idx }">
          <div class="step-num">{{ idx + 1 }}</div>
          <div class="step-label">{{ step }}</div>
        </div>
      </div>

      <div class="modal-body">
        <!-- 第1步：导出范围 -->
        <div v-if="currentStep === 0">
          <div class="form-group">
            <label style="font-weight: 600; margin-bottom: 12px; display: block">导出范围</label>
            <div class="radio-group">
              <label class="radio-card" :class="{ active: form.scope === 'filtered' }">
                <input type="radio" v-model="form.scope" value="filtered" />
                <div class="radio-title">📋 当前筛选结果</div>
                <div class="radio-desc">根据当前筛选条件导出，共 {{ filteredCount }} 条问题</div>
              </label>
              <label class="radio-card" :class="{ active: form.scope === 'selected' }">
                <input type="radio" v-model="form.scope" value="selected" />
                <div class="radio-title">☑️ 仅选中项</div>
                <div class="radio-desc">仅导出已勾选的 {{ selectedCount }} 条问题</div>
              </label>
            </div>
          </div>
        </div>

        <!-- 第2步：字段与格式 -->
        <div v-if="currentStep === 1">
          <div class="form-group">
            <label style="font-weight: 600; margin-bottom: 12px; display: block">导出字段</label>
            <div class="field-grid">
              <label v-for="field in exportFields" :key="field.key" class="field-checkbox">
                <input type="checkbox" v-model="form.fields" :value="field.key" />
                <span>{{ field.label }}</span>
              </label>
            </div>
          </div>
          <div class="form-group" style="margin-top: 20px">
            <label style="font-weight: 600; margin-bottom: 12px; display: block">文件格式</label>
            <div style="display: flex; gap: 10px">
              <label class="radio-pill" :class="{ active: form.format === 'xlsx' }">
                <input type="radio" v-model="form.format" value="xlsx" /> 📊 Excel (.xlsx)
              </label>
              <label class="radio-pill" :class="{ active: form.format === 'csv' }">
                <input type="radio" v-model="form.format" value="csv" /> 📄 CSV (.csv)
              </label>
            </div>
          </div>
        </div>
      </div>

      <div class="modal-footer">
        <button v-if="currentStep > 0" class="btn" @click="prevStep">上一步</button>
        <button v-if="currentStep < steps.length - 1" class="btn btn-primary" @click="nextStep">下一步</button>
        <button v-if="currentStep === steps.length - 1" class="btn btn-primary" @click="confirmExport">确认导出</button>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { ref, computed, watch } from 'vue'

const props = defineProps<{
  modelValue: boolean
  filteredCount: number
  selectedCount: number
}>()

const emit = defineEmits<{
  (e: 'update:modelValue', v: boolean): void
  (e: 'export', payload: { scope: string; fields: string[]; format: string }): void
}>()

const steps = ['选择范围', '字段与格式']
const currentStep = ref(0)

const form = ref({
  scope: 'filtered' as 'filtered' | 'selected',
  fields: ['严重程度', '问题标题', '问题描述', '状态', '发现时间'] as string[],
  format: 'xlsx',
})

const exportFields = [
  { key: '问题编号', label: '问题编号' },
  { key: '严重程度', label: '严重程度' },
  { key: '所属章节', label: '所属章节' },
  { key: '问题标题', label: '问题标题' },
  { key: '问题描述', label: '问题描述' },
  { key: '问题类型', label: '问题类型' },
  { key: '状态', label: '状态' },
  { key: '基金名称', label: '基金名称' },
  { key: '报告类型', label: '报告类型' },
  { key: '发现时间', label: '发现时间' },
]

watch(() => props.modelValue, (val) => { if (val) { currentStep.value = 0; form.value.scope = 'filtered' } })

function close() { emit('update:modelValue', false) }
function nextStep() { if (currentStep.value < steps.length - 1) currentStep.value++ }
function prevStep() { if (currentStep.value > 0) currentStep.value-- }

function confirmExport() {
  if (form.value.fields.length === 0) return
  emit('export', { scope: form.value.scope, fields: form.value.fields, format: form.value.format })
  close()
}
</script>

<style scoped>
.step-bar { display: flex; align-items: center; justify-content: center; gap: 8px; padding: 16px 20px 0; }
.step-item { display: flex; align-items: center; gap: 8px; font-size: 13px; color: var(--text-sub); }
.step-item:not(:last-child)::after { content: ''; display: block; width: 40px; height: 1px; background: var(--border); margin-left: 8px; }
.step-item.done:not(:last-child)::after { background: var(--primary); }
.step-num { width: 24px; height: 24px; border-radius: 50%; background: var(--bg-base); border: 1px solid var(--border); display: flex; align-items: center; justify-content: center; font-size: 12px; font-weight: 600; }
.step-item.active .step-num { background: var(--primary); color: #fff; border-color: var(--primary); }
.step-item.done .step-num { background: #DBEAFE; color: var(--primary); border-color: var(--primary); }
.radio-group { display: flex; flex-direction: column; gap: 10px; }
.radio-card { display: flex; flex-direction: column; gap: 4px; padding: 14px 16px; border: 1px solid var(--border); border-radius: 8px; cursor: pointer; transition: all 0.2s; }
.radio-card:hover { border-color: var(--primary-light); }
.radio-card.active { border-color: var(--primary); background: #EFF6FF; }
.radio-card input { display: none; }
.radio-title { font-weight: 600; font-size: 14px; }
.radio-desc { font-size: 12px; color: var(--text-sub); }
.field-grid { display: grid; grid-template-columns: repeat(3, 1fr); gap: 10px; }
.field-checkbox { display: flex; align-items: center; gap: 6px; font-size: 13px; cursor: pointer; padding: 6px 8px; border-radius: 4px; }
.field-checkbox:hover { background: var(--bg-base); }
.radio-pill { padding: 8px 16px; border: 1px solid var(--border); border-radius: 20px; font-size: 13px; cursor: pointer; transition: all 0.2s; }
.radio-pill input { display: none; }
.radio-pill.active { border-color: var(--primary); background: #EFF6FF; color: var(--primary); }
.close-btn { cursor: pointer; color: var(--text-sub); }
</style>
