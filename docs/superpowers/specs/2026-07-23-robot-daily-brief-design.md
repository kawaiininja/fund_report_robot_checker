# 审文机器人「生成今日简报」设计

日期：2026-07-23  
状态：已确认  

## 背景

审文对话面板（`RobotChatPanel.vue`）有四个固定快捷 chip。其中「与上期数据对比」目前与其它 chip 一样，把文案当普通用户消息发给 LLM，与「统计分析」页的审文绩效数据无关。

产品要求：将该 chip 替换为「生成今日简报」；点击后展示统计分析页「审文绩效 · 统计分析」的**精简摘要**（对齐 hero 口径），且使用**字面今日**时间窗、**确定性模板**（不走 LLM）。

## 目标与非目标

### 目标

1. Chip 文案：`与上期数据对比` → `生成今日简报`
2. 点击后在对话区展示今日审文绩效精简简报（Markdown）
3. 指标与 `GET /api/analytics/summary` 同源（扩展 `period=today`）
4. 不调用机器人 SSE / LLM

### 非目标

- 不嵌入图表、KPI 全卡、Top 规则等完整看板
- 不改统计分析页 UI / 默认筛选
- 不把简报持久化到机器人会话历史 DB（仅当前前端消息列表可见）
- 不润色文案、不编造数字

## 决策摘要

| 项 | 选择 |
|---|---|
| 展示粒度 | A：精简摘要（hero 行 + 绩效评级 + 一句洞察） |
| 时间范围 | A：字面今日（`00:00` → `now`） |
| 文案生成 | A：确定性模板，不走 LLM |
| 实现路径 | 扩展 `summary?period=today` + 前端拦截 chip 本地拼装 |

## 交互

1. 第四个快捷 chip 显示「生成今日简报」
2. 点击后：
   - 立即 push 用户消息：`生成今日简报`
   - `robotLoading = true`，请求 `GET /api/analytics/summary?period=today`
   - 成功：push assistant 消息（模板 Markdown）
   - 失败：push assistant 消息 `❌ 今日简报加载失败：…`
   - 结束：`robotLoading = false`
3. Network 中**不应**出现 `/api/robot/...` 聊天 SSE
4. 其它 chips 仍走 `sendRobotChat` → LLM

用户若手动输入「生成今日简报」：可选与 chip 同路径（推荐：**同路径拦截**，避免误走 LLM）。

## 数据接口

### 扩展 `GET /api/analytics/summary`

| 参数 | 说明 |
|---|---|
| `quarter` | 现有；如 `2026Q1` |
| `period` | 新增；仅支持 `today` |

约束：

- `period` 与 `quarter` **互斥**；同时传返回 **400**
- `period=today` 时：
  - `period_start` = 今日 00:00:00
  - `period_end` = `now`
  - 环比对照窗 = 昨日等长窗口（沿用现有 `period_days` 减法逻辑；今日窗口 `period_days` 至少按 1 处理，避免除零）
- KPI / 评级 / delta 计算公式不变，仅换时间窗
- `total_reports` 仍为全量累计；**简报文案使用 `period_reports` 作为「今日审核」**，不展示 `total_reports`

实现落点：

- `backend/app/services/analytics_metrics.py`：`period_bounds` / `compute_summary` 增加 `period`（或等价参数）
- `backend/app/routers/analytics.py`：查询参数校验与透传

### 前端 API

- `frontend/src/api/analytics.ts`：`getSummary` 增加可选 `period?: 'today'`

## 文案模板

由纯函数生成（建议路径：`frontend/src/views/analytics/formatDailyBrief.ts`）。

示意：

```markdown
📋 **今日简报（YYYY-MM-DD）**

审文绩效 · 统计分析（今日）
今日审核 {period_reports} 份 | 自动通过率 {auto_pass_rate}% | 严重问题拦截 {period_danger_handled} 条 | 节省 {saved_hours} 工时
绩效评级：**{perf_rating}**

💡 {insight}
```

洞察规则（确定性，非 LLM）：

- 优先使用 summary 的环比字段（如 `deltas.reports_delta_pct`、`auto_pass_rate`）拼一句中文
- 若 `period_reports == 0`：洞察写「今日暂无审核数据。」；评级可显示 `-`（若后端仍返回字母则以模板为准，推荐前端在零报告时强制 `-`）

日期用本地日历日（与后端「今日」同为运行环境本地时区；当前系统未统一 UTC，与现有 analytics 一致）。

## 组件与调用链

```
RobotChatPanel chip「生成今日简报」
  → auditStore.generateDailyBrief()  （或等价方法）
       → getSummary({ period: 'today' })
       → formatDailyBrief(summary)
       → robotMessages.push(user) + push(assistant)
```

也可在 panel 内处理；推荐放进 `stores/audit.ts`，与 `sendRobotChat` 并列，便于拦截手动输入同一文案。

## 错误处理

| 场景 | 行为 |
|---|---|
| 网络 / HTTP 错误 | assistant：`❌ 今日简报加载失败：{message}` |
| 今日零数据 | 仍成功渲染模板，文案标明暂无审核数据 |
| 并发连点 | 以 `robotLoading` 禁用发送；进行中忽略重复触发 |

## 测试

### 后端（`tests/test_analytics.py`）

- `period=today`：今日有报告时 `period_reports` 等字段符合预期
- `period=today`：无今日数据时返回合法结构（零值）
- `period=today` 与 `quarter` 同时传 → 400
- 默认无 `period` 行为不变（近 30 天）

### 前端

- `formatDailyBrief.spec.ts`：有数据 / 零数据 / 关键字段拼装
- Chip 文案断言（可选轻量）

## 验收清单

1. 对话面板第四个 chip 为「生成今日简报」
2. 点击后出现 user + assistant 简报
3. Network 有 `summary?period=today`，无 robot chat SSE
4. 简报数字与同次 summary 响应一致
5. 相关单测通过

## 改动文件清单

| 文件 | 改动 |
|---|---|
| `backend/app/services/analytics_metrics.py` | 今日时间窗 |
| `backend/app/routers/analytics.py` | `period` 参数与互斥校验 |
| `backend/tests/test_analytics.py` | 今日 / 互斥用例 |
| `frontend/src/api/analytics.ts` | `getSummary` 参数 |
| `frontend/src/views/analytics/formatDailyBrief.ts` | 新建模板函数 |
| `frontend/src/views/analytics/__tests__/formatDailyBrief.spec.ts` | 新建 |
| `frontend/src/stores/audit.ts` | `generateDailyBrief` + 可选文案拦截 |
| `frontend/src/components/RobotChatPanel.vue` | chip 文案与点击路径 |
