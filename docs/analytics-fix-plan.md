# Analytics 模块修复方案

基于 [`docs/analytics-code-quality-assessment.md`](./analytics-code-quality-assessment.md)，按 **可独立合并、ROI 从高到低** 拆成 4 个阶段。预估总工作量：**3～5 人日**（含测试）。

---

## 目标与原则

| 原则 | 说明 |
|------|------|
| 先修 bug，再统一语义 | P0 保证端点不 500；P1 消除误导性 KPI |
| API 契约先行 | 后端字段含义写进 Schema，前端只消费 camelCase |
| 小步可测 | 每个 Phase 结束跑 `pytest` + `npm run build` |
| 不做大 bang 重构 | Service 层抽取与 Schema 放在 P3，不阻塞 P0/P1 |

---

## Phase 0：热修复（约 0.5h，必须最先合并）

### 0.1 修复 `growth-timeline` 500

**文件**：`backend/app/routers/analytics.py`

```python
# 修改 import 行
from ..models.models import Report, AuditIssue, AuditSession, Rule, User, Fund, SystemConfig
```

**测试**：`backend/tests/test_analytics.py` 新增：

```python
def test_growth_timeline_empty(self, client):
    resp = client.get("/api/analytics/growth-timeline")
    assert resp.status_code == 200
    assert "events" in resp.json()
```

**验收**：Analytics 页成长时间线不再静默为空；上述用例通过。

---

## Phase 1：指标语义与前端交互（约 1～1.5 人日，上线前必做）

### 1.1 统一 `summary` 周期字段（评估 #2）

**问题**：选季度时，周期指标与全库累计混用。

**方案**：扩展响应，**保留旧字段兼容**，新增明确语义的字段：

```python
# backend/app/schemas/analytics.py（新建）
class AnalyticsSummaryOut(BaseModel):
    # 全库累计（Hero「历史总计」可用）
    total_reports: int
    total_issues: int
    total_rules: int

    # 当前筛选周期内（quarter 或近 30 天）
    period_reports: int
    period_issues: int
    period_danger_count: int          # 周期内 danger 问题数
    period_danger_handled: int        # 周期内已处理 danger 数

    auto_pass_rate: float             # 基于 period
    avg_duration: str
    human_machine_confirm_rate: float # 改名，见 1.4
    saved_hours: int                  # 基于 period_reports * 1.54
    intercept_rate: float             # period_danger_handled / period_danger_count
    perf_rating: str
    analyst_equiv: float
    deltas: AnalyticsDeltasOut
    danger_rate: float                # 全库，保留
    danger_count: int                 # 全库 danger 总数，保留 deprecated 注释
```

**`summary()` 改动要点**：

- `period_*` 全部加 `created_at >= period_start AND < period_end`（Issue 用 `AuditIssue.created_at`，Report 用 `Report.created_at`）。
- `saved_hours = round(period_reports * 1.54)`，不再用全库 `total_reports`。
- `intercept_rate` 改为 **周期内**：`period_danger_handled / period_danger_count`。
- `danger_handled` 全局计数改为周期 scoped。

**前端** `AnalyticsView.vue`：

| UI 文案 | 绑定字段 | 规则 |
|---------|----------|------|
| 累计审核（Hero 历史） | `totalReports` | 始终 `total_reports` |
| KPI「本周期审核」 | 新 `periodReports` | 有 quarter 时展示周期；默认近 30 天 |
| 严重问题拦截 | `periodDangerHandled` | 主数字 = 周期内已处理 danger 数 |
| 拦截度 X% | `interceptRate` | 与主数字同一周期 |

**季度 vs 近 30 天**：下拉选「近30天」时，`period_*` 与现有默认逻辑一致；选 `2026Q1` 时全部按 `_parse_quarter` 范围计算。

---

### 1.2 修正「严重问题拦截」KPI（评估 #3）

**不改 UI 文案**，改数据绑定：

```typescript
// 修复前
kpiData.value.dangerIntercept = s.danger_count

// 修复后
kpiData.value.dangerIntercept = s.period_danger_handled  // 或 map 后的 camelCase
interceptRate.value = s.intercept_rate                   // 同周期
```

Hero 副标题「严重问题拦截 N 条」应与 KPI 卡主数字一致。

---

### 1.3 接通趋势图时间范围（评估 #4）

**文件**：`frontend/src/views/AnalyticsView.vue`

1. 抽取 `loadTrend()`，只请求趋势：

```typescript
const trendDaysMap: Record<string, number> = { '7d': 7, '30d': 30, '90d': 90 }

async function loadTrend() {
  const days = trendDaysMap[timeRange.value] ?? 30
  const quarterParam = selectedQuarter.value || undefined
  // 选季度时 trend 仍跟 quarter，忽略 days（与后端一致）
  const res = await getTrend(days, quarterParam)
  trendData.value = mapTrendPoints(res.data)
}
```

2. 增加 watch：

```typescript
watch(timeRange, () => loadTrend())
watch(selectedQuarter, () => loadData())  // 已有，保留
```

3. `loadData()` 内 trend 部分改为调用 `loadTrend()`。

4. **互斥规则（产品约定）**：
   - 选了 quarter → 趋势按 quarter，`7/30/90` 按钮 disabled 或 toast 提示「季度模式下按季度展示」。
   - 未选 quarter → `timeRange` 控制 `days` 参数。

**后端** `trend` 响应：当 `quarter` 存在时，返回 `period: "quarter"` + `days: null`，避免前端误解。

---

### 1.4 「人机一致率」短期处理（评估 #6）

**短期（本阶段）**：不改计算逻辑，**改展示名称**，避免误导：

- 后端字段重命名：`human_machine_agree` → `human_machine_confirm_rate`（旧字段保留 1 个版本 alias）。
- 前端 KPI 标签：`🤝 人机一致率` → `🤝 人工确认率`。
- 在 KPI tooltip 或副标题加说明：「已处理问题中标记为『已确认』的比例」。

**长期（Phase 3+）**：若 Issue 表有机器判定 vs 人工结论字段，再实现真一致率；否则不接此指标。

---

### 1.5 修正 `cost_savings` 指标（评估 #5）

**方案 A（推荐，最小改动）**：改 UI 文案，与计算对齐。

| 现文案 | 改为 |
|--------|------|
| 退回修改 ↓X% | 非严重问题占比 X% |

后端字段：`return_reduction_pct` → `non_danger_ratio_pct`（保留旧字段 deprecated）。

**方案 B（需业务输入）**：若有「报告退回修改」状态或 AuditLog 事件，按 **Report 状态回退次数** 计算真实退回率——需产品确认数据源，放入 Phase 4。

---

### 1.6 平均用时 delta 的 UI 语义（评估 Low #duration_delta）

后端约定不变：`duration_delta_sec = prev_avg - current_avg`（正数 = 变快）。

前端 `formatDelta` 对用时 KPI **反转好坏颜色**：

```typescript
function durationDeltaClass(sec: number): 'up' | 'down' {
  return sec >= 0 ? 'down' : 'up'  // 秒数减少显示绿色 down
}
```

---

### 1.7 `IssuesView` 路由 query 监听（评估 #16）

**文件**：`frontend/src/views/IssuesView.vue`

```typescript
watch(
  () => route.query.severity,
  (severity) => {
    if (typeof severity === 'string') {
      filters.value.severity = severity
      currentPage.value = 1
      loadIssues()
    }
  }
)
```

`onMounted` 中保留首次读取逻辑，或合并到 watch `{ immediate: true }`。

---

### Phase 1 验收清单

- [ ] 选 2026Q1 后，KPI「本周期审核」与 `period_reports` 一致
- [ ] 严重问题拦截主数字 = 周期内已处理 danger 数
- [ ] 点击 7/30/90 天，趋势图数据变化（未选 quarter 时）
- [ ] `pytest tests/test_analytics.py` 新增 `test_summary_with_quarter`
- [ ] `npm run build` 通过

---

## Phase 2：性能与 SQL 优化（约 1 人日）

### 2.1 `issue_distribution` 改为 SQL 聚合（评估 #7）

**新建**：`backend/app/services/analytics_classification.py`

- 将 `SOURCE_LABEL_MAP` / `ELEMENT_LABEL_MAP` / `CATEGORY_LABEL_MAP` 抽为模块常量。
- 用 SQLAlchemy `case()` 链实现 `_get_type_label` 等价逻辑：

```python
type_label = case(
    (AuditIssue.issue_source == "rule", "规则引擎"),
    (AuditIssue.issue_source == "data_validator", "数值比对"),
    # ...
    else_="其他",
)
rows = (
    base_q
    .outerjoin(Rule, ...)
    .with_entities(type_label.label("type"), AuditIssue.severity, func.count())
    .group_by(type_label, AuditIssue.severity)
    .all()
)
```

Python 侧只做「补全四个核心类型 + 排序」，不再 `.all()` 全表 issue。

**测试**：seed 10 条不同 source 的 issue，断言 `stacked_by_source` 计数。

---

### 2.2 `rule_performance` 消除 N+1（评估 #8）

```python
rows = (
    db.query(Rule.id, Rule.code, Rule.name, func.count(AuditIssue.id).label("hits"))
    .join(AuditIssue, AuditIssue.rule_id == Rule.id)
    .group_by(Rule.id, Rule.code, Rule.name)
    .order_by(func.count(AuditIssue.id).desc())
    .limit(20)
    .all()
)
```

---

### 2.3 `dashboard.throughput_trend` 口径（评估 #10）

**推荐口径**：按 **审核完成时间** 统计。

```python
# 优先 AuditSession.completed_at；无 session 时 fallback Report.updated_at
count = db.query(Report).join(AuditSession, ...).filter(
    AuditSession.completed_at >= day_start,
    AuditSession.completed_at < day_end,
).count()
```

若 Report 无可靠 `updated_at`，在 `AuditSession.completed_at` 上聚合；文档中注明统计定义。

---

### 2.4 趋势图 SVG 动态缩放（评估 #15）

**文件**：`AnalyticsView.vue`

```typescript
const trendMax = computed(() =>
  Math.max(1, ...trendData.value.map(d => Math.max(d.count, d.autoPass)))
)
function trendY(val: number) {
  return 190 - (val / trendMax.value) * 170  // 留 20px 底边距
}
```

模板中 `d.count * 5` 全部改为 `trendY(d.count)`。

---

## Phase 3：架构与规范对齐（约 1～1.5 人日，可与 Phase 2 并行）

### 3.1 后端分层

```
backend/app/
├── schemas/analytics.py          # 全部响应 DTO
├── services/
│   ├── analytics_metrics.py      # summary, trend, cost_savings, robot_performance
│   └── analytics_classification.py  # issue_distribution 映射与聚合
└── routers/analytics.py          # 仅参数解析 + Depends + return Schema
```

**迁移顺序**：

1. 抽 `_parse_quarter`、周期计算 → `analytics_metrics.period_bounds(quarter)`.
2. 移 `summary` / `trend` 业务逻辑。
3. Router 函数保持路径不变，避免前端改动。

---

### 3.2 前端 API 层（评估 #12、#13）

**文件**：`frontend/src/api/analytics.ts`

```typescript
export interface AnalyticsSummary {
  totalReports: number
  periodReports: number
  periodDangerHandled: number
  autoPassRate: number
  humanMachineConfirmRate: number
  interceptRate: number
  // ...
}

function mapAnalyticsSummary(raw: any): AnalyticsSummary { ... }

export async function getSummary(quarter?: string): Promise<AnalyticsSummary> {
  const res = await client.get('/analytics/summary', { params: ... })
  return mapAnalyticsSummary(res.data)
}

export async function getValidationSummary(params?: {
  fundCode?: string
  dateFrom?: string
  dateTo?: string
}): Promise<ValidationSummary> { ... }
```

**组件改造**：`AnalyticsView.vue` 只读 camelCase，删除 `s.total_reports` 等 snake_case。

---

### 3.3 `robot_performance` 维度去重（评估 #11）

| 维度 | categories（修正后） |
|------|------------------------|
| 多源比对 | `cross_source` only |
| 跨文档 | `cross_document` |
| 跨期 | `cross_period`, `period_comparison` |
| 文档内 | `in_document`, `internal` |
| 文字合规 | `text_compliance`, `compliance` |
| 表述匹配 | `expression_match`, `text_match` |

评分公式保留，在 Schema `description` 或 `docs/analytics-metrics.md` 写清：**命中率越低分越高，下限 50**。

---

### 3.4 低优先级清理（评估 Low）

| 项 | 操作 |
|----|------|
| 重复 `perf_score` | 删除 L320-325，只保留 `duration_score` 版本 |
| 重复 `import datetime` | 删除 `dashboard()` 内 import |
| `remaining_days` | 删除变量，或用于信披 UI「距下一窗口 N 天」 |
| `formatQuarter` | 改为 `/^(\d{4})Q([1-4])$/` 正则解析 |
| 导出报表按钮 | 短期 disabled + tooltip「开发中」；长期对接已有 export 服务 |

---

## Phase 4：测试与 CI 兼容（约 0.5～1 人日）

### 4.1 SQLite 测试兼容（评估 #9）

**文件**：`backend/tests/conftest.py` 或 `backend/app/services/analytics_dates.py`

```python
def day_bucket(col, dialect_name: str):
    if dialect_name == "postgresql":
        return func.date_trunc("day", col)
    # SQLite: strftime
    return func.strftime("%Y-%m-%d", col)
```

`trend` / `validation-summary` / `heatmap` 统一调用；**删除** `assert status_code in (200, 500)`。

---

### 4.2 扩展 `test_analytics.py`

| 用例 | 断言要点 |
|------|----------|
| `test_growth_timeline` | 200 + events 列表 |
| `test_summary_quarter_filter` | `period_reports` 只在 Q 内 |
| `test_summary_deltas` | deltas 字段存在且为数字 |
| `test_trend_auto_pass` | `auto_pass <= count` |
| `test_issue_distribution_stacked` | 4 核心类型始终存在 |
| `test_issue_distribution_exclude_closed` | exclude_closed=false 计数更大 |
| `test_rule_performance_no_n_plus_one` | 可用 query count mock 或结果结构 |
| `test_cost_savings_fields` | saved_hours、speedup_pct 范围 |
| `test_validation_summary_fund_filter` | fund_code 过滤 |

---

### 4.3 RBAC（可选，需产品确认）

若统计仅 admin/reviewer 可见：

```python
from ..core.rbac import require_role
current_user: User = Depends(require_role("reviewer"))
```

所有 `/analytics/*` 统一加；Dashboard 对 auditor 降级展示或 403。

---

## 实施顺序与依赖关系

```mermaid
flowchart TD
  P0[Phase 0: SystemConfig import + test] --> P1[Phase 1: KPI 语义 + 前端交互]
  P1 --> P1T[Phase 1 验收测试]
  P1T --> P2[Phase 2: SQL 聚合 + N+1 + SVG]
  P1T --> P3[Phase 3: Schema/Service/前端 mapXxx]
  P2 --> P4[Phase 4: 全量测试 + SQLite 兼容]
  P3 --> P4
  P4 --> SHIP[可合并 master]
```

| 阶段 | 预估 | 可独立 PR |
|------|------|-----------|
| Phase 0 | 0.5h | ✅ PR-1 hotfix |
| Phase 1 | 1～1.5d | ✅ PR-2 correctness |
| Phase 2 | 1d | ✅ PR-3 performance |
| Phase 3 | 1～1.5d | ✅ PR-4 refactor（可与 PR-3 并行） |
| Phase 4 | 0.5～1d | ✅ PR-5 tests（或并入各 PR） |

---

## 风险与决策点（实施前需确认）

1. **「累计审核」Hero 数字**：始终全库累计，还是随 quarter 变？建议 Hero 固定累计，KPI 卡展示周期。
2. **退回修改率**：改文案（方案 A）还是等真实数据源（方案 B）？
3. **人机一致率**：本阶段仅 rename 为「人工确认率」，还是暂缓展示？
4. **Analytics RBAC**：是否限制 reviewer 以上？
5. **`throughput_trend`**：以 `AuditSession.completed_at` 还是 Report 状态变更日志为准？

---

## 完成定义（Definition of Done）

- 评估报告中 **Critical + High** 共 6 项全部关闭
- `backend/tests/test_analytics.py` ≥ 15 个用例，无 `status_code in (200, 500)` 妥协
- `frontend/src/api/analytics.ts` 有完整 TypeScript 类型 + `mapXxx`
- `npm run build` 与 `pytest` 全绿
- 更新 `docs/analytics-code-quality-assessment.md` 末尾增加「修复记录」章节（可选）

---

## 关联文档

- 质量评估报告：[`docs/analytics-code-quality-assessment.md`](./analytics-code-quality-assessment.md)
- 项目约定：[`AGENTS.md`](../AGENTS.md)（API 层 mapXxx、Router → Service 分层）
