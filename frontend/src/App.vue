<script setup lang="ts">
import { ref, watch, computed } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useAppStore } from '@/stores/app'
import { listReports } from '@/api/report'
import RobotFab from '@/components/RobotFab.vue'
import RobotChatPanel from '@/components/RobotChatPanel.vue'
import ToastNotify from '@/components/ToastNotify.vue'

const route = useRoute()
const router = useRouter()
const appStore = useAppStore()

const isLoginPage = computed(() => route.path === '/login')

// ---- 全局搜索 ----
const globalSearch = ref('')
const searchResults = ref<any[]>([])
const searchLoading = ref(false)
const showSearchDropdown = ref(false)

let searchTimer: ReturnType<typeof setTimeout> | null = null

watch(globalSearch, (val) => {
  if (searchTimer) clearTimeout(searchTimer)
  if (!val.trim()) {
    searchResults.value = []
    showSearchDropdown.value = false
    return
  }
  searchTimer = setTimeout(async () => {
    searchLoading.value = true
    showSearchDropdown.value = true
    try {
      const data = await listReports({ page: 1, pageSize: 10, fundCode: val.trim() })
      searchResults.value = (data.items || []).map((r: any) => ({
        id: r.id,
        title: `${r.fund?.name || '未知基金'} ${r.periodEnd || ''} ${r.reportType || ''}`,
        status: r.status,
        fundCode: r.fund?.code || '—',
      }))
    } catch {
      searchResults.value = []
    } finally {
      searchLoading.value = false
    }
  }, 300)
})

function goToResult(item: any) {
  globalSearch.value = ''
  showSearchDropdown.value = false
  router.push(`/audit?reportId=${item.id}`)
}

function handleSearchBlur() {
  setTimeout(() => { showSearchDropdown.value = false }, 200)
}
</script>

<template>
  <!-- 登录页：全屏独立布局，不受全局 .app flex 布局影响 -->
  <div v-if="isLoginPage" class="login-layout">
    <router-view />
  </div>

  <!-- 主应用布局 -->
  <div v-else class="app">
    <!-- 左侧侧边栏 -->
    <aside class="sidebar">
      <div class="robot-brand">
        <div class="r-avatar">🤖</div>
        <div>
          <div class="r-name">审文 · 数字员工</div>
          <div class="r-sub">● 在线 · 定期报告审核机器人</div>
        </div>
      </div>
      <nav class="nav-menu">
        <router-link
          v-for="item in appStore.navItems"
          :key="item.name"
          :to="item.path"
          class="nav-item"
          :class="{ active: route.path === item.path, separator: item.name === 'admin' }"
        >
          <span class="icon">{{ item.icon }}</span>
          <span>{{ item.title }}</span>
          <span v-if="item.badge" class="nav-badge">{{ item.badge }}</span>
        </router-link>
      </nav>
      <div class="sidebar-footer">
        <div>🔒 内网安全环境</div>
        <div style="margin-top: 4px;">V1.0.0 Build 20260503</div>
      </div>
    </aside>

    <!-- 主区域 -->
    <div class="main">
      <!-- 顶部栏 -->
      <header class="header">
        <div class="header-left">
          <div class="breadcrumb">首页 / <span>{{ (route.meta.title as string) || '仪表盘' }}</span></div>
          <div class="robot-status-pill" @click="appStore.toggleRobotChat" title="点击与审文对话">
            <div class="dot-avatar">🤖</div>
            <div class="p-text">审文 <small>正在审核 3 份</small></div>
          </div>
        </div>
        <div class="header-right">
          <div class="search-box">
            <input v-model="globalSearch" type="text" placeholder="搜索基金代码、报告名称..." @focus="globalSearch.trim() && (showSearchDropdown = true)" @blur="handleSearchBlur" />
            <div v-if="showSearchDropdown" class="search-dropdown">
              <div v-if="searchLoading" class="search-dropdown-item">搜索中...</div>
              <div v-else-if="searchResults.length === 0" class="search-dropdown-item">未找到相关报告</div>
              <template v-else>
                <div v-for="item in searchResults" :key="item.id" class="search-dropdown-item" @mousedown.prevent="goToResult(item)">
                  <span class="sdi-title">{{ item.title }}</span>
                  <span class="sdi-code">{{ item.fundCode }}</span>
                  <span class="tag tag-sm" :class="item.status === '审核完成' || item.status === '已完成' ? 'tag-success' : item.status === '审核中' ? 'tag-warning' : 'tag-info'">{{ item.status }}</span>
                </div>
              </template>
            </div>
          </div>
          <div class="system-status">
            <span class="status-dot success"></span> 估值系统正常
            <span class="status-dot success"></span> TA系统正常
            <span class="status-dot warning"></span> 指数行情系统延迟
          </div>
          <div class="user-info">
            <div class="avatar">{{ appStore.currentUser?.displayName?.[0] || '?' }}</div>
            <div>
              <div class="user-name">{{ appStore.currentUser?.displayName || '未登录' }}</div>
              <div class="user-role">{{ appStore.currentUser?.role || '' }}</div>
            </div>
          </div>
        </div>
      </header>

      <!-- 页面内容 -->
      <div class="content">
        <router-view />
      </div>
    </div>

    <!-- 审文悬浮组件 -->
    <RobotFab />
    <RobotChatPanel />
    <ToastNotify />
  </div>
</template>

<style scoped>
/* 登录页全屏布局 */
.login-layout {
  width: 100vw;
  height: 100vh;
}

.sidebar {
  width: var(--sidebar-width);
  background: var(--primary);
  color: white;
  display: flex;
  flex-direction: column;
  flex-shrink: 0;
}

.robot-brand {
  padding: 14px 16px;
  display: flex;
  align-items: center;
  gap: 10px;
  border-bottom: 1px solid rgba(255, 255, 255, 0.12);
  background: linear-gradient(135deg, rgba(99, 102, 241, 0.35), rgba(6, 182, 212, 0.25));
}

.robot-brand .r-avatar {
  width: 42px;
  height: 42px;
  border-radius: 12px;
  background: linear-gradient(135deg, #A78BFA, #6366F1);
  display: flex;
  align-items: center;
  justify-content: center;
  font-size: 22px;
  flex-shrink: 0;
  box-shadow: 0 0 0 2px rgba(255, 255, 255, 0.18), 0 0 14px rgba(167, 139, 250, 0.55);
  animation: robot-breath 3s ease-in-out infinite;
  position: relative;
}

.robot-brand .r-avatar::after {
  content: '';
  position: absolute;
  bottom: -2px;
  right: -2px;
  width: 10px;
  height: 10px;
  border-radius: 50%;
  background: #10B981;
  border: 2px solid var(--primary);
}

.robot-brand .r-name {
  font-size: 14px;
  font-weight: 600;
  color: white;
  line-height: 1.3;
}

.robot-brand .r-sub {
  font-size: 11px;
  color: #A5F3FC;
  margin-top: 3px;
}

@keyframes robot-breath {
  0%, 100% {
    box-shadow: 0 0 0 2px rgba(255, 255, 255, 0.18), 0 0 14px rgba(167, 139, 250, 0.55);
  }
  50% {
    box-shadow: 0 0 0 3px rgba(255, 255, 255, 0.24), 0 0 22px rgba(167, 139, 250, 0.9);
  }
}

.nav-menu {
  flex: 1;
  overflow-y: auto;
  padding: 8px 0;
}

.nav-item {
  padding: 10px 16px;
  cursor: pointer;
  display: flex;
  align-items: center;
  gap: 10px;
  transition: all 0.2s;
  border-left: 3px solid transparent;
  color: white;
  text-decoration: none;
}

.nav-item:hover {
  background: rgba(255, 255, 255, 0.1);
}

.nav-item.active {
  background: rgba(255, 255, 255, 0.15);
  border-left-color: white;
}

.nav-item.separator {
  margin-top: 8px;
  border-top: 1px solid rgba(255, 255, 255, 0.1);
  padding-top: 16px;
}

.nav-item .icon {
  width: 18px;
  text-align: center;
  font-size: 14px;
}

.nav-badge {
  margin-left: auto;
  background: var(--danger);
  color: white;
  font-size: 11px;
  padding: 1px 6px;
  border-radius: 10px;
}

.sidebar-footer {
  padding: 12px 16px;
  border-top: 1px solid rgba(255, 255, 255, 0.1);
  font-size: 11px;
  opacity: 0.7;
}

.header {
  height: var(--header-height);
  background: var(--surface);
  border-bottom: 1px solid var(--border);
  display: flex;
  align-items: center;
  padding: 0 24px;
  justify-content: space-between;
  flex-shrink: 0;
}

.header-left {
  display: flex;
  align-items: center;
  gap: 16px;
}

.breadcrumb {
  color: var(--text-sub);
  font-size: 13px;
}

.robot-status-pill {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 4px 12px 4px 4px;
  background: linear-gradient(135deg, #EEF2FF, #ECFEFF);
  border: 1px solid #C7D2FE;
  border-radius: 20px;
  font-size: 12px;
  cursor: pointer;
  transition: all 0.2s;
}

.robot-status-pill:hover {
  border-color: var(--robot);
  transform: translateY(-1px);
  box-shadow: 0 4px 12px rgba(99, 102, 241, 0.2);
}

.robot-status-pill .dot-avatar {
  width: 26px;
  height: 26px;
  border-radius: 50%;
  background: linear-gradient(135deg, #A78BFA, #6366F1);
  display: flex;
  align-items: center;
  justify-content: center;
  color: white;
  font-size: 14px;
}

.robot-status-pill .p-text {
  color: var(--robot);
  font-weight: 500;
}

.robot-status-pill .p-text small {
  color: var(--text-sub);
  font-weight: 400;
  margin-left: 4px;
}

.header-right {
  display: flex;
  align-items: center;
  gap: 16px;
}

.search-box {
  position: relative;
}

.search-box input {
  width: 240px;
  padding: 6px 12px 6px 32px;
  border: 1px solid var(--border);
  border-radius: 6px;
  font-size: 13px;
  outline: none;
  font-family: inherit;
}

.search-box::before {
  content: '🔍';
  position: absolute;
  left: 10px;
  top: 50%;
  transform: translateY(-50%);
  font-size: 12px;
}

.system-status {
  display: flex;
  align-items: center;
  gap: 6px;
  color: var(--text-sub);
  font-size: 12px;
}

.user-info {
  display: flex;
  align-items: center;
  gap: 8px;
  cursor: pointer;
}

.avatar {
  width: 32px;
  height: 32px;
  border-radius: 50%;
  background: var(--primary-light);
  color: white;
  display: flex;
  align-items: center;
  justify-content: center;
  font-weight: 600;
  font-size: 13px;
}

.user-name {
  font-weight: 500;
  font-size: 13px;
}

.user-role {
  font-size: 11px;
  color: var(--text-sub);
}

/* 搜索下拉 */
.search-box {
  position: relative;
}

.search-dropdown {
  position: absolute;
  top: 100%;
  left: 0;
  width: 360px;
  background: white;
  border: 1px solid var(--border);
  border-radius: 8px;
  box-shadow: 0 8px 24px rgba(0, 0, 0, 0.12);
  z-index: 1000;
  max-height: 320px;
  overflow-y: auto;
  margin-top: 4px;
}

.search-dropdown-item {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 10px 14px;
  font-size: 13px;
  cursor: pointer;
  border-bottom: 1px solid var(--border);
  transition: background 0.15s;
}

.search-dropdown-item:last-child {
  border-bottom: none;
}

.search-dropdown-item:hover {
  background: #F8FAFC;
}

.sdi-title {
  flex: 1;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.sdi-code {
  font-family: 'SF Mono', 'Menlo', monospace;
  font-size: 11px;
  color: var(--text-sub);
}

.tag-sm {
  font-size: 10px;
  padding: 1px 6px;
}
</style>
