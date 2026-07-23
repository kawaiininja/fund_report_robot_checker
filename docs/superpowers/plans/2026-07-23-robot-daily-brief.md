# 审文机器人「生成今日简报」Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 将审文对话第四个快捷 chip 从「与上期数据对比」改为「生成今日简报」，点击后用确定性模板展示今日审文绩效精简摘要（不走 LLM）。

**Architecture:** 扩展 `GET /api/analytics/summary?period=today` 复用现有 KPI/评级公式；前端 `sendRobotChat` 拦截文案「生成今日简报」，拉 summary 后经 `formatDailyBrief` 拼 Markdown 写入 `robotMessages`。

**Tech Stack:** FastAPI、SQLAlchemy、pytest；Vue 3 + Pinia + Vitest；现有 `api/analytics.ts` camelCase 映射。

**Spec:** `docs/superpowers/specs/2026-07-23-robot-daily-brief-design.md`

## Global Constraints

- 仓库根：`/Users/amonmiao/Desktop/数字员工`
- 后端命令在 `backend/`；前端命令在 `frontend/`
- **不走 LLM / robot SSE**；简报不落机器人会话历史 DB
- `period` 与 `quarter` 互斥；`period` 仅允许 `today`
- 今日窗口：`today 00:00` → `now`；`period_days` 固定为 `1`（避免 `(end-start).days == 0` 时误用 30）
- 简报用 `period_reports`，不用 `total_reports`
- 零报告时前端评级显示 `-`，洞察「今日暂无审核数据。」
- 手动输入「生成今日简报」与 chip **同一拦截路径**
- 提交风格：`feat(analytics):` / `feat(robot):` / `test(...)` / `docs(...)`
- 工作区可能已有未提交的 analytics / robot 改动：只 stage 本任务相关文件，勿把无关改动打进同一 commit

## File Map

| 文件 | 职责 |
|------|------|
| `backend/app/services/analytics_metrics.py` | `period_bounds` / `compute_summary` 支持 `period="today"` |
| `backend/app/routers/analytics.py` | `summary` 增加 `period`；互斥与非法值 400 |
| `backend/tests/test_analytics.py` | today / 互斥 / 非法 period 用例 |
| `frontend/src/api/analytics.ts` | `getSummary` 支持 `{ period: 'today' }` |
| `frontend/src/views/analytics/useAnalyticsData.ts` | 适配 `getSummary` 新签名 |
| `frontend/src/views/analytics/formatDailyBrief.ts` | summary → Markdown |
| `frontend/src/views/analytics/__tests__/formatDailyBrief.spec.ts` | 模板单测 |
| `frontend/src/stores/audit.ts` | 拦截文案 + `generateDailyBrief` |
| `frontend/src/components/RobotChatPanel.vue` | chip 文案替换 |

---

### Task 1: Backend — `period=today` for summary

**Files:**
- Modify: `backend/app/services/analytics_metrics.py`
- Modify: `backend/app/routers/analytics.py`
- Test: `backend/tests/test_analytics.py`

**Interfaces:**
- Consumes: existing `compute_summary` KPI 逻辑
- Produces:
  - `period_bounds(quarter, now=None, *, period=None) -> tuple[datetime, datetime, int, datetime | None]`
  - `compute_summary(db, quarter=None, period=None) -> dict`
  - `GET /api/analytics/summary?period=today`

- [ ] **Step 1: Write the failing tests**

在 `backend/tests/test_analytics.py` 的 `TestSummary` 类末尾追加：

```python
    def test_summary_period_today_empty(self, client):
        """period=today 空库返回合法零值"""
        resp = client.get("/api/analytics/summary", params={"period": "today"})
        assert resp.status_code == 200
        data = resp.json()
        assert data["period_reports"] == 0
        assert data["period_danger_handled"] == 0
        assert "perf_rating" in data
        assert "deltas" in data

    def test_summary_period_today_counts_today_only(self, client, db):
        """period=today 只统计今日创建的报告"""
        fund = seed_fund(db)
        today_r = seed_report(db, fund, status="审核完成")
        yesterday_r = seed_report(db, fund, status="审核完成")
        now = datetime.now()
        today_r.created_at = now.replace(hour=10, minute=0, second=0, microsecond=0)
        yesterday_r.created_at = (now - timedelta(days=1)).replace(
            hour=10, minute=0, second=0, microsecond=0
        )
        db.add_all([today_r, yesterday_r])
        db.commit()

        resp = client.get("/api/analytics/summary", params={"period": "today"})
        assert resp.status_code == 200
        assert resp.json()["period_reports"] == 1

    def test_summary_period_and_quarter_conflict(self, client):
        """period 与 quarter 同时传返回 400"""
        resp = client.get(
            "/api/analytics/summary",
            params={"period": "today", "quarter": "2026Q1"},
        )
        assert resp.status_code == 400

    def test_summary_period_invalid(self, client):
        """非法 period 返回 400"""
        resp = client.get("/api/analytics/summary", params={"period": "week"})
        assert resp.status_code == 400
```

- [ ] **Step 2: Run tests to verify they fail**

Run:

```bash
cd backend && pytest tests/test_analytics.py::TestSummary::test_summary_period_today_empty tests/test_analytics.py::TestSummary::test_summary_period_today_counts_today_only tests/test_analytics.py::TestSummary::test_summary_period_and_quarter_conflict tests/test_analytics.py::TestSummary::test_summary_period_invalid -v
```

Expected: FAIL（`period` 未被识别或仍统计近 30 天 / 无 400）

- [ ] **Step 3: Implement `period_bounds` + `compute_summary`**

在 `analytics_metrics.py` 将 `period_bounds` / `compute_summary` 改为：

```python
def period_bounds(
    quarter: str | None,
    now: datetime | None = None,
    *,
    period: str | None = None,
) -> tuple[datetime, datetime, int, datetime | None]:
    """返回 (period_start, period_end, period_days, quarter_start_or_none)

    period="today"：今日 00:00 → now，period_days 固定为 1。
    quarter 与 period 的互斥由路由层校验；本函数若同时收到二者，优先 quarter。
    """
    now = now or datetime.now()
    today_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    q_start, q_end = parse_quarter(quarter)
    if q_start and q_end:
        period_start, period_end = q_start, q_end
        period_days = (period_end - period_start).days or 1
        return period_start, period_end, period_days, q_start
    if period == "today":
        return today_start, now, 1, None
    period_start = today_start - timedelta(days=30)
    period_end = now
    period_days = (period_end - period_start).days or 30
    return period_start, period_end, period_days, None


def compute_summary(
    db: Session,
    quarter: str | None = None,
    period: str | None = None,
) -> dict:
    """统计 KPI 摘要（含自动通过率、平均审核用时、人工确认率、环比 delta）"""
    now = datetime.now()
    period_start, period_end, period_days, _ = period_bounds(
        quarter, now, period=period
    )
    # ... 其余函数体保持不变，仍使用 period_start / period_end / period_days
```

注意：只改函数签名与开头的 `period_bounds` 调用；其余 KPI 计算代码不动。

- [ ] **Step 4: Implement router validation**

在 `routers/analytics.py` 顶部 import 增加 `HTTPException`：

```python
from fastapi import APIRouter, Depends, HTTPException, Query
```

替换 `summary` 端点：

```python
@router.get("/analytics/summary", response_model=AnalyticsSummaryOut)
async def summary(
    quarter: Optional[str] = Query(None, description="季度筛选，如 2026Q1"),
    period: Optional[str] = Query(None, description="时间窗，仅支持 today"),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """统计 KPI 摘要"""
    if period is not None and period != "today":
        raise HTTPException(status_code=400, detail="period 仅支持 today")
    if quarter and period:
        raise HTTPException(status_code=400, detail="period 与 quarter 不能同时使用")
    return compute_summary(db, quarter=quarter, period=period)
```

- [ ] **Step 5: Run tests to verify they pass**

Run:

```bash
cd backend && pytest tests/test_analytics.py::TestSummary -v --tb=short
```

Expected: 全部 PASS（含原有 + 新增用例）

- [ ] **Step 6: Commit**

```bash
git add backend/app/services/analytics_metrics.py backend/app/routers/analytics.py backend/tests/test_analytics.py
git commit -m "$(cat <<'EOF'
feat(analytics): support summary period=today

Enable daily KPI window for the robot daily brief chip.
EOF
)"
```

---

### Task 2: Frontend — `formatDailyBrief` pure function

**Files:**
- Create: `frontend/src/views/analytics/formatDailyBrief.ts`
- Create: `frontend/src/views/analytics/__tests__/formatDailyBrief.spec.ts`

**Interfaces:**
- Consumes: `AnalyticsSummary` from `@/api/analytics`
- Produces:
  - `formatDailyBrief(summary: AnalyticsSummary, date?: Date): string`
  - `DAILY_BRIEF_PROMPT = '生成今日简报'`（供 store / panel 共用，避免魔法字符串分叉）

- [ ] **Step 1: Write the failing test**

创建 `frontend/src/views/analytics/__tests__/formatDailyBrief.spec.ts`：

```typescript
import { describe, expect, it } from 'vitest'
import type { AnalyticsSummary } from '@/api/analytics'
import { formatDailyBrief } from '../formatDailyBrief'

function baseSummary(over: Partial<AnalyticsSummary> = {}): AnalyticsSummary {
  return {
    totalReports: 100,
    totalIssues: 10,
    totalRules: 5,
    periodReports: 12,
    periodIssues: 3,
    periodDangerCount: 4,
    periodDangerHandled: 3,
    autoPassRate: 81.5,
    avgDuration: '1:20',
    humanMachineConfirmRate: 70,
    savedHours: 18,
    interceptRate: 75,
    perfRating: 'A',
    analystEquiv: 0.3,
    dangerRate: 0.1,
    dangerCount: 1,
    deltas: {
      reportsDeltaPct: 20,
      autoPassDeltaPp: 1.5,
      durationDeltaSec: 10,
      agreeDeltaPp: 0,
    },
    ...over,
  }
}

describe('formatDailyBrief', () => {
  it('renders hero-style brief with rating and insight', () => {
    const md = formatDailyBrief(baseSummary(), new Date(2026, 6, 23))
    expect(md).toContain('今日简报（2026-07-23）')
    expect(md).toContain('今日审核 12 份')
    expect(md).toContain('自动通过率 81.5%')
    expect(md).toContain('严重问题拦截 3 条')
    expect(md).toContain('节省 18 工时')
    expect(md).toContain('绩效评级：**A**')
    expect(md).toContain('上升 20%')
    expect(md).not.toContain('累计审核')
  })

  it('handles zero reports', () => {
    const md = formatDailyBrief(
      baseSummary({ periodReports: 0, perfRating: 'C', autoPassRate: 0, savedHours: 0, periodDangerHandled: 0 }),
      new Date(2026, 6, 23),
    )
    expect(md).toContain('今日审核 0 份')
    expect(md).toContain('绩效评级：**-**')
    expect(md).toContain('今日暂无审核数据')
  })
})
```

- [ ] **Step 2: Run test to verify it fails**

Run:

```bash
cd frontend && npx vitest run src/views/analytics/__tests__/formatDailyBrief.spec.ts
```

Expected: FAIL（模块不存在）

- [ ] **Step 3: Implement `formatDailyBrief.ts`**

创建 `frontend/src/views/analytics/formatDailyBrief.ts`：

```typescript
import type { AnalyticsSummary } from '@/api/analytics'

/** 快捷 chip / 手动输入拦截用的固定文案 */
export const DAILY_BRIEF_PROMPT = '生成今日简报'

function pad2(n: number): string {
  return String(n).padStart(2, '0')
}

function formatLocalDate(date: Date): string {
  return `${date.getFullYear()}-${pad2(date.getMonth() + 1)}-${pad2(date.getDate())}`
}

export function buildDailyInsight(summary: AnalyticsSummary): string {
  if (summary.periodReports === 0) {
    return '今日暂无审核数据。'
  }
  const delta = summary.deltas.reportsDeltaPct
  const parts: string[] = []
  if (delta === 0) {
    parts.push('今日审核量与昨日持平')
  } else {
    parts.push(
      `今日审核量较昨日${delta > 0 ? '上升' : '下降'}${Math.abs(delta)}%`,
    )
  }
  parts.push(`自动通过率 ${summary.autoPassRate}%`)
  return `${parts.join('，')}。`
}

/** 将 analytics summary 格式化为对话简报 Markdown */
export function formatDailyBrief(
  summary: AnalyticsSummary,
  date: Date = new Date(),
): string {
  const zero = summary.periodReports === 0
  const rating = zero ? '-' : summary.perfRating
  return [
    `📋 **今日简报（${formatLocalDate(date)}）**`,
    '',
    '审文绩效 · 统计分析（今日）',
    `今日审核 ${summary.periodReports} 份 | 自动通过率 ${summary.autoPassRate}% | 严重问题拦截 ${summary.periodDangerHandled} 条 | 节省 ${summary.savedHours} 工时`,
    `绩效评级：**${rating}**`,
    '',
    `💡 ${buildDailyInsight(summary)}`,
  ].join('\n')
}
```

- [ ] **Step 4: Run test to verify it passes**

Run:

```bash
cd frontend && npx vitest run src/views/analytics/__tests__/formatDailyBrief.spec.ts
```

Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add frontend/src/views/analytics/formatDailyBrief.ts frontend/src/views/analytics/__tests__/formatDailyBrief.spec.ts
git commit -m "$(cat <<'EOF'
feat(frontend): add formatDailyBrief for robot chip

Deterministic Markdown template for today's analytics summary.
EOF
)"
```

---

### Task 3: Frontend API — `getSummary` options + call-site

**Files:**
- Modify: `frontend/src/api/analytics.ts`
- Modify: `frontend/src/views/analytics/useAnalyticsData.ts`

**Interfaces:**
- Consumes: Task 1 HTTP contract
- Produces: `getSummary(options?: { quarter?: string; period?: 'today' }): Promise<AnalyticsSummary>`

- [ ] **Step 1: Update `getSummary`**

将 `frontend/src/api/analytics.ts` 中：

```typescript
export async function getSummary(quarter?: string): Promise<AnalyticsSummary> {
  const res = await client.get('/analytics/summary', { params: quarter ? { quarter } : {} })
  return mapAnalyticsSummary(res.data)
}
```

替换为：

```typescript
export async function getSummary(options?: {
  quarter?: string
  period?: 'today'
}): Promise<AnalyticsSummary> {
  const params: Record<string, string> = {}
  if (options?.quarter) params.quarter = options.quarter
  if (options?.period) params.period = options.period
  const res = await client.get('/analytics/summary', { params })
  return mapAnalyticsSummary(res.data)
}
```

- [ ] **Step 2: Update `useAnalyticsData` call sites**

在 `useAnalyticsData.ts` 中，将所有 `getSummary(quarterParam)` 改为：

```typescript
getSummary(quarterParam ? { quarter: quarterParam } : undefined)
```

（`loadData` 内 `Promise.allSettled` 那一处；用 ripgrep 确认无其它调用。）

- [ ] **Step 3: Typecheck / related tests**

Run:

```bash
cd frontend && npx vitest run src/views/analytics/__tests__/
```

Expected: PASS（既有 analytics 测试 + formatDailyBrief）

- [ ] **Step 4: Commit**

```bash
git add frontend/src/api/analytics.ts frontend/src/views/analytics/useAnalyticsData.ts
git commit -m "$(cat <<'EOF'
feat(frontend): pass period option to getSummary

Align analytics client with summary?period=today.
EOF
)"
```

---

### Task 4: Audit store — intercept + generateDailyBrief

**Files:**
- Modify: `frontend/src/stores/audit.ts`

**Interfaces:**
- Consumes: `getSummary({ period: 'today' })`, `formatDailyBrief`, `DAILY_BRIEF_PROMPT`
- Produces: `generateDailyBrief(): Promise<void>`；`sendRobotChat` 在文案等于 `DAILY_BRIEF_PROMPT` 时走简报路径

- [ ] **Step 1: Add imports**

在 `audit.ts` 顶部增加：

```typescript
import { getSummary } from '@/api/analytics'
import {
  DAILY_BRIEF_PROMPT,
  formatDailyBrief,
} from '@/views/analytics/formatDailyBrief'
```

- [ ] **Step 2: Implement `generateDailyBrief` and intercept in `sendRobotChat`**

在 `sendRobotChat` **之前**新增：

```typescript
async function generateDailyBrief() {
  if (robotLoading.value) return
  robotMessages.value.push({ role: 'user', content: DAILY_BRIEF_PROMPT })
  robotLoading.value = true
  try {
    const summary = await getSummary({ period: 'today' })
    robotMessages.value.push({
      role: 'assistant',
      content: formatDailyBrief(summary),
    })
  } catch (e: any) {
    const detail =
      e?.response?.data?.detail || e?.message || '未知错误'
    robotMessages.value.push({
      role: 'assistant',
      content: `❌ 今日简报加载失败：${detail}`,
    })
  } finally {
    robotLoading.value = false
  }
}
```

将 `sendRobotChat` 开头改为：

```typescript
async function sendRobotChat(message: string) {
  const trimmed = message.trim()
  if (trimmed === DAILY_BRIEF_PROMPT) {
    await generateDailyBrief()
    return
  }
  robotMessages.value.push({ role: 'user', content: message })
  // ... 其余现有 SSE 逻辑不变
```

在 store `return` 的 actions 中导出 `generateDailyBrief`（可选，便于直接调用；拦截已覆盖 chip）。

- [ ] **Step 3: Manual sanity via typecheck**

Run:

```bash
cd frontend && npx vue-tsc -b --pretty false 2>&1 | head -40
```

Expected: 无与本改动相关的类型错误（若项目已有无关错误，忽略之）。

- [ ] **Step 4: Commit**

```bash
git add frontend/src/stores/audit.ts
git commit -m "$(cat <<'EOF'
feat(robot): serve daily brief without LLM

Intercept the fixed prompt and render analytics summary Markdown.
EOF
)"
```

---

### Task 5: RobotChatPanel — chip label

**Files:**
- Modify: `frontend/src/components/RobotChatPanel.vue`

**Interfaces:**
- Consumes: `DAILY_BRIEF_PROMPT`（推荐 import，避免字符串漂移）
- Produces: 第四个 chip 文案为「生成今日简报」；点击仍走 `sendMessage` → `sendRobotChat`（由 Task 4 拦截）

- [ ] **Step 1: Replace chip**

在 `RobotChatPanel.vue` script 增加：

```typescript
import { DAILY_BRIEF_PROMPT } from '@/views/analytics/formatDailyBrief'
```

将：

```typescript
const quickChips = [
  '这份报告有什么问题？',
  '净值增长率是否异常？',
  '检查持仓披露合规性',
  '与上期数据对比',
]
```

改为：

```typescript
const quickChips = [
  '这份报告有什么问题？',
  '净值增长率是否异常？',
  '检查持仓披露合规性',
  DAILY_BRIEF_PROMPT,
]
```

确认模板仍是 `@click="sendMessage(chip)"`（无需改）。

- [ ] **Step 2: Grep for old string**

Run:

```bash
rg "与上期数据对比" frontend/
```

Expected: 无匹配

- [ ] **Step 3: Commit**

```bash
git add frontend/src/components/RobotChatPanel.vue
git commit -m "$(cat <<'EOF'
feat(robot): rename quick chip to 生成今日简报

Wire the chip label to the shared daily-brief prompt constant.
EOF
)"
```

---

### Task 6: End-to-end verification

**Files:** none（验证 only）

- [ ] **Step 1: Run backend suite for analytics**

```bash
cd backend && pytest tests/test_analytics.py -v --tb=short
```

Expected: PASS

- [ ] **Step 2: Run frontend analytics + related tests**

```bash
cd frontend && npx vitest run src/views/analytics/__tests__/
```

Expected: PASS

- [ ] **Step 3: Manual checklist（开发服务器已启动时）**

1. 打开审文对话面板，第四个 chip 为「生成今日简报」
2. 点击后出现 user「生成今日简报」+ assistant 简报
3. Network：有 `GET /api/analytics/summary?period=today`；**无** robot chat SSE
4. 手动输入同一文案，行为与 chip 一致
5. 简报数字与 summary JSON 一致

- [ ] **Step 4: No extra commit unless docs need a one-line agents note**

若改了 agents 文档则单独 `docs` commit；否则到此结束。

---

## Spec coverage self-review

| Spec 要求 | Task |
|-----------|------|
| Chip 文案替换 | Task 5 |
| 精简摘要 hero + 评级 + 洞察 | Task 2 |
| 字面今日时间窗 | Task 1 |
| 确定性模板、不走 LLM | Task 2 + 4 |
| `summary?period=today` | Task 1 + 3 |
| period/quarter 互斥 400 | Task 1 |
| 手动输入同路径拦截 | Task 4 |
| 错误文案 | Task 4 |
| 零数据文案 / 评级 `-` | Task 2 |
| 不落 DB 历史 | 默认满足（未调 robot persist） |
| 测试 | Task 1、2、6 |

无 placeholder；签名前后一致（`getSummary({ period: 'today' })` / `DAILY_BRIEF_PROMPT` / `formatDailyBrief`）。
