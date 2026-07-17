# 文档库「文档关联关系」模块 — 定期报告钩稽关系优化设计

- 日期：2026-07-17
- 范围：前端单文件改动（`frontend/src/views/DocsView.vue`）
- 方案类型：纯前端可视化（不接 API、不接真实报告数据）

## 1. 背景与目标

「文档库」页面（`DocsView.vue`）底部有一个「文档关联关系」模块，当前是**静态 mock**：两行 SVG 节点（法律文件行 + 定期报告行），连线为泛化的「衍生/摘要/披露/跨期」。基金选择器存在但仅绑定显示值，不触发数据加载。

目标：将定期报告行的连线替换为**8 条具体的钩稽核对关系**，使其成为一张「定期报告钩稽关系说明图」。法律文件辅行保留（泛化连线不变）。

## 2. 8 条钩稽规则

定期报告类型：1季报、2季报、中报、3季报、4季报、年报（6 类）。

| # | 待核对报告（from） | 参照报告（to） | 类型 |
|---|---|---|---|
| ① | 1季报（本年） | 4季报（上一年） | 跨年 |
| ② | 2季报（本年） | 1季报（本年） | 同年 |
| ③ | 中报（本年） | 2季报（本年） | 同年 |
| ④ | 中报（本年） | 年报（上一年） | 跨年 |
| ⑤ | 3季报（本年） | 2季报（本年） | 同年 |
| ⑥ | 4季报（本年） | 3季报（本年） | 同年 |
| ⑦ | 年报（本年） | 4季报（本年） | 同年 |
| ⑧ | 年报（本年） | 年报（上一年） | 跨年 |

- 箭头方向约定：`from`（待核对报告）→ `to`（参照报告），表示"from 的项目需与 to 核对"。
- 同年规则：②③⑤⑥⑦（5 条）。
- 跨年规则：①④⑧（3 条）。
- 注意规则⑤：3季报核对的是同年2季报，**跳过中报**（非相邻）。

## 3. 数据模型（静态配置）

在 `DocsView.vue` `<script setup>` 内新增类型化常量，纯前端，无 API 调用。

```ts
type YearBand = 'current' | 'previous'
type ReconType = 'same-year' | 'cross-year'

interface ReconNode {
  id: string
  label: string        // 主标签：1季报 / 2季报 / 中报 / 3季报 / 4季报 / 年报
  subLabel?: string    // 副标签：上一年锚点显示"上年"
  reportType: string
  yearBand: YearBand
}

interface ReconRule {
  id: number            // 1~8，用于线上标注
  from: string          // 待核对报告 node id
  to: string            // 参照报告 node id
  type: ReconType       // 决定颜色与线型
}
```

### 节点（8 个定期报告节点 + 3 个法律文件节点）

| node id | label | subLabel | yearBand | 说明 |
|---|---|---|---|---|
| `q1` | 1季报 | — | current | 本年 |
| `q2` | 2季报 | — | current | 本年 |
| `mid` | 中报 | — | current | 本年 |
| `q3` | 3季报 | — | current | 本年 |
| `q4` | 4季报 | — | current | 本年 |
| `annual` | 年报 | — | current | 本年 |
| `prev_q4` | 4季报 | 上年 | previous | 上一年锚点 |
| `prev_annual` | 年报 | 上年 | previous | 上一年锚点 |
| `contract` | 基金合同 | — | — | 法律文件（保留） |
| `prospectus` | 招募说明书 | — | — | 法律文件（保留） |
| `summary` | 产品资料概要 | — | — | 法律文件（保留） |

### 规则（8 条）

```ts
const RECON_RULES: ReconRule[] = [
  { id: 1, from: 'q1', to: 'prev_q4', type: 'cross-year' },
  { id: 2, from: 'q2', to: 'q1', type: 'same-year' },
  { id: 3, from: 'mid', to: 'q2', type: 'same-year' },
  { id: 4, from: 'mid', to: 'prev_annual', type: 'cross-year' },
  { id: 5, from: 'q3', to: 'q2', type: 'same-year' },
  { id: 6, from: 'q4', to: 'q3', type: 'same-year' },
  { id: 7, from: 'annual', to: 'q4', type: 'same-year' },
  { id: 8, from: 'annual', to: 'prev_annual', type: 'cross-year' },
]
```

法律文件泛化连线（保留，不属于 RECON_RULES）：
- `contract → prospectus`（衍生）
- `prospectus → summary`（摘要）
- `summary → q1`（披露，衔接法律文件行与本年定期报告行）

## 4. 三行 SVG 布局

把现有「双行布局」扩展为**三行**，`graphLayout` computed 重新计算坐标。

```
行1（顶部） 法律文件：合同 → 招募 → 概要            [灰色虚线：衍生/摘要/披露]
行2（中部） 本年：1季报 2季报 中报 3季报 4季报 年报    [同年核对 ②③⑤⑥⑦ 绿色短弧，画在行2上方]
行3（底部） 上一年：上年4季报          上年年报        [跨年核对 ①④⑧ 橙色虚线，从行2向下连]
```

### 坐标对齐规则

- 行2 本年节点按时间从左到右均匀排列：`q1, q2, mid, q3, q4, annual`。
- 行3 上一年锚点：
  - `prev_q4` 的 x 坐标 = `q1` 的 x 坐标（正下方对齐，使规则①为垂直直线）。
  - `prev_annual` 的 x 坐标 = `annual` 的 x 坐标（正下方对齐，使规则⑧为垂直直线）。
- 行1 法律文件节点居中排列在行2上方。

### 可测纯函数

将坐标计算抽成独立函数 `computeReconLayout(nodes, rules, config)`，便于单测：
- 输入：节点列表、规则列表、布局配置（nodeW/nodeH/gapX/gapY/startX）。
- 输出：每个节点的 `{ x, y }`、SVG 画布宽高、分组（legalNodes / currentNodes / prevNodes）。
- 验证点：`prev_q4.x === q1.x`、`prev_annual.x === annual.x`。

## 5. 连线渲染

### 5.1 同年核对（绿色实线）

- 颜色 `#16A34A`，`stroke-width="1.8"`，实线。
- 从 `from` 节点**左边缘中点**向上画二次贝塞尔弧到 `to` 节点**右边缘中点**（from 在 to 右侧，弧在行2上方回弯）。
- 弧高随跨度递增，避免重叠：相邻规则（②③⑥⑦）低弧，跨节点规则⑤（q3→q2，跨越 mid）高弧。
- 终点带绿色箭头 marker。
- 弧顶标注规则编号①~⑧（绿色小字）。

### 5.2 跨年核对（橙色虚线）

- 颜色 `#EA580C`，`stroke-width="1.8"`，`stroke-dasharray="5 3"`。
- 从 `from` 节点**底边中点**向下连到 `to` 节点**顶边中点**。
- 规则①（q1→prev_q4）：垂直直线（两节点 x 对齐）。
- 规则⑧（annual→prev_annual）：垂直直线。
- 规则④（mid→prev_annual）：斜向曲线（mid 在中部，prev_annual 在右下）。
- 终点带橙色箭头 marker。
- 线旁标注规则编号（橙色小字）。

### 5.3 法律文件连线（保留）

- 灰色虚线（`#CBD5E1`，`stroke-dasharray="4 2"`），`衍生`/`摘要`/`披露` 标签。
- `summary → q1` 的「披露」连线从行1向下连到行2首个节点，衔接两行。

### 5.4 图例（更新）

```
绿实线 ── 同年核对（②③⑤⑥⑦）
橙虚线 ┄┄ 跨年核对（①④⑧）
灰虚线 ┄┄ 文档关联（法律文件）
```

## 6. 交互与边界

- **基金选择器**：保留现有 `<select v-model="relationGraph.fundName">`，但明确它仅作"图示所属基金"标签。8 条规则对所有基金通用，切换选择器不改变图结构（纯可视化，方案 A 约定）。选择器旁可加小字说明"示意图，非实时数据"。
- **节点 hover**：保留现有 `drop-shadow` 高亮效果。
- **报告期/年份**：图示为通用「本年 / 上一年」，不绑定具体年份。如未来需接真实数据，再扩展为数据驱动（方案 B/C）。

## 7. 改动范围

仅 `frontend/src/views/DocsView.vue` 一个文件：

1. 替换 `relationGraph` ref → 新的 `RECON_NODES` + `RECON_RULES` 常量 + 法律文件节点/连线。
2. 重写 `graphLayout` computed → 三行布局坐标计算（含可测纯函数）。
3. 更新 SVG `<template>` → 渲染三行节点 + 两类钩稽连线 + 法律文件连线 + 更新图例。
4. 更新 `<style>` → 新增绿色/橙色连线、跨年锚点样式。

无后端、无路由、无新组件、无新依赖。

## 8. 测试

新增 `frontend/src/views/__tests__/reconGraph.spec.ts`（或 DocsView 同级 `__tests__/`）：

- 验证 `RECON_RULES` 共 8 条，`from`/`to`/`type` 与本设计第 2 节表一致。
- 验证 `computeReconLayout` 输出：
  - `prev_q4.x === q1.x`（① 垂直对齐）。
  - `prev_annual.x === annual.x`（⑧ 垂直对齐）。
  - 本年节点按 `q1, q2, mid, q3, q4, annual` 顺序从左到右 x 递增。
  - 跨年规则全部 `type === 'cross-year'`，同年规则全部 `type === 'same-year'`。
- 验证规则⑤ `from === 'q3'` 且 `to === 'q2'`（跳过中报）。

## 9. 非目标（YAGNI）

- 不接真实报告数据、不调 API。
- 不做点击连线触发勾稽核对（那是方案 C）。
- 不修改法律文件行的泛化连线逻辑。
- 不新增后端接口或数据库表。
- 不做响应式年份绑定（本年/上一年为静态标签）。
