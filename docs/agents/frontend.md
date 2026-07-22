# 知识图谱 · 前端架构

[← 返回总览](README.md) | 相关：[后端模块](backend-modules.md) · [业务流程](business-flows.md)

> 路径根：`frontend/src/`。技术栈：Vue 3 + Vite + Pinia + Vue Router + axios + ECharts。

## 前端链路总图

```mermaid
graph LR
    MAIN["main.ts"] --> APP["App.vue<br/>根布局: 侧边栏/全局搜索<br/>RobotFab+RobotChatPanel/Toast"]
    APP --> ROUTER["router/index.ts<br/>beforeEach: JWT+角色守卫"]
    ROUTER --> VIEWS["views/ 页面"]
    VIEWS --> COMP["composables/<br/>逻辑复用"]
    VIEWS --> HELPERS["views/audit-workbench/<br/>纯函数助手"]
    COMP --> STORES["stores/ Pinia"]
    VIEWS --> STORES
    STORES --> API["api/*.ts"]
    COMP --> API
    API --> CLIENT["api/client.ts<br/>axios · baseURL=/api<br/>JWT 注入 · 401 自动刷新重试"]
    CLIENT --> BACKEND["FastAPI /api"]

    style CLIENT fill:#ffe0b2
```

## 路由表（Route → View → 权限）

| Path | View 文件 | 职责 | 权限 |
|---|---|---|---|
| `/login` | `LoginView.vue` | 登录 | 公开 |
| `/` → `/dashboard` | `DashboardView.vue` | KPI、工作流监控、扫描状态、机器人日记摘要 | 登录 |
| `/reports` | `ReportsView.vue` | 报告列表/筛选/分页/批量上传 | 登录 |
| `/audit`, `/audit/:reportId` | `AuditWorkbenchView.vue` | ★ 三栏审核工作台：文档树 + 内容查看 + 5 页签审核面板 | 登录 |
| `/issues` | `IssuesView.vue` | 全局问题列表/筛选/批量导出 | 登录 |
| `/docs` | `DocsView.vue` | 文档库 + 上传 | 登录 |
| `/rules` | `RulesView.vue` | 规则引擎页签：报告分类/数据提取/勾稽公式 | 登录 |
| `/formula-editor` → `/rules?tab=formulaEditor` | `FormulaEditorView.vue` | 公式编辑/dry-run/批量校验 | 登录 |
| `/knowledge-base` | `KnowledgeBaseView.vue` | 基金管理 + 报告模板管理页签 | 登录 |
| `/funds` → `/knowledge-base` | `FundsView.vue` | 基金独立页（亦内嵌于知识库） | 登录 |
| `/analytics` | `AnalyticsView.vue` | 图表/趋势/问题分布/成本节省 | 登录 |
| `/admin` | `AdminView.vue` | 用户管理/审计日志/扫描配置/系统配置 | **admin** |
| `/robot-diary` | `RobotDiaryView.vue` | 机器人工作日记全览 | 登录 |
| `/:pathMatch(.*)*` | `NotFoundView.vue` | 404 | 公开 |

角色等级（router 守卫）：`admin(4) > rule_admin(3) > reviewer(2) > auditor(1) = fund_accountant(1)`。

## 状态管理（Pinia Stores）

```mermaid
graph TB
    subgraph appStore["stores/app.ts — 全局 UI 状态"]
        A1["currentUser · sidebarCollapsed<br/>navItems · robotChat 状态"]
        A2["login · logout · initUser<br/>toggleSidebar · toggleRobotChat"]
    end
    subgraph auditStore["stores/audit.ts — 审核域状态"]
        B1["report · documentTree · contentHtml<br/>issues · auditRunning · auditStages<br/>robotMessages"]
        B2["loadReport · loadContent · loadIssues<br/>startAudit(轮询任务进度)<br/>handleIssue · sendRobotChat · resetState"]
    end
```

## 审核工作台（最复杂页面）内部图谱

```mermaid
graph TB
    WB["AuditWorkbenchView.vue"] --> UAW["composables/useAuditWorkbench.ts<br/>★ 中枢 composable"]
    UAW --> STORE["auditStore"]
    UAW --> APIR["api/report.ts"]
    UAW --> UI["UI 状态: 右栏页签/缩放/搜索<br/>文档树展开/问题选中/复核提交/下载"]
    WB --> CLS["auditPanelClassification.ts<br/>统一面板模型: text/data 分类<br/>镜像勾稽规则聚类<br/>issues/UFA/跨期/比对四源去重"]
    WB --> HL["highlight.ts<br/>DOM 高亮: focusIssueHighlight<br/>flashIssueTarget · scrollToHighlightTarget"]
    WB --> PRES["issuePresentation.ts<br/>来源/类型标签 · 勾稽字段解析"]
    WB --> MODAL1["SubmitReviewModal.vue"]
    WB --> MODAL2["VersionHistoryModal.vue"]
```

## 共享 Composables

| Composable | 职责 | 使用方 |
|---|---|---|
| `useAuditWorkbench.ts` | 工作台数据加载与 UI 状态 | `AuditWorkbenchView` |
| `usePageConfig.ts` | 页面模块加载、视图状态水合、防抖自动保存（409 冲突重试）、草稿 CRUD | `RulesView`, `KnowledgeBaseView`, `AdminView` |
| `useQuickPagination.ts` | 9 按钮快速分页器 | Reports / Docs / Admin / Issues / Funds / KnowledgeBase |

## API 传输层（api/client.ts）

- axios 实例：`baseURL: '/api'`，30s 超时。
- 请求拦截：从 localStorage 注入 `Bearer` JWT。
- 响应拦截：401 时排队失败请求 → 调 `/api/auth/refresh` → 重试；失败则跳 `/login`。

## 页面 → API 端点映射（关系边）

| 页面 | API 模块 | 后端端点（示例） |
|---|---|---|
| DashboardView | analytics, issue, report, robot, scan_task, scanner | `/analytics/dashboard`, `/issues`, `/reports`, `/robot/diary`, `/scan-tasks`, `/scanner/status` |
| ReportsView | report, accountData, auditData | `/reports`, `/reports/upload`, `/reports/{id}/download`, `/reports/{id}/account-files` |
| AuditWorkbenchView | report | `/reports/{id}/content`, `/reports/{id}/issues`, `/reports/{id}/audit`, `/reports/{id}/reconciliation-matrix`, `/reports/{id}/cross-period`, `/reports/{id}/ufa-reconciliations`, `/reports/{id}/submit-review`, `/tasks/{id}/progress` |
| IssuesView | issue | `/issues`, `/issues/{id}/status` |
| DocsView | report (doc 子集) | `/docs`, `/docs/upload`, `/docs/{id}/versions` |
| RulesView | accountExtractionRules, extractionRules, fundInfo, reconRules, pageConfig | `/account-extraction-rules`, `/extraction-rules`, `/fund-info`, `/recon-rules`, `/page-config/*` |
| FormulaEditorView | report, formulaEditor | `/recon-rules/validate`, `/formula-editor/batch-validate`, `/formula-editor/dry-run` |
| KnowledgeBaseView / FundsView | fund, issueLibrary, reportTemplate | `/funds`, `/funds/import`, `/issue-library`, `/report-templates` |
| AnalyticsView | analytics | `/analytics/{dashboard,summary,trend,issue-distribution,rule-performance,heatmap,robot-performance,cost-savings,...}` |
| AdminView | admin, pageConfig, scanner | `/admin/users`, `/admin/audit-logs`, `/admin/system-config`, `/scanner/*` |
| RobotDiaryView | robot | `/robot/diary` |
| LoginView | auth | `/auth/login`, `/auth/me`, `/auth/change-password` |

## 主要组件归属

| 组件 | 归属 | 职责 |
|---|---|---|
| `EChartWidget.vue` | Dashboard / Analytics | ECharts 封装（line/pie/bar/radar） |
| `RobotChatPanel.vue` + `RobotFab.vue` | App.vue 全局 | 可拖拽对话面板（走 `auditStore.sendRobotChat`）+ 悬浮按钮 |
| `ToastNotify.vue` | App.vue 全局 | `provide('toast')` 全局通知 |
| `modals/UploadModal.vue` | ReportsView | 多文件批量上传队列 |
| `modals/BatchExportModal.vue` | IssuesView | 两步批量导出配置 |
| `modals/UploadDocModal.vue` | DocsView | 单文档上传 |

## 已知事项

- `api/knowledgeBase.ts` 当前使用 localStorage mock，真实 `/knowledge-bases` 端点被注释（技术债）。
