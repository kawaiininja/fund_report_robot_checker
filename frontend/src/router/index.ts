import { createRouter, createWebHistory } from 'vue-router'
import { useAppStore } from '@/stores/app'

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
      meta: { title: '规则与知识库', icon: '📐' },
    },
    {
      path: '/analytics',
      name: 'Analytics',
      component: () => import('@/views/AnalyticsView.vue'),
      meta: { title: '统计报表', icon: '📈' },
    },
    {
      path: '/admin',
      name: 'Admin',
      component: () => import('@/views/AdminView.vue'),
      meta: { title: '系统管理', icon: '⚙️', requiredRole: 'admin' },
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
router.beforeEach((to, _from, next) => {
  const token = localStorage.getItem('access_token')

  // 公开页面不需要登录
  if (to.meta.public) {
    // 已登录用户访问 /login 时跳转首页
    if (to.path === '/login' && token) {
      next('/dashboard')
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

  // 角色检查
  const requiredRole = to.meta.requiredRole as string | undefined
  if (requiredRole) {
    try {
      const appStore = useAppStore()
      if (appStore.currentUser && appStore.currentUser.role !== requiredRole && appStore.currentUser.role !== 'admin') {
        next('/dashboard')
        return
      }
    } catch {
      // store 未初始化时忽略
    }
  }

  next()
})

export default router
