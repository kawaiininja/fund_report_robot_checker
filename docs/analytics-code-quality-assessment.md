# 代码质量评估报告

**评估日期**：2026-06-15  
**评估范围**：当前工作区未提交变更（5 个文件，+771 / -118 行），重点为统计分析模块（`analytics` 路由 + 前端 Analytics/Dashboard/Issues 页面），并抽样对照项目约定与测试现状。  
**评估方式**：静态代码审查 + 后端 pytest + 前端 `npm run build`。  
**结论**：Analytics「阶段二」功能已基本打通，方向正确，但存在 **1 个可确认的运行时缺陷**、若干 **指标语义与 UI 行为不一致** 问题，以及 **测试覆盖明显不足**。当前不宜视为生产就绪。

---

## 总体评分（10 分制）

| 维度 | 得分 | 说明 |
|------|------|------|
| 功能完整性 | 7/10 | 新端点齐全，前端已对接大部分 API |
| 正确性 / 可靠性 | 5/10 | 存在确定 bug、指标定义偏差、UI 控件未生效 |
| 可维护性 | 5/10 | 路由文件膨胀、缺少 Schema/Service 分层、映射逻辑内联 |
| 性能 | 5/10 | 多处全表扫描 + N+1 + 内存聚合 |
| 测试覆盖 | 4/10 | 新端点几乎无测试，现有测试对 PG 依赖处理不当 |
| 规范一致性 | 6/10 | 前端 API 层未遵循 `mapXxx()` 约定 |
| **综合** | **5.5/10** | 可用作开发演示，需修复关键问题后再上线 |

**验证结果**：

- 后端：`168 passed, 1 failed`（失败用例与本次变更无关：`test_h1_h2_fix.py` 行数约束）
- 前端：`npm run build` 通过（类型检查 + 构建成功）
- 现有 `test_analytics.py`：5 个用例全部通过，但 **未覆盖新增端点**

**涉及文件**：

- `backend/app/routers/analytics.py`
- `frontend/src/api/analytics.ts`
- `frontend/src/views/AnalyticsView.vue`
- `frontend/src/views/DashboardView.vue`
- `frontend/src/views/IssuesView.vue`

---

## 严重问题（Critical）

### 1. `growth-timeline` 端点缺少 `SystemConfig` 导入 → 运行时 500

`growth_timeline` 使用了 `SystemConfig`，但文件顶部只导入了 `Report, AuditIssue, AuditSession, Rule, User, Fund`：

```python
# backend/app/routers/analytics.py L731-734
config_events = db.query(SystemConfig).filter(
    SystemConfig.key.like("changelog_%")
).all()
```

**影响**：Analytics 页调用 `getGrowthTimeline()` 时，`Promise.allSettled` 会静默失败，成长时间线永远为空。  
**修复成本**：低（补 import 即可）。

---

## 高优先级问题（High）

### 2. 季度筛选与 KPI 展示语义不一致

选择季度后，`summary` 的 **周期内指标**（自动通过率、平均用时、人机一致率、deltas）会按季度计算，但返回的 **`total_reports` / `saved_hours` / `danger_count` 仍是全库累计值**：

```python
# backend/app/routers/analytics.py L186-191
total_issues = db.query(AuditIssue).count()
total_reports = db.query(Report).count()
danger_issues = db.query(AuditIssue).filter(AuditIssue.severity == "danger").count()
```

前端却把 `total_reports` 展示为「累计审核」，并在 Hero 区与 KPI 卡中混用：

```typescript
// frontend/src/views/AnalyticsView.vue
kpiData.value.totalReports = s.total_reports || 0
kpiData.value.dangerIntercept = s.danger_count || 0
```

**影响**：用户选「2026 Q1」时，KPI 数字与筛选周期对不上，属于 **行为回归 / 误导性数据**。  
**建议**：API 区分 `period_reports` vs `total_reports`，或前端在选季度时只展示周期内字段。

### 3. 「严重问题拦截」KPI 字段含义错误

- UI 标签：**严重问题拦截**
- 实际绑定：`danger_count`（全库 danger 问题总数）
- 真正的拦截率：`intercept_rate`（已处理 danger / 全部 danger）

**影响**：主 KPI 数字与副标题「拦截度 X%」不是同一概念，业务方会误读。

### 4. 趋势图「7天 / 30天 / 90天」按钮未接入数据加载

`timeRange` 仅控制按钮高亮，**没有 `watch` 或点击后调用 `getTrend(days)`**：

```typescript
// frontend/src/views/AnalyticsView.vue
const timeRange = ref('30d')
// 按钮仅更新 timeRange，loadData() 固定 getTrend(30, quarterParam)
```

**影响**：UI 交互失效，用户以为切换了时间范围，实际数据不变。

### 5. `cost_savings.return_reduction_pct` 指标命名与计算不符

```python
return_rate = round((1 - danger_issues / total_issues) * 100) if total_issues > 0 else 0
```

前端展示为「退回修改 ↓X%」，但计算的是 **非 danger 问题占比**，与「退回修改率下降」无直接关系。  
**影响**：成本节约卡片数据缺乏业务可信度。

### 6. `human_machine_agree` 定义过于粗糙

以 `status == "已确认"` 占已处理问题的比例近似「人机一致率」，未比较机器原始判定与人工结论。  
**影响**：指标可能被运营/汇报场景误用；需在文档或 UI 上明确为「确认率」而非真一致率。

---

## 中优先级问题（Medium）

### 7. `issue_distribution` 全量加载到内存

```python
issue_rows = issues_query.all()
```

对每条 issue 在 Python 中分类聚合。数据量上万后会 **内存与响应时间** 明显恶化。  
**建议**：用 SQL `GROUP BY` + `CASE WHEN` 在库内聚合。

### 8. `rule_performance` N+1 查询

Top 20 规则每条再查一次 `Rule` 表（最多 20 次额外查询）。  
**建议**：一次 `JOIN Rule` 或 `IN` 批量取名称。

### 9. PostgreSQL 专有函数，测试与 SQLite 环境不兼容

`trend`、`validation-summary` 使用 `func.date_trunc`；`heatmap` 使用 `extract('dow', ...)`。  
现有测试对 trend **接受 500**：

```python
# backend/tests/test_analytics.py
assert resp.status_code in (200, 500)
```

**影响**：CI 若用 SQLite 无法真正验证趋势逻辑；本地开发若误连 SQLite 会间歇 500。

### 10. `dashboard.throughput_trend` 统计口径可疑

按 `Report.created_at` + 状态 ∈ {已完成, 审核完成, 待复核} 计数，而非 **完成时间**。新上传但仍待复核的报告会被算进「处理量」。  
**影响**：仪表盘趋势与真实吞吐可能偏差。

### 11. `robot_performance` 维度重复与评分启发式

`cross_document` 同时出现在「多源比对」和「跨文档」；评分 `max(50, 100 - hit_rate * 500)` 为硬编码启发式，缺少文档说明。  
**影响**：雷达图可展示但 **难以解释、难以审计**。

### 12. 前端 API 层违反项目约定

`frontend/src/api/analytics.ts` 直接返回 `res.data`（snake_case），无 `mapXxx()` 类型与转换；组件内大量 `s.total_reports`、`d.auto_pass` 直读。  
对比 `issue.ts` 的 `mapIssue()` 模式，analytics 模块 **不一致**，增加重构成本与类型风险。

### 13. `validation-summary` 端点无前端封装、无测试

后端已实现 `/analytics/validation-summary`，但 `analytics.ts` 无对应函数，属于 **孤立 API**。

### 14. 错误处理对用户不透明

`loadData()` 使用 `Promise.allSettled` 但不检查 `rejected` 项，也不 toast 提示；部分图表静默空白，排查困难。

### 15. 趋势图 SVG 缩放硬编码

Y 轴使用 `190 - d.count * 5`，当单日审核量 > ~36 时折线会 **溢出 viewBox**，大流量下图表失真。

### 16. `IssuesView` 路由 query 仅 mount 时读取

从 Dashboard 跳转 `/issues?severity=danger` 可用，但在 Issues 页内再次改 query **不会刷新筛选**（缺少 `watch(route.query)`）。

---

## 低优先级问题（Low）

| 问题 | 位置 | 说明 |
|------|------|------|
| 重复计算 `perf_score` | `summary()` L320-328 | 第一次赋值被立即覆盖，死代码 |
| 重复 `import datetime` | `dashboard()` L23 | 模块顶部已导入 |
| 未使用变量 `remaining_days` | `dashboard()` L113 | 信披窗口逻辑未完成 |
| `duration_delta_sec` 正负与 UI「up/down」 | AnalyticsView | 用时减少应为好事，但 delta 为正时显示 `up` 类，语义可能反直觉 |
| `formatQuarter('2026Q1')` | AnalyticsView | 依赖 `substring(5)`，对非标准格式脆弱 |
| `analytics.py` 单文件 ~850 行 | 后端 | 违反 Router 薄层原则，应抽到 `services/analytics.py` |
| 响应无 Pydantic Schema | 全部 analytics 端点 | 无契约文档、无响应校验 |
| 导出报表按钮 | AnalyticsView | 仅 `toast.success`，无真实导出逻辑（占位） |

---

## 架构与代码组织

### 当前结构 vs 项目约定

**当前**：

```
AnalyticsView.vue → analytics.ts → analytics.py Router → PostgreSQL
```

**项目约定**：

```
Vue 组件 → mapXxx + 类型 → Router → Service 层 → Pydantic Schema
```

### 优点

- 认证统一使用 `get_current_user`，无越权风险
- 前端去掉 mock 数据，改为真实 API，方向正确
- `safeDivide`、`Promise.allSettled` 体现一定防御性编程
- Dashboard → Issues 深链（`?severity=danger`）改善 UX

### 不足

- 业务逻辑、映射表、KPI 公式全部堆在 Router，难以单测与复用
- 前后端指标命名不对齐（如 `danger_count` vs `dangerIntercept`）
- 新功能与 AGENTS.md 中「API 层 mapXxx」规范脱节

---

## 测试覆盖缺口

| 端点 / 功能 | 现有测试 | 建议最低覆盖 |
|-------------|----------|--------------|
| `/analytics/dashboard` | ✅ 2 用例 | 保持 |
| `/analytics/summary` | ✅ 2 用例（仅 danger_rate） | 补充 quarter、新 KPI、deltas |
| `/analytics/trend` | ⚠️ 接受 500 | 应用 PG fixture 或抽象 date_trunc |
| `/analytics/issue-distribution` | ❌ | stacked_by_source、exclude_closed |
| `/analytics/heatmap` | ❌ | 矩阵维度、dow 映射 |
| `/analytics/robot-performance` | ❌ | 维度分数边界 |
| `/analytics/cost-savings` | ❌ | 常量计算 |
| `/analytics/growth-timeline` | ❌ | **应捕获 SystemConfig bug** |
| `/analytics/validation-summary` | ❌ | 筛选参数 |
| AnalyticsView 组件 | ❌ | 季度切换、timeRange、空数据 |

---

## 安全审查（简要）

| 项 | 结论 |
|----|------|
| 认证 | 所有 analytics 端点均需登录 ✅ |
| RBAC | 未做角色限制；统计类数据对所有登录用户可见 — 若需仅 admin/reviewer 可见，应补 `require_role` |
| 注入 | `fund_code`、日期参数经 ORM 过滤，无原始 SQL ✅ |
| 敏感数据 | 成本卡片暴露 `hourly_rate=550` 等业务假设，非安全问题但涉及商业参数硬编码 |

---

## 优先修复建议（按 ROI 排序）

1. **补 `SystemConfig` 导入**，并为 `growth-timeline` 增加冒烟测试
2. **统一 KPI 周期语义**（季度筛选 vs 累计值）
3. **修正 danger KPI 绑定**（count → intercept 或改标签）
4. **接通 timeRange → getTrend(days)**
5. **为 `issue_distribution` 改为 SQL 聚合**
6. **补全 `analytics.ts` 类型 + `mapAnalytics*()`**
7. **扩展 `test_analytics.py`**，覆盖新端点与新字段
8. **抽取 `services/analytics_metrics.py`**，Router 只做参数与响应

---

## 小结

本次变更完成了 Analytics 从 mock 到真实数据的 **重要一步**，Dashboard/Issues 的小改动（严重问题深链）合理且有效。但质量上仍处在「功能演示」阶段：**一个确定的生产级 bug**、多处 **指标与 UI 不一致**、以及 **测试与架构债务** 需要在合并前处理。

---

## 修复记录（2026-06-15）

依据 [`docs/analytics-fix-plan.md`](./analytics-fix-plan.md) 完成 Phase 0–4，关闭评估报告中 **Critical + High** 共 6 项。

### Phase 0 — 运行时缺陷

| 项 | 处理 |
|----|------|
| `growth-timeline` 缺少 `SystemConfig` 导入 | 已补 import；新增 `test_growth_timeline_empty` |

### Phase 1 — KPI 语义与前端交互

| 项 | 处理 |
|----|------|
| 季度 vs 累计混用 | API 新增 `period_reports` / `period_issues` / `period_danger_*`；Hero 用累计，KPI 卡用周期 |
| 「严重问题拦截」字段错误 | 绑定 `period_danger_handled` + `intercept_rate` |
| `timeRange` 未生效 | `watch(timeRange)` + `loadTrend()`；季度模式禁用 7/30/90 按钮 |
| 人机一致率命名 | 后端 `human_machine_confirm_rate`（保留 `human_machine_agree` 别名）；前端「人工确认率」 |
| 成本卡「退回修改率」 | 改为 `non_danger_ratio_pct`「非严重问题占比」 |
| 趋势图 SVG 缩放 | `trendMax` + `trendY()` 动态 Y 轴 |
| Issues 深链 | `IssuesView` 监听 `route.query.severity` |
| Dashboard camelCase | `s.dangerRate` |

### Phase 2 — 性能

| 项 | 处理 |
|----|------|
| `issue_distribution` 内存聚合 | 抽至 `analytics_classification.py`，SQL `case()` 聚合 |
| `rule_performance` N+1 | 单次 JOIN 查询 |
| `throughput_trend` 口径 | 按 `AuditSession.completed_at` 统计 |

### Phase 3 — 架构与规范

| 项 | 处理 |
|----|------|
| 后端分层 | `schemas/analytics.py` + `services/analytics_metrics.py` + 薄路由 |
| 前端 API 层 | `analytics.ts` 完整 TypeScript 类型 + 全部 `mapXxx()` |
| `robot_performance` 维度 | `cross_source` 仅归属「多源比对」 |
| 导出按钮 | `disabled` + tooltip「开发中」 |

### Phase 4 — 测试与 CI 兼容

| 项 | 处理 |
|----|------|
| SQLite `date_trunc` | 新增 `analytics_dates.day_bucket()`，trend / validation-summary 统一调用 |
| 测试扩展 | `test_analytics.py` **17 用例**（移除 `status_code in (200, 500)` 妥协） |
| RBAC | 未实施（待产品确认） |

### 修复后验证（2026-06-15）

| 检查项 | 结果 |
|--------|------|
| `pytest tests/test_analytics.py` | 17 passed |
| `pytest`（全量） | 180 passed，1 failed（`test_h1_h2_fix.py`，与 analytics 无关） |
| `npm run build` | 通过 |

### 修复后综合评分（估算）

| 维度 | 修复前 | 修复后 |
|------|--------|--------|
| 正确性 / 可靠性 | 5/10 | 8/10 |
| 可维护性 | 5/10 | 8/10 |
| 性能 | 5/10 | 7/10 |
| 测试覆盖 | 4/10 | 8/10 |
| 规范一致性 | 6/10 | 9/10 |
| **综合** | **5.5/10** | **8/10** |

**剩余待办（非阻塞）**：Analytics RBAC（reviewer 以上可见）、导出报表对接 export 服务、热力图 SQLite `extract(dow)` 口径文档化。
