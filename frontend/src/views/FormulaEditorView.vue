<script setup lang="ts">
/**
 * 公式编辑器
 * 作为「规则引擎」页的子标签（钩稽公式右侧）嵌入展示，也可独立挂载。
 * 三栏布局：左栏 key 树 / 中栏编辑器 / 右栏试算+批量校验
 */
import { ref, computed, onMounted, watch, nextTick, onUnmounted } from 'vue'
import { listReports, type Report } from '@/api/report'
import {
  validateFormula,
  batchValidate,
  dryRunFormula,
  listUfaFields,
  type UfaField,
  type DryRunResponse,
  type BatchValidateResponse,
} from '@/api/formulaEditor'
import { debounce } from '@/utils/debounce'
import { inject } from 'vue'

const toast: any = inject('toast')

const BATCH_SHEETS = ['当期勾稽', '跨期勾稽', '审计报告勾稽', '账务数据勾稽']

const REPORT_TYPE_LABEL: Record<string, string> = {
  annual: '年报',
  semi: '中报',
  q1: '季报',
  q2: '季报',
  q3: '季报',
  q4: '季报',
}

// ========== 报告列表 ==========
const reports = ref<Report[]>([])
const selectedReportId = ref('')
const loadingReports = ref(false)

async function loadReports() {
  loadingReports.value = true
  try {
    // 后端 page_size 上限为 100
    const data = await listReports({ pageSize: 100 })
    reports.value = data.items
  } catch (e: any) {
    toast?.error?.(e?.response?.data?.message || '加载报告列表失败')
  } finally {
    loadingReports.value = false
  }
}

function reportLabel(report: Report) {
  const fundCode = report.fund?.code || '—'
  return `${fundCode} ${REPORT_TYPE_LABEL[report.reportType] ?? report.reportType} ${report.periodEnd}`
}

// ========== 左栏 key 树 ==========
const ufaFields = ref<UfaField[]>([])
const keySearch = ref('')
const expandedCategories = ref<Set<string>>(new Set())
const loadingFields = ref(false)
// 字段列表加载失败标记：失败时字段取值区显示失败提示，避免把所有引用误报为「报告中未找到此字段」
const fieldsLoadError = ref(false)

const groupedFields = computed(() => {
  const groups = new Map<string, UfaField[]>()
  const term = keySearch.value.trim().toLowerCase()
  for (const f of ufaFields.value) {
    if (term && !f.ufa_address.toLowerCase().includes(term)) continue
    if (!groups.has(f.category)) groups.set(f.category, [])
    groups.get(f.category)!.push(f)
  }
  return groups
})

// 报告切换的请求序号：快速切换时丢弃过期响应，避免旧请求覆盖新选择。
// 序号随组件实例生命期递增（script setup 顶层），单实例场景安全；多实例需改为实例级状态。
let fieldsReqId = 0

async function onReportChange() {
  const myId = ++fieldsReqId
  ufaFields.value = []
  fieldsLoadError.value = false
  if (!selectedReportId.value) {
    expandedCategories.value = new Set()
    // 取消选择时若有在途请求，其 finally 因序号过期会跳过复位，需在此复位 loadingFields
    loadingFields.value = false
    return
  }
  loadingFields.value = true
  try {
    const fields = await listUfaFields(selectedReportId.value)
    if (myId !== fieldsReqId) return // 被后续切换覆盖，丢弃
    ufaFields.value = fields
    expandedCategories.value = new Set(fields.map(f => f.category))
  } catch (e: any) {
    if (myId !== fieldsReqId) return
    fieldsLoadError.value = true
    toast?.error?.(e?.response?.data?.message || '加载字段列表失败')
  } finally {
    // loadingFields 仅由最新请求负责复位
    if (myId === fieldsReqId) {
      loadingFields.value = false
    }
  }
}

function toggleCategory(category: string) {
  const next = new Set(expandedCategories.value)
  if (next.has(category)) next.delete(category)
  else next.add(category)
  expandedCategories.value = next
}

// ========== 中栏编辑器 ==========
const formulaText = ref('')
const formulaTextarea = ref<HTMLTextAreaElement | null>(null)
const validationResult = ref<{ valid: boolean; error: string | null; warnings: Array<Record<string, unknown>> } | null>(null)
const validating = ref(false)
// 公式未含 '='（如刚从字段树插入字段/输入途中）为正常中间态，仅提示不报错
const formulaIncomplete = ref(false)

const debouncedValidate = debounce(async () => {
  const formula = formulaText.value.trim()
  if (!formula) {
    validationResult.value = null
    formulaIncomplete.value = false
    return
  }
  // 中间态（无 '='）不触发后端校验，避免把插入字段等组合过程当硬错误展示
  if (!formula.includes('=')) {
    validationResult.value = null
    formulaIncomplete.value = true
    return
  }
  formulaIncomplete.value = false
  validating.value = true
  try {
    const result = await validateFormula(formula)
    validationResult.value = result
  } catch (e: any) {
    validationResult.value = { valid: false, error: e?.response?.data?.message || '校验失败', warnings: [] }
  } finally {
    validating.value = false
  }
}, 400)

watch(formulaText, () => {
  debouncedValidate()
})

function insertKey(field: UfaField) {
  const ta = formulaTextarea.value
  const insertText = `[${field.ufa_address}]`
  if (!ta) {
    formulaText.value += insertText
    return
  }
  const start = ta.selectionStart ?? formulaText.value.length
  const end = ta.selectionEnd ?? start
  const text = formulaText.value
  formulaText.value = text.slice(0, start) + insertText + text.slice(end)
  const newPos = start + insertText.length
  nextTick(() => {
    ta.focus()
    ta.setSelectionRange(newPos, newPos)
  })
}

// ========== 字段取值展示 ==========
// 从公式文本提取 [字段] 引用并与当前报告字段列表匹配，实时展示实际取值；
// 字段不存在 → not_found；字段存在但取值为空（numeric_value 为 null / raw_value 空白）→ empty_value
type FieldValueErrorKind = 'not_found' | 'empty_value'
interface FieldValueRow {
  name: string
  value: string
  error: FieldValueErrorKind | null
}

const fieldValueRows = computed<FieldValueRow[]>(() => {
  const refs: string[] = []
  for (const match of formulaText.value.matchAll(/\[([^\[\]]+)\]/g)) {
    const name = match[1].trim()
    if (name && !refs.includes(name)) refs.push(name)
  }
  return refs.map(name => {
    const field = ufaFields.value.find(f => f.ufa_address === name)
    const value = field?.raw_value?.trim() ?? ''
    let error: FieldValueErrorKind | null = null
    if (!field) {
      error = 'not_found'
    } else if (field.numeric_value === null || value === '') {
      // 注：numeric_value === null 作为 empty_value 条件，前提是 UFA 字段均为数值勾稽字段；
      // 若业务确认存在非数值字段（如文本型 UFA），应移除该子条件，仅以 raw_value 空白判定
      error = 'empty_value'
    }
    return { name, value, error }
  })
})

// ========== 右栏上：试算面板 ==========
const dryRunResult = ref<DryRunResponse | null>(null)
const dryRunLoading = ref(false)

const canDryRun = computed(() => !!selectedReportId.value && !!formulaText.value.trim())

async function handleDryRun() {
  if (!canDryRun.value) return
  dryRunLoading.value = true
  dryRunResult.value = null
  try {
    const result = await dryRunFormula(selectedReportId.value, formulaText.value.trim())
    dryRunResult.value = result
  } catch (e: any) {
    const detail = e?.response?.data?.detail
    const message =
      (typeof detail === 'string' ? detail : detail?.message) ||
      e?.response?.data?.message ||
      '试算失败'
    toast?.error?.(message)
  } finally {
    dryRunLoading.value = false
  }
}

// ========== 右栏下：批量校验 ==========
const batchText = ref('')
const batchSheet = ref(BATCH_SHEETS[0])
const batchResult = ref<BatchValidateResponse | null>(null)
const batchLoading = ref(false)
const batchInputLines = ref<string[]>([])

async function handleBatchValidate() {
  const lines = batchText.value
    .split('\n')
    .map(line => line.trim())
    .filter(line => line.length > 0)
  if (lines.length === 0) {
    toast?.error?.('请输入至少一条公式')
    return
  }
  batchLoading.value = true
  batchResult.value = null
  batchInputLines.value = lines
  try {
    const items = lines.map(formula => ({ formula, sheet: batchSheet.value }))
    const result = await batchValidate(items)
    batchResult.value = result
  } catch (e: any) {
    toast?.error?.(e?.response?.data?.message || '批量校验失败')
  } finally {
    batchLoading.value = false
  }
}

function exportBatchCsv() {
  if (!batchResult.value || batchResult.value.results.length === 0) return
  const rows = batchResult.value.results.map(r => {
    const formula = batchInputLines.value[r.index] ?? ''
    return [
      r.index,
      `"${String(formula).replace(/\r\n|\n|\r/g, ' ').replace(/"/g, '""')}"`,
      r.valid ? 'true' : 'false',
      `"${String(r.error ?? '').replace(/\r\n|\n|\r/g, ' ').replace(/"/g, '""')}"`,
    ]
  })
  const csv = ['index,formula,valid,error', ...rows.map(row => row.join(','))].join('\n')
  const blob = new Blob(['﻿' + csv], { type: 'text/csv;charset=utf-8;' })
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url
  a.download = `批量校验结果_${new Date().toISOString().slice(0, 10)}.csv`
  a.click()
  URL.revokeObjectURL(url)
}

function formulaForBatchResult(index: number) {
  return batchInputLines.value[index] ?? ''
}

function truncateFormula(formula: string, max = 40) {
  return formula.length > max ? formula.slice(0, max) + '...' : formula
}

function dryRunStatusClass(status: string) {
  if (status === 'pass') return 'tag-success'
  if (status === 'failed') return 'tag-danger'
  if (status === 'formula_parse_failed') return 'tag-warning'
  return 'tag-skip'
}

function dryRunStatusLabel(status: string) {
  if (status === 'pass') return '通过'
  if (status === 'failed') return '未通过'
  if (status === 'formula_parse_failed') return '解析失败'
  if (status === 'field_missing') return '字段缺失'
  return status
}

onMounted(() => {
  loadReports()
})

onUnmounted(() => {
  debouncedValidate.cancel()
})
</script>

<template>
  <div class="formula-editor-page">
    <div class="formula-editor-layout">
      <!-- 左栏：key 树 -->
      <div class="formula-panel panel-left">
        <div class="panel-header">
          <span class="panel-title">字段树</span>
        </div>
        <div class="panel-toolbar">
          <select v-model="selectedReportId" class="form-select report-select" :disabled="loadingReports" @change="onReportChange">
            <option value="">选择报告</option>
            <option v-for="report in reports" :key="report.id" :value="report.id">{{ reportLabel(report) }}</option>
          </select>
          <input v-model="keySearch" type="text" class="filter-input" placeholder="搜索 ufa_address..." />
        </div>
        <div class="panel-body key-tree-body">
          <div v-if="loadingFields" class="panel-empty">加载字段中...</div>
          <div v-else-if="groupedFields.size === 0" class="panel-empty">
            {{ selectedReportId ? '暂无匹配字段' : '请选择报告' }}
          </div>
          <div v-else class="key-tree">
            <div v-for="[category, fields] in groupedFields" :key="category" class="key-category">
              <div class="key-category-header" @click="toggleCategory(category)">
                <span class="key-toggle">{{ expandedCategories.has(category) ? '▼' : '▶' }}</span>
                <span class="key-category-name">{{ category }}</span>
                <span class="key-category-count">({{ fields.length }})</span>
              </div>
              <div v-if="expandedCategories.has(category)" class="key-category-children">
                <div
                  v-for="field in fields"
                  :key="field.ufa_address"
                  class="key-leaf"
                  :title="`${field.label} = ${field.raw_value}`"
                  @dblclick="insertKey(field)"
                >
                  {{ field.ufa_address }}
                </div>
              </div>
            </div>
          </div>
        </div>
      </div>

      <!-- 中栏：编辑器 -->
      <div class="formula-panel panel-middle">
        <div class="panel-header">
          <span class="panel-title">公式编辑</span>
        </div>
        <div class="panel-body editor-body">
          <textarea
            ref="formulaTextarea"
            v-model="formulaText"
            class="formula-textarea"
            placeholder="在此输入公式，例如：A = B + C"
          />
          <div class="validation-panel">
            <div v-if="validating" class="validation-hint">校验中...</div>
            <div v-else-if="!validationResult" class="validation-hint">
              {{ formulaIncomplete ? '公式尚未完整：需要 = 及其两侧的表达式，继续输入…' : '输入公式后将自动校验' }}
            </div>
            <div v-else-if="validationResult.valid" class="validation-success">
              <span class="validation-icon">✓</span>
              <span>公式格式正确</span>
            </div>
            <div v-else class="validation-error">
              <div><span class="validation-icon">✗</span> {{ validationResult.error || '公式校验未通过' }}</div>
            </div>
            <div v-if="validationResult && validationResult.warnings.length > 0" class="validation-warnings">
              <div v-for="(warning, idx) in validationResult.warnings" :key="idx" class="warning-item">
                <span class="validation-icon">⚠</span> {{ warning.message ?? JSON.stringify(warning) }}
              </div>
            </div>
          </div>

          <!-- 字段取值：公式中所有 [字段] 引用的实际取值；字段不存在 / 取值为空时分别提示对应错误 -->
          <div v-if="fieldValueRows.length > 0" class="field-values">
            <div class="field-values-title">字段取值</div>
            <div v-if="!selectedReportId" class="validation-hint">选择报告后展示字段取值</div>
            <div v-else-if="loadingFields" class="validation-hint">字段加载中...</div>
            <div v-else-if="fieldsLoadError" class="validation-hint">字段列表加载失败，请重新切换报告</div>
            <template v-else>
            <div v-for="row in fieldValueRows" :key="row.name" class="field-value-row">
              <span class="mono field-value-name" :title="row.name">{{ row.name }}</span>
              <span v-if="row.error === 'not_found'" class="field-value-error" role="alert">报告中未找到此字段</span>
              <span v-else-if="row.error === 'empty_value'" class="field-value-error" role="alert">本期未提取到值</span>
              <span v-else class="mono">= {{ row.value }}</span>
            </div>
            </template>
          </div>
        </div>
      </div>

      <!-- 右栏：试算 + 批量校验 -->
      <div class="formula-panel panel-right">
        <div class="right-section">
          <div class="panel-header">
            <span class="panel-title">公式试算</span>
          </div>
          <div class="panel-body">
            <button class="btn btn-primary" :disabled="!canDryRun || dryRunLoading" @click="handleDryRun">
              {{ dryRunLoading ? '试算中...' : '试算' }}
            </button>
            <div v-if="dryRunResult" class="dry-run-result">
              <div class="result-row">
                <span class="result-label">状态：</span>
                <span class="tag" :class="dryRunStatusClass(dryRunResult.status)">{{ dryRunStatusLabel(dryRunResult.status) }}</span>
              </div>
              <div class="result-row">
                <span class="result-label">左值：</span>
                <span class="mono">{{ dryRunResult.left_value ?? '—' }}</span>
              </div>
              <div class="result-row">
                <span class="result-label">右值：</span>
                <span class="mono">{{ dryRunResult.right_value ?? '—' }}</span>
              </div>
              <div class="result-row">
                <span class="result-label">差值：</span>
                <span class="mono">{{ dryRunResult.diff_value ?? '—' }}</span>
              </div>
              <div v-if="dryRunResult.missing_fields.length > 0" class="result-row">
                <span class="result-label">缺失字段：</span>
                <ul class="missing-fields">
                  <li v-for="f in dryRunResult.missing_fields" :key="f">{{ f }}</li>
                </ul>
              </div>
              <div v-if="dryRunResult.message" class="result-row">
                <span class="result-label">消息：</span>
                <span>{{ dryRunResult.message }}</span>
              </div>
            </div>
          </div>
        </div>

        <div class="right-section">
          <div class="panel-header">
            <span class="panel-title">批量校验</span>
          </div>
          <div class="panel-body">
            <div class="batch-toolbar">
              <select v-model="batchSheet" class="form-select">
                <option v-for="s in BATCH_SHEETS" :key="s" :value="s">{{ s }}</option>
              </select>
              <button class="btn btn-primary" :disabled="batchLoading" @click="handleBatchValidate">
                {{ batchLoading ? '校验中...' : '批量校验' }}
              </button>
            </div>
            <textarea
              v-model="batchText"
              class="batch-textarea"
              placeholder="每行输入一条公式，空行会自动跳过"
            />
            <div v-if="batchResult" class="batch-result">
              <div class="batch-summary">
                共 {{ batchResult.total }} 条，{{ batchResult.invalid_count }} 条未通过
                <button class="btn btn-sm" :disabled="batchResult.results.length === 0" @click="exportBatchCsv">导出结果 CSV</button>
              </div>
              <div class="table-container">
                <table class="data-table">
                  <thead>
                    <tr>
                      <th style="width: 50px;">行号</th>
                      <th>公式</th>
                      <th style="width: 60px;">结果</th>
                      <th>错误</th>
                    </tr>
                  </thead>
                  <tbody>
                    <tr v-for="r in batchResult.results" :key="r.index">
                      <td>{{ r.index + 1 }}</td>
                      <td :title="formulaForBatchResult(r.index)">{{ truncateFormula(formulaForBatchResult(r.index)) }}</td>
                      <td>
                        <span class="tag" :class="r.valid ? 'tag-success' : 'tag-danger'">{{ r.valid ? '✓' : '✗' }}</span>
                      </td>
                      <td :title="r.error || ''">{{ r.error || '—' }}</td>
                    </tr>
                  </tbody>
                </table>
              </div>
            </div>
          </div>
        </div>
      </div>
    </div>
  </div>
</template>

<style scoped>
.formula-editor-page {
  display: flex;
  flex-direction: column;
  height: 100%;
  min-height: 0;
}

.formula-editor-layout {
  display: flex;
  gap: 16px;
  flex: 1;
  min-height: 0;
  overflow: hidden;
}

.formula-panel {
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: var(--radius-md);
  display: flex;
  flex-direction: column;
  min-height: 0;
  overflow: hidden;
}

.panel-left {
  width: 280px;
  flex-shrink: 0;
}

.panel-middle {
  flex: 1;
  min-width: 0;
}

.panel-right {
  width: 380px;
  flex-shrink: 0;
  gap: 12px;
  padding-bottom: 12px;
}

.panel-header {
  padding: 12px 16px;
  border-bottom: 1px solid var(--border);
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-shrink: 0;
}

.panel-title {
  font-weight: 600;
  font-size: 14px;
  color: var(--text-main);
}

.panel-toolbar {
  padding: 12px;
  display: flex;
  flex-direction: column;
  gap: 8px;
  border-bottom: 1px solid var(--border);
  flex-shrink: 0;
}

.report-select {
  width: 100%;
}

.panel-body {
  flex: 1;
  min-height: 0;
  overflow: auto;
  padding: 12px;
}

.key-tree-body {
  padding: 0;
}

.panel-empty {
  padding: 40px 12px;
  text-align: center;
  color: var(--text-sub);
  font-size: 13px;
}

.key-tree {
  padding: 8px 0;
}

.key-category {
  margin-bottom: 4px;
}

.key-category-header {
  display: flex;
  align-items: center;
  gap: 6px;
  padding: 8px 12px;
  cursor: pointer;
  user-select: none;
  font-weight: 500;
  color: var(--text-main);
}

.key-category-header:hover {
  background: var(--bg-base);
}

.key-toggle {
  font-size: 10px;
  color: var(--text-sub);
  width: 12px;
  text-align: center;
}

.key-category-name {
  flex: 1;
}

.key-category-count {
  color: var(--text-sub);
  font-size: 12px;
}

.key-category-children {
  padding-left: 12px;
}

.key-leaf {
  padding: 6px 12px 6px 28px;
  font-family: 'SF Mono', 'Menlo', monospace;
  font-size: 12px;
  color: var(--text-main);
  cursor: pointer;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.key-leaf:hover {
  background: var(--bg-base);
}

.editor-body {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.formula-textarea {
  flex: 1;
  width: 100%;
  min-height: 160px;
  resize: none;
  font-family: 'SF Mono', 'Menlo', monospace;
  font-size: 13px;
  line-height: 1.6;
  padding: 12px;
  border: 1px solid var(--border);
  border-radius: var(--radius-md);
  outline: none;
}

.formula-textarea:focus {
  border-color: var(--primary);
}

.validation-panel {
  flex-shrink: 0;
  padding: 12px;
  border: 1px solid var(--border);
  border-radius: var(--radius-md);
  background: var(--bg-base);
  font-size: 13px;
}

.validation-hint {
  color: var(--text-sub);
}

.validation-success {
  color: var(--success);
  font-weight: 500;
}

.validation-error {
  color: var(--danger);
  font-weight: 500;
}

.validation-warnings {
  margin-top: 8px;
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.warning-item {
  color: var(--warning);
}

.validation-icon {
  margin-right: 4px;
}

.field-values {
  flex-shrink: 0;
  padding: 12px;
  border: 1px solid var(--border);
  border-radius: var(--radius-md);
  background: var(--bg-base);
  font-size: 13px;
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.field-values-title {
  font-weight: 600;
  color: var(--text-main);
}

.field-value-row {
  display: flex;
  gap: 8px;
  align-items: baseline;
}

.field-value-name {
  color: var(--text-main);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
  max-width: 60%;
}

.field-value-error {
  color: var(--danger);
  font-weight: 500;
}

.right-section {
  display: flex;
  flex-direction: column;
  min-height: 0;
  flex: 1;
  border-bottom: 1px solid var(--border);
}

.right-section:last-child {
  border-bottom: none;
}

.right-section .panel-body {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.batch-toolbar {
  display: flex;
  gap: 8px;
  align-items: center;
}

.batch-toolbar .form-select {
  flex: 1;
}

.batch-textarea {
  flex: 1;
  width: 100%;
  min-height: 100px;
  resize: none;
  font-family: 'SF Mono', 'Menlo', monospace;
  font-size: 13px;
  padding: 10px;
  border: 1px solid var(--border);
  border-radius: var(--radius-md);
  outline: none;
}

.batch-textarea:focus {
  border-color: var(--primary);
}

.dry-run-result {
  display: flex;
  flex-direction: column;
  gap: 8px;
  font-size: 13px;
}

.result-row {
  display: flex;
  gap: 8px;
  align-items: flex-start;
}

.result-label {
  color: var(--text-sub);
  flex-shrink: 0;
  min-width: 70px;
}

.missing-fields {
  margin: 0;
  padding-left: 16px;
  color: var(--danger);
}

.batch-result {
  display: flex;
  flex-direction: column;
  gap: 8px;
  min-height: 0;
  flex: 1;
}

.batch-summary {
  display: flex;
  justify-content: space-between;
  align-items: center;
  font-size: 13px;
  font-weight: 500;
  color: var(--text-main);
}

.table-container {
  flex: 1;
  overflow: auto;
  border: 1px solid var(--border);
  border-radius: var(--radius-md);
}

.data-table {
  width: 100%;
  border-collapse: collapse;
  font-size: 12px;
}

.data-table th,
.data-table td {
  padding: 8px 10px;
  border-bottom: 1px solid var(--border);
  text-align: left;
  white-space: nowrap;
}

.data-table th {
  background: var(--bg-base);
  font-weight: 600;
  color: var(--text-main);
  position: sticky;
  top: 0;
}

.data-table tbody tr:last-child td {
  border-bottom: none;
}

.mono {
  font-family: 'SF Mono', 'Menlo', monospace;
}

/* 仅保留与全局 components.css 定义不同的 tag-skip 覆盖 */
.tag-skip {
  background: #F3F4F6;
  color: #4B5563;
}
</style>
