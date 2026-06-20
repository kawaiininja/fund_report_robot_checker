<script setup lang="ts">
/**
 * 产品管理（基金产品）
 * 从系统管理页 Tab 提升为一级菜单独立页面。
 * 包含：基金产品列表、搜索/筛选、分页、新增/编辑/删除、Excel 导入。
 */
import { ref, onMounted } from 'vue'
import { inject } from 'vue'
import { listFunds, createFund, updateFund, deleteFund, getFundFilters, importFunds } from '@/api/fund'
import type { FundItem, FundFilters as FundFiltersType } from '@/api/fund'
import { useQuickPagination } from '@/composables/useQuickPagination'

const toast: any = inject('toast')

// 产品管理
const FUND_PAGE_SIZE = 9
const funds = ref<FundItem[]>([])
const fundTotal = ref(0)
const fundPage = ref(1)
const fundSearch = ref('')
const fundTypeFilter = ref('')
const fundStageFilter = ref('')
const fundLoading = ref(false)
const fundFilters = ref<FundFiltersType>({ types: [], stages: [] })
const showFundFormModal = ref(false)
const editingFund = ref<Partial<FundItem> & { code: string; name: string; type: string } | null>(null)
const fundFormMode = ref<'add' | 'edit'>('add')
const fundSubmitting = ref(false)
const showDeleteConfirmModal = ref(false)
const deletingFund = ref<FundItem | null>(null)
const fundImporting = ref(false)
const fundFileInput = ref<HTMLInputElement | null>(null)

async function loadFunds() {
  fundLoading.value = true
  try {
    const data = await listFunds({
      search: fundSearch.value || undefined,
      type: fundTypeFilter.value || undefined,
      stage: fundStageFilter.value || undefined,
      page: fundPage.value,
      pageSize: FUND_PAGE_SIZE,
    })
    funds.value = data.items || []
    fundTotal.value = data.total || 0
    // 越界保护：若当前页超出总页数（如删除/筛选后），回退到最后一页
    const totalPages = Math.ceil(fundTotal.value / FUND_PAGE_SIZE) || 1
    if (fundPage.value > totalPages) {
      fundPage.value = totalPages
      const retry = await listFunds({
        search: fundSearch.value || undefined,
        type: fundTypeFilter.value || undefined,
        stage: fundStageFilter.value || undefined,
        page: fundPage.value,
        pageSize: FUND_PAGE_SIZE,
      })
      funds.value = retry.items || []
      fundTotal.value = retry.total || 0
    }
  } catch (e) {
    console.error('加载基金列表失败', e)
  } finally {
    fundLoading.value = false
  }
}

async function loadFundFilters() {
  try {
    fundFilters.value = await getFundFilters()
  } catch {
    fundFilters.value = { types: [], stages: [] }
  }
}

// 产品管理分页：复用 useQuickPagination composable（9 个连续页码按钮 + 可点击省略号）
const fundPageSizeRef = ref(FUND_PAGE_SIZE)
const { totalPages: fundTotalPages, pageNumbers: fundPageNumbers, goToPage: goToFundPage, handleGap: handleFundPageGap } = useQuickPagination({
  total: fundTotal,
  currentPage: fundPage,
  pageSize: fundPageSizeRef,
  loading: fundLoading,
  onLoad: () => loadFunds(),
})

function handleFundSearch() {
  fundPage.value = 1
  loadFunds()
}

function handleFundFilterChange() {
  fundPage.value = 1
  loadFunds()
}

function openAddFundModal() {
  fundFormMode.value = 'add'
  editingFund.value = { code: '', name: '', type: '' }
  showFundFormModal.value = true
}

function openEditFundModal(fund: FundItem) {
  fundFormMode.value = 'edit'
  editingFund.value = {
    id: fund.id,
    code: fund.code,
    name: fund.name,
    type: fund.type || '',
    stage: fund.stage || '',
    established_date: fund.established_date || '',
    last_operation_date: fund.last_operation_date || '',
  }
  showFundFormModal.value = true
}

async function handleFundSubmit() {
  if (!editingFund.value) return
  if (!editingFund.value.code || !editingFund.value.name) {
    toast?.error?.('基金代码和名称为必填项')
    return
  }
  fundSubmitting.value = true
  try {
    const payload = {
      code: editingFund.value.code,
      name: editingFund.value.name,
      type: editingFund.value.type || null,
      stage: (editingFund.value as any).stage || null,
      established_date: (editingFund.value as any).established_date || null,
      last_operation_date: (editingFund.value as any).last_operation_date || null,
    }
    if (fundFormMode.value === 'add') {
      await createFund(payload)
      toast?.success?.('基金产品新增成功')
    } else {
      await updateFund(editingFund.value.id!, payload)
      toast?.success?.('基金产品更新成功')
    }
    showFundFormModal.value = false
    loadFunds()
    loadFundFilters()
  } catch (e: any) {
    const msg = e?.response?.data?.detail || '操作失败'
    toast?.error?.(msg)
  } finally {
    fundSubmitting.value = false
  }
}

function openDeleteConfirm(fund: FundItem) {
  deletingFund.value = fund
  showDeleteConfirmModal.value = true
}

async function handleDeleteFund() {
  if (!deletingFund.value) return
  try {
    await deleteFund(deletingFund.value.id)
    toast?.success?.('删除成功')
    showDeleteConfirmModal.value = false
    deletingFund.value = null
    loadFunds()
    loadFundFilters()
  } catch (e: any) {
    const msg = e?.response?.data?.detail || '删除失败'
    toast?.error?.(msg)
  }
}

function handleImportClick() {
  fundFileInput.value?.click()
}

async function handleFundImport(event: Event) {
  const input = event.target as HTMLInputElement
  const file = input.files?.[0]
  if (!file) return

  fundImporting.value = true
  try {
    const result = await importFunds(file)
    toast?.success?.(`导入完成：新增 ${result.created} 条，更新 ${result.updated} 条，跳过 ${result.skipped} 条`)
    loadFunds()
    loadFundFilters()
  } catch (e: any) {
    const msg = e?.response?.data?.detail || '导入失败'
    toast?.error?.(msg)
  } finally {
    fundImporting.value = false
    input.value = ''
  }
}

onMounted(() => {
  loadFunds()
  loadFundFilters()
})
</script>

<template>
  <div class="funds-page">
    <div class="card">
      <div class="card-header fund-header">
        <span class="card-title">基金产品列表 ({{ fundTotal }})</span>
        <div class="fund-toolbar">
          <div class="fund-toolbar-left">
            <input
              v-model="fundSearch"
              class="fund-search-input"
              placeholder="搜索基金代码或名称..."
              @keydown.enter="handleFundSearch"
            />
            <select v-model="fundTypeFilter" class="fund-filter-select" @change="handleFundFilterChange">
              <option value="">全部类型</option>
              <option v-for="t in fundFilters.types" :key="t" :value="t">{{ t }}</option>
            </select>
            <select v-model="fundStageFilter" class="fund-filter-select" @change="handleFundFilterChange">
              <option value="">全部阶段</option>
              <option v-for="s in fundFilters.stages" :key="s" :value="s">{{ s }}</option>
            </select>
            <button class="btn btn-sm" @click="handleFundSearch">🔍 搜索</button>
          </div>
          <div class="fund-toolbar-right">
            <button class="btn btn-sm" :disabled="fundImporting" @click="handleImportClick">{{ fundImporting ? '⏳ 导入中...' : '📥 导入Excel' }}</button>
            <input ref="fundFileInput" type="file" accept=".xlsx,.xls" style="display: none;" @change="handleFundImport" />
            <button class="btn btn-sm btn-primary" @click="openAddFundModal">＋ 新增产品</button>
          </div>
        </div>
      </div>
      <div v-if="fundLoading" style="text-align: center; padding: 40px; color: var(--text-sub);">加载中...</div>
      <div v-else class="table-container">
        <table>
          <thead>
            <tr>
              <th style="width: 90px;">基金代码</th>
              <th>基金名称</th>
              <th style="width: 100px;">投资类型</th>
              <th style="width: 80px;">产品阶段</th>
              <th style="width: 100px;">成立日</th>
              <th style="width: 100px;">最后运作日</th>
              <th style="width: 110px;">操作</th>
            </tr>
          </thead>
          <tbody>
            <tr v-if="funds.length === 0">
              <td colspan="7" style="text-align: center; color: var(--text-sub); padding: 40px;">暂无基金产品数据</td>
            </tr>
            <tr v-for="fund in funds" :key="fund.id">
              <td><span class="mono">{{ fund.code }}</span></td>
              <td><span class="fund-name-cell" :title="fund.name">{{ fund.name }}</span></td>
              <td><span v-if="fund.type" class="tag tag-info">{{ fund.type }}</span><span v-else style="color: var(--text-sub);">—</span></td>
              <td>
                <span v-if="fund.stage === '已成立'" class="tag tag-success">{{ fund.stage }}</span>
                <span v-else-if="fund.stage === '已清盘' || fund.stage === '已终止'" class="tag tag-skip">{{ fund.stage }}</span>
                <span v-else-if="fund.stage" class="tag">{{ fund.stage }}</span>
                <span v-else style="color: var(--text-sub);">—</span>
              </td>
              <td><span class="mono">{{ fund.established_date || '—' }}</span></td>
              <td><span class="mono">{{ fund.last_operation_date || '—' }}</span></td>
              <td>
                <div class="action-btns">
                  <button class="btn btn-sm" @click="openEditFundModal(fund)">编辑</button>
                  <button class="btn btn-sm btn-danger-text" @click="openDeleteConfirm(fund)">删除</button>
                </div>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
      <div class="pagination pagination-fund">
        <div class="pagination-info">共 {{ fundTotal }} 条 / {{ fundTotalPages }} 页，每页 {{ FUND_PAGE_SIZE }} 条</div>
        <div class="pagination-controls">
          <button class="btn btn-sm" :disabled="fundPage <= 1 || fundLoading" @click="goToFundPage(fundPage - 1)">上一页</button>
          <template v-for="(p, idx) in fundPageNumbers" :key="idx">
            <span
              v-if="p === 'prev-gap' || p === 'next-gap'"
              class="pagination-ellipsis pagination-ellipsis-clickable"
              :title="p === 'prev-gap' ? '向前跳转' : '向后跳转'"
              tabindex="0"
              role="button"
              :aria-label="p === 'prev-gap' ? '向前跳转' : '向后跳转'"
              @click="handleFundPageGap(p as 'prev-gap' | 'next-gap')"
              @keydown.enter="handleFundPageGap(p as 'prev-gap' | 'next-gap')"
            >…</span>
            <button
              v-else
              class="btn btn-sm pagination-page-btn"
              :class="{ 'pagination-page-active': p === fundPage }"
              :disabled="fundLoading"
              @click="goToFundPage(p as number)"
            >{{ p }}</button>
          </template>
          <button class="btn btn-sm" :disabled="fundPage >= fundTotalPages || fundLoading" @click="goToFundPage(fundPage + 1)">下一页</button>
        </div>
      </div>
    </div>

    <!-- 产品新增/编辑弹窗 -->
    <div v-if="showFundFormModal" class="modal-overlay active" @click.self="showFundFormModal = false">
      <div class="modal" style="width: 520px;">
        <div class="modal-header">{{ fundFormMode === 'add' ? '📊 新增基金产品' : '✏️ 编辑基金产品' }}</div>
        <div class="modal-body" v-if="editingFund">
          <div class="form-row">
            <label class="form-label">基金代码 <span style="color: #EF4444;">*</span></label>
            <input v-model="editingFund.code" class="form-input" placeholder="如 000001" :disabled="fundFormMode === 'edit'" />
            <span v-if="fundFormMode === 'edit'" style="font-size: 11px; color: var(--text-sub);">基金代码创建后不可修改</span>
          </div>
          <div class="form-row">
            <label class="form-label">基金名称 <span style="color: #EF4444;">*</span></label>
            <input v-model="editingFund.name" class="form-input" placeholder="如 华夏成长混合" />
          </div>
          <div style="display: flex; gap: 12px;">
            <div class="form-row" style="flex: 1;">
              <label class="form-label">投资类型</label>
              <select v-model="editingFund.type" class="form-select">
                <option value="">请选择</option>
                <option v-for="t in fundFilters.types" :key="t" :value="t">{{ t }}</option>
                <option>股票型</option>
                <option>混合型</option>
                <option>债券型</option>
                <option>指数型</option>
                <option>货币型</option>
                <option>QDII</option>
                <option>FOF</option>
                <option>基金中基金</option>
                <option>REITS基金</option>
                <option>同业存单基金</option>
                <option>商品基金（黄金）</option>
                <option>另类投资</option>
              </select>
            </div>
            <div class="form-row" style="flex: 1;">
              <label class="form-label">产品阶段</label>
              <select v-model="editingFund.stage" class="form-select">
                <option value="">请选择</option>
                <option>已成立</option>
                <option>已清盘</option>
                <option>已终止</option>
              </select>
            </div>
          </div>
          <div style="display: flex; gap: 12px;">
            <div class="form-row" style="flex: 1;">
              <label class="form-label">产品成立日</label>
              <input v-model="editingFund.established_date" class="form-input" type="date" />
            </div>
            <div class="form-row" style="flex: 1;">
              <label class="form-label">最后运作日</label>
              <input v-model="editingFund.last_operation_date" class="form-input" type="date" />
            </div>
          </div>
        </div>
        <div class="modal-footer">
          <button class="btn" @click="showFundFormModal = false">取消</button>
          <button class="btn btn-primary" :disabled="fundSubmitting" @click="handleFundSubmit">{{ fundSubmitting ? '提交中...' : '确认' }}</button>
        </div>
      </div>
    </div>

    <!-- 删除确认弹窗 -->
    <div v-if="showDeleteConfirmModal" class="modal-overlay active" @click.self="showDeleteConfirmModal = false">
      <div class="modal" style="width: 400px;">
        <div class="modal-header">⚠️ 确认删除</div>
        <div class="modal-body">
          <div style="text-align: center; padding: 12px 0;">
            <div style="font-size: 14px; margin-bottom: 8px;">确定要删除以下基金产品吗？</div>
            <div v-if="deletingFund" style="font-weight: 600; color: #EF4444;">
              {{ deletingFund.code }} — {{ deletingFund.name }}
            </div>
            <div style="font-size: 12px; color: var(--text-sub); margin-top: 8px;">此操作不可恢复</div>
          </div>
        </div>
        <div class="modal-footer">
          <button class="btn" @click="showDeleteConfirmModal = false">取消</button>
          <button class="btn btn-danger" @click="handleDeleteFund">确认删除</button>
        </div>
      </div>
    </div>
  </div>
</template>

<style scoped>
.mono {
  font-family: 'SF Mono', 'Menlo', monospace;
  font-size: 12px;
}

.action-btns {
  display: flex;
  gap: 6px;
}

.form-row {
  display: flex;
  flex-direction: column;
  gap: 4px;
  margin-bottom: 12px;
}

.form-label {
  font-size: 12px;
  font-weight: 500;
  color: var(--text-sub);
}

.form-input,
.form-select {
  padding: 8px 12px;
  border: 1px solid var(--border);
  border-radius: 6px;
  font-size: 13px;
  outline: none;
  font-family: inherit;
  background: white;
}

.form-input:focus,
.form-select:focus {
  border-color: var(--primary);
  box-shadow: 0 0 0 3px rgba(99, 102, 241, 0.1);
}

.btn-danger {
  background: #EF4444;
  color: white;
  border-color: #EF4444;
}

.btn-danger:hover:not(:disabled) {
  background: #DC2626;
  border-color: #DC2626;
}

.btn-danger-text {
  color: #EF4444;
}

.btn-danger-text:hover:not(:disabled) {
  color: #DC2626;
  background: #FEF2F2;
}

.fund-header {
  align-items: flex-start;
  flex-wrap: wrap;
  gap: 12px;
}

.fund-toolbar {
  display: flex;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
}

.fund-toolbar-left,
.fund-toolbar-right {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.fund-search-input {
  width: 200px;
  padding: 4px 10px;
  border: 1px solid var(--border);
  border-radius: var(--radius-md);
  font-size: 12px;
  font-family: inherit;
  outline: none;
  background: white;
  height: 28px;
  box-sizing: border-box;
}

.fund-search-input:focus {
  border-color: var(--primary);
  box-shadow: 0 0 0 3px rgba(99, 102, 241, 0.1);
}

.fund-filter-select {
  padding: 4px 8px;
  border: 1px solid var(--border);
  border-radius: var(--radius-md);
  font-size: 12px;
  font-family: inherit;
  outline: none;
  background: white;
  height: 28px;
  max-width: 120px;
  box-sizing: border-box;
  cursor: pointer;
}

.fund-filter-select:focus {
  border-color: var(--primary);
}

/* 响应式：窄屏时工具栏整体换行，搜索区与按钮区各自堆叠 */
@media (max-width: 768px) {
  .fund-toolbar {
    width: 100%;
    flex-direction: column;
    align-items: stretch;
    gap: 8px;
  }

  .fund-toolbar-left,
  .fund-toolbar-right {
    width: 100%;
  }

  .fund-search-input {
    width: 100%;
    flex: 1;
  }
}

.fund-name-cell {
  display: inline-block;
  max-width: 360px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  vertical-align: middle;
}

.tag-success {
  background: #DCFCE7;
  color: #166534;
}

.tag-skip {
  background: #F3F4F6;
  color: #6B7280;
}

/* 产品管理分页 */
.pagination-fund {
  display: flex;
  justify-content: space-between;
  align-items: center;
  padding-top: 12px;
  border-top: 1px solid var(--border);
  margin-top: 8px;
}

.pagination-info {
  font-size: 12px;
  color: var(--text-sub);
}

.pagination-controls {
  display: flex;
  gap: 4px;
  align-items: center;
}

.pagination-page-btn {
  min-width: 32px;
  padding: 4px 8px;
  text-align: center;
  font-size: 12px;
}

.pagination-page-active {
  background: var(--primary);
  color: white;
  border-color: var(--primary);
  cursor: default;
}

.pagination-ellipsis {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-width: 24px;
  color: var(--text-sub);
  font-size: 12px;
  user-select: none;
}

.pagination-ellipsis-clickable {
  cursor: pointer;
  padding: 2px 4px;
  border-radius: 4px;
  transition: background 0.15s ease, color 0.15s ease;
}

.pagination-ellipsis-clickable:hover {
  background: var(--bg-base, #F3F4F6);
  color: var(--primary);
}
</style>
