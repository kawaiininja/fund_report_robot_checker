# 知识图谱 · 统计分析页面

[← 返回总览](README.md) | 相关：[前端](frontend.md) · [后端模块](backend-modules.md) · [能力大模块](capability-modules.md) · [系统管理](admin-page.md)

> 侧边栏「统计分析」：审文绩效看板（KPI / 趋势 / 分布 / 雷达 / 热力 / 规则命中 / 成长线 / 成本节省）。
> 路由：`/analytics`。主文件：`frontend/src/views/AnalyticsView.vue`。
> 子目录：`frontend/src/views/analytics/`（卡片组件 + composable + CSV 导出）。

## 对照总图

```mermaid
graph TB
  AV["统计分析 /analytics<br/>AnalyticsView.vue"]

  AV --> HERO["hero 绩效总览"]
  AV --> KPI["kpi KPI 指标"]
  AV --> TREND["trend 审核量趋势"]
  AV --> SEV["severity 严重度分布"]
  AV --> RADAR["radar 能力雷达"]
  AV --> HEAT["heatmap 处理节奏热力图"]
  AV --> TOP["top_rules Top 规则排行"]
  AV --> TL["timeline 成长时间线"]
  AV --> COST["cost 节省人工成本"]

  AV --> TOOLS["页级工具<br/>季度筛选 · 模块显隐 · CSV 导出"]
  AV --> MOD["page_module_registry<br/>page_key=analytics"]
  AV --> CFG["usePageConfig<br/>_global.hiddenModules"]

  DATA["useAnalyticsData"] --> API["api/analytics.ts"]
  API --> BE["routers/analytics.py"]
  AV --> DATA

  style HERO fill:#e8f5e9
  style KPI fill:#e8f5e9
  style TREND fill:#e8f5e9
  style SEV fill:#e8f5e9
  style RADAR fill:#e8f5e9
  style HEAT fill:#e8f5e9
  style TOP fill:#e8f5e9
  style TL fill:#e8f5e9
  style COST fill:#e8f5e9
```

权限：登录即可进入（无额外 `requiredRole`）。

与 Dashboard 的边界：

| 页面 | 职责 |
|---|---|
| `/dashboard` | 运营总览 + **批量处理流程监控** + 扫描启停；消费 `GET /analytics/dashboard`（含 `pipeline`） |
| `/analytics` | 审文**绩效统计**看板；不消费 `dashboard` / `validation-summary` |

---

## 九大模块（page_module_registry）

模块 key 与种子数据对齐：`backend/scripts/seed_page_modules.py`（`page_key=analytics`）；前端常量见 `views/analytics/constants.ts`。

| sort | module_key | 显示名 | 组件 | 功能摘要 |
|---|---|---|---|---|
| 10 | `hero` | 绩效总览 | `AnalyticsView` 内联 | 累计审核 / 自动通过率 / 严重拦截 / 节省工时；绩效评级；季度选择器；模块面板入口；导出按钮 |
| 20 | `kpi` | KPI 指标 | `AnalyticsKpiGrid.vue` | 6 卡：本周期审核、自动通过率、平均用时、严重拦截、人工确认率、节省工时（含环比 delta） |
| 30 | `trend` | 审核量趋势 | `AnalyticsTrendCard.vue` | ECharts 折线；7/30/90 天切换；底部机器人洞察文案 |
| 40 | `severity` | 问题严重度分布 | `AnalyticsSeverityCard.vue` | 按来源堆叠 danger / warning / info |
| 50 | `radar` | 能力雷达 | `AnalyticsRadarCard.vue` | 审文能力多维雷达（默认：数值勾稽、文字审核、规则引擎、人工标注） |
| 60 | `heatmap` | 处理节奏热力图 | `AnalyticsHeatmapCard.vue` | 周一–周日 × 时段处理量热力 |
| 70 | `top_rules` | Top 规则排行 | `AnalyticsTopRulesCard.vue` | 规则编号 / 名称 / 命中次数 + 迷你柱 |
| 80 | `timeline` | 成长时间线 | `AnalyticsTimelineCard.vue` | 系统动态 / 里程碑；默认展示 5 条，可展开 |
| 90 | `cost` | 节省人工成本 | `AnalyticsCostSection.vue` | 累计节省工时、折合金额、交付提速、非严重问题占比 |

另有注册表占位模块 `_global`（sort 0，不渲染为卡片）：存用户「隐藏模块」偏好。

---

## 页级功能

### 1. 时间筛选

| 模式 | 行为 |
|---|---|
| 默认「近30天」 | `selectedQuarter=''`；趋势卡可切 7d / 30d / 90d |
| 季度 | 选项为最近 8 个季度（如 `2024Q1`）；选中后 `loadData` 全量重拉；趋势时间按钮锁定，提示「季度模式下趋势按所选季度展示」 |

实现：`useAnalyticsData.ts` 的 `selectedQuarter` / `timeRange` + `watch`。

### 2. 模块显隐与排序

```mermaid
flowchart LR
  REG["listModules(pageKey=analytics)"] --> MAP["mapRegistryToAnalyticsModules<br/>仅 is_active + 已知 key"]
  MAP --> VIS["resolveVisibleModules<br/>− hiddenModules"]
  VIS --> VIEW["v-if isVisible(key)"]
  TOGGLE["🧩 模块面板 toggle"] --> HIDDEN["_global.hiddenModules"]
  HIDDEN -->|usePageConfig 防抖落库| PC["/api/page-config"]
```

- Composable：`useAnalyticsModules.ts`
- 规则：至少保留 1 个可见模块；DB 拉取失败时用 `FALLBACK_ANALYTICS_MODULES`
- 面板组件：`AnalyticsModulePanel.vue`
- Admin「页面配置」可改注册表 `is_active` / `sort_order` / `display_name`

### 3. CSV 导出

- 函数：`exportAnalyticsCsv.ts` → `buildAnalyticsCsv` + `downloadAnalyticsCsv`
- 格式：UTF-8 BOM；列「模块 / 指标 / 值 / 备注」
- 内容：筛选范围、KPI+delta、洞察、趋势点、严重度、雷达、Top 规则、时间线、成本卡

---

## 数据链路

### 前端编排

| 文件 | 职责 |
|---|---|
| `useAnalyticsData.ts` | `Promise.allSettled` 并行拉数；生成 `aiInsight`；季度/天数 watch |
| `chartOptions.ts` | ECharts option 构建（trend / severity / radar / heatmap） |
| `moduleVisibility.ts` | 注册表 → 元数据；可见性纯函数 |
| `api/analytics.ts` | snake_case → camelCase（`mapXxx`） |

### 本页实际调用的 API

| 方法 | 路径 | 供哪个模块 |
|---|---|---|
| GET | `/api/analytics/summary` | hero、kpi |
| GET | `/api/analytics/trend` | trend（+ insight） |
| GET | `/api/analytics/issue-distribution` | severity |
| GET | `/api/analytics/rule-performance` | top_rules |
| GET | `/api/analytics/robot-performance` | radar |
| GET | `/api/analytics/heatmap` | heatmap |
| GET | `/api/analytics/cost-savings` | cost |
| GET | `/api/analytics/growth-timeline` | timeline |

后端：`backend/app/routers/analytics.py`；指标计算见 `services/analytics_metrics.py` 等。

### 同 Router、非本页消费

| 路径 | 实际消费方 |
|---|---|
| `GET /api/analytics/dashboard` | `DashboardView`（含 `pipeline` 五阶段） |
| `GET /api/analytics/validation-summary` | 校验汇总（非 AnalyticsView 主路径） |

---

## 实体关系（图谱边）

```mermaid
erDiagram
  AnalyticsView ||--o{ AnalyticsModule : renders
  AnalyticsModule ||--|| PageModuleRegistry : "module_key"
  AnalyticsView ||--|| useAnalyticsData : loads
  AnalyticsView ||--|| useAnalyticsModules : visibility
  useAnalyticsModules ||--|| usePageConfig : "_global.hiddenModules"
  useAnalyticsData ||--|| AnalyticsAPI : HTTP
  AnalyticsAPI ||--|| AnalyticsRouter : "/api/analytics/*"
  AnalyticsRouter ||--o{ AnalyticsMetricService : computes
```

| 边 | 含义 |
|---|---|
| `AnalyticsView → AnalyticsModule` | 九卡按 `isVisible(key)` 条件渲染 |
| `AnalyticsModule → PageModuleRegistry` | key / 显示名 / 排序 / 启停与种子表一致 |
| `useAnalyticsModules → usePageConfig` | 隐藏偏好持久化到 page-config |
| `useAnalyticsData → AnalyticsAPI` | 八路并行拉取绩效数据 |
| `AnalyticsRouter ↛ AnalyticsView`（dashboard） | dashboard 端点属运营看板，勿混为本页模块 |

---

## 成熟度与边界

| 项 | 状态 |
|---|---|
| 九模块 UI + ECharts | 已落地（P2 拆分卡片 / P3 注册表显隐） |
| CSV 导出 | 已落地 |
| 模块偏好持久化 | 已落地（`_global.hiddenModules`） |
| AI 洞察 | 前端规则文案（`generateInsight`），非 LLM 调用 |
| 与通道 A | 无关；本页统计审核结果与规则命中，不执行规则引擎 |

> **边界**：本页是**绩效只读看板**，不触发审核、不改 issue 状态。规则命中排行来自历史 issue / 规则性能统计，不等于 Rules 页的规则治理。
