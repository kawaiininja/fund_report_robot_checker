import { createRouter, createWebHistory } from 'vue-router'
import { useAppStore } from '@/stores/app'
import { sanitizeInternalRedirect } from '@/utils/redirect'

/** 解码 JWT payload，检查 exp 是否已过期。无效/过期返回 true */
function isTokenExpired(token: string): boolean {
  try {
    const parts = token.split('.')
    if (parts.length !== 3) return true
    const base64 = parts[1].replace(/-/g, '+').replace(/_/g, '/')
    const padded = base64.padEnd(Math.ceil(base64.length / 4) * 4, '=')
    const payload = JSON.parse(atob(padded))
    if (typeof payload.exp !== 'number') return true
    return payload.exp * 1000 < Date.now()
  } catch {
    return true
  }
}

const router = createRouter({
  history: createWebHistory(),
  routes: [
    {
      path: '/',
      redirect: '/dashboard',
    },
    {
      path: '/login',
      name: 'Login',
      component: () => import('@/views/LoginView.vue'),
      meta: { title: '登录', public: true },
    },
    {
      path: '/dashboard',
      name: 'Dashboard',
      component: () => import('@/views/DashboardView.vue'),
      meta: { title: '首页仪表盘', icon: '📊' },
    },
    {
      path: '/reports',
      name: 'Reports',
      component: () => import('@/views/ReportsView.vue'),
      meta: { title: '报告中心', icon: '📁' },
    },
    {
      path: '/audit',
      name: 'Audit',
      component: () => import('@/views/AuditWorkbenchView.vue'),
      meta: { title: '审核工作台', icon: '🔍' },
    },
    {
      path: '/audit/:reportId',
      name: 'AuditReport',
      component: () => import('@/views/AuditWorkbenchView.vue'),
      meta: { title: '审核工作台', icon: '🔍' },
    },
    {
      path: '/issues',
      name: 'Issues',
      component: () => import('@/views/IssuesView.vue'),
      meta: { title: '问题中心', icon: '⚠️' },
    },
    {
      path: '/docs',
      name: 'Docs',
      component: () => import('@/views/DocsView.vue'),
      meta: { title: '文档库', icon: '📚' },
    },
    {
      path: '/rules',
      name: 'Rules',
      component: () => import('@/views/RulesView.vue'),
      meta: { title: '规则引擎', icon: '📐' },
    },
    {
      path: '/formula-editor',
      redirect: { path: '/rules', query: { tab: 'formulaEditor' } },
    },
    {
      path: '/capabilities',
      name: 'CapabilityCenter',
      component: () => import('@/views/CapabilityCenterView.vue'),
      meta: { title: '能力中心', icon: '🧩', requiredRole: 'admin' },
    },
    {
      path: '/knowledge-base',
      name: 'KnowledgeBase',
      component: () => import('@/views/KnowledgeBaseView.vue'),
      meta: { title: '知识库管理', icon: '🧠' },
    },
    {
      path: '/funds',
      redirect: '/knowledge-base',
    },
    {
      path: '/analytics',
      name: 'Analytics',
      component: () => import('@/views/AnalyticsView.vue'),
      meta: { title: '统计分析', icon: '📈' },
    },
    {
      path: '/admin',
      name: 'Admin',
      component: () => import('@/views/AdminView.vue'),
      meta: { title: '系统管理', icon: '⚙️', requiredRole: 'admin' },
    },
    {
      path: '/robot-diary',
      name: 'RobotDiary',
      component: () => import('@/views/RobotDiaryView.vue'),
      meta: { title: '审文工作日记', icon: '📓' },
    },
    {
      path: '/:pathMatch(.*)*',
      name: 'NotFound',
      component: () => import('@/views/NotFoundView.vue'),
      meta: { title: '页面不存在', public: true },
    },
  ],
})

// 路由守卫
router.beforeEach(async (to, _from, next) => {
  const token = localStorage.getItem('access_token')

  // 公开页面不需要登录
  if (to.meta.public) {
    // 已登录用户访问 /login 时跳转首页
    if ((to.name === 'Login' || to.path.toLowerCase() === '/login') && token && !isTokenExpired(token)) {
      next(sanitizeInternalRedirect(to.query.redirect))
      return
    }
    next()
    return
  }

  // 需要登录但没 token → 跳转登录
  if (!token) {
    next({ path: '/login', query: { redirect: to.fullPath } })
    return
  }

  // Token 存在但已过期 → 清除并跳转登录
  if (isTokenExpired(token)) {
    localStorage.removeItem('access_token')
    localStorage.removeItem('refresh_token')
    next({ path: '/login', query: { redirect: to.fullPath } })
    return
  }

  // 角色检查
  const requiredRole = to.meta.requiredRole as string | undefined
  if (requiredRole) {
    const ROLE_HIERARCHY: Record<string, number> = { admin: 4, rule_admin: 3, reviewer: 2, auditor: 1, fund_accountant: 1 }
    try {
      const appStore = useAppStore()
      // 冷加载/刷新角色受保护页面时先等待 initUser 完成，避免 /admin <-> /login?redirect=/admin 死循环
      if (!appStore.currentUser) {
        await appStore.initUser()
      }
      if (!appStore.currentUser) {
        if (localStorage.getItem('access_token')) {
          next('/dashboard')
        } else {
          next({ path: '/login', query: { redirect: to.fullPath } })
        }
        return
      }
      const userLevel = ROLE_HIERARCHY[appStore.currentUser.role] || 0
      const requiredLevel = ROLE_HIERARCHY[requiredRole] || 0
      if (userLevel < requiredLevel) {
        next('/dashboard')
        return
      }
    } catch {
      // store 未初始化时：若仍有 token 则安全回退 /dashboard 防止与 /login 回跳成环
      if (localStorage.getItem('access_token')) {
        next('/dashboard')
      } else {
        next({ path: '/login', query: { redirect: to.fullPath } })
      }
      return
    }
  }

  next()
})

export default router
