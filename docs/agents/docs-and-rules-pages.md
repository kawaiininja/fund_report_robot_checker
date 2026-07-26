# 知识图谱 · 文档库与规则引擎页面

[← 返回总览](README.md) | 相关：[前端](frontend.md) · [规则治理流程](business-flows.md#6-规则治理流程策略-a) · [能力大模块](capability-modules.md) · [知识库管理](knowledge-base-page.md)

> 侧边栏两个独立业务页：**文档库**管材料，**规则引擎**管「审什么 / 怎么抽 / 怎么勾稽」。
> 本篇描述页面模块、功能与成熟度；运行时审核通道见 [业务流程 §2](business-flows.md#2-u--b--c-审核通道a-已退役)。

## 对照总图

```mermaid
graph TB
  subgraph 文档库["文档库 /docs · DocsView"]
    D1["定期报告 Tab<br/>真实报告 API"]
    D2["法律文件 Tab<br/>Mock"]
    D3["临时公告 Tab<br/>Mock"]
    D4["文档关联关系图<br/>纯前端示意"]
  end

  subgraph 规则引擎["规则引擎 /rules · RulesView"]
    R1["报告分类"]
    R2["基金信息"]
    R3["数据提取"]
    R4["钩稽公式"]
    R5["公式编辑器"]
    R6["账务提取"]
  end

  D1 -->|跳转只读| WB["审核工作台"]
  R3 -->|配置| EXT["抽取链路"]
  R4 & R5 -->|配置 / 试算| U["Channel U 勾稽"]
  R6 -->|配置| ACCT["账务底稿抽取"]
  R1 -->|治理/识别| CLS["统一规则栈"]

  style D1 fill:#e8f5e9
  style R4 fill:#e8f5e9
  style R5 fill:#e8f5e9
```

| | 文档库 | 规则引擎 |
|---|---|---|
| 路由 | `/docs` | `/rules`（`/formula-editor` → `?tab=formulaEditor`） |
| 主文件 | `frontend/src/views/DocsView.vue` | `RulesView.vue` + `FormulaEditorView.vue` |
| 管什么 | 文档材料出入库与浏览 | 审核/抽取/勾稽规则治理 |
| 核心产出 | 可浏览、可下载的文档 | 可被抽取与 Channel U 消费的配置 |
| 不负责 | 跑审核流水线 | 当场执行审核主路径（管理端 dry-run 与流水线解耦） |

---

## 1. 文档库（DocsView）

**定位**：基金相关文档的集中浏览与出入库。

### 1.1 模块结构

| 模块 | 成熟度 | 作用 |
|---|---|---|
| **定期报告** | 接真实 API | 仅展示审核状态为「已完成」的报告；可进工作台只读查看 |
| **法律文件** | 前端 Mock | 基金合同、托管协议等示意列表 |
| **临时公告** | 前端 Mock | 公告类示意列表 |
| **文档关联关系** | 纯前端可视化 | 底部关系图：法律文件行 + 定期报告钩稽关系说明 |
| 顶部统计卡片 | 偏示意 | 历史报告 / 合同文件 / 招股书计数 |

### 1.2 功能清单

| 功能 | 说明 |
|---|---|
| 列表与筛选 | 类型、基金、状态、时间范围、关键词；分页（`useQuickPagination`） |
| 上传 | 弹窗：文档类型、所属基金、报告期/版本；拖拽与上传队列 |
| 查看 | 定期报告 → 审核工作台只读 |
| 下载 / 批量导出 | 单份下载；勾选后导出 Excel |
| 版本信息 | 列表展示版本、版本链 |
| 关联关系图 | 见下节 |

文档类型选项（上传）：基金合同、托管协议、招募说明书、产品资料概要、临时公告、审核底稿、定期报告。

### 1.3 文档关联关系图

在「定期报告」「法律文件」Tab 可见。**不接真实规则 API**，为钩稽关系教学示意。

```mermaid
flowchart LR
  subgraph 法律文件行
    C[基金合同] -.-> P[招募说明书] -.-> S[产品资料概要]
  end

  subgraph 定期报告行
    Q1[1季报] --> Q2[2季报] --> MID[中报] --> Q3[3季报] --> Q4[4季报] --> Y[年报]
  end

  Q1 -.->|①跨年| PQ4[上年4季报]
  MID -.->|④跨年| PY[上年年报]
  Y -.->|⑧跨年| PY
```

**8 条定期报告钩稽说明**（箭头：待核对 → 参照）：

| # | from | to | 类型 |
|---|---|---|---|
| ① | 1季报（本年） | 4季报（上年） | 跨年 |
| ② | 2季报 | 1季报 | 同年 |
| ③ | 中报 | 2季报 | 同年 |
| ④ | 中报 | 年报（上年） | 跨年 |
| ⑤ | 3季报 | 2季报（跳过中报） | 同年 |
| ⑥ | 4季报 | 3季报 | 同年 |
| ⑦ | 年报 | 4季报 | 同年 |
| ⑧ | 年报 | 年报（上年） | 跨年 |

布局与规则常量：`frontend/src/views/reconGraph.ts`（可单测）。

### 1.4 后端与 API

| 能力 | 落点 |
|---|---|
| `Document` 表 CRUD | `routers/docs.py` → `/api/docs*`（列表/上传/下载/版本/删除） |
| 定期报告列表 | 页面实际走报告 API（`listReports` 等），过滤「已完成」 |
| ORM | `document` 表（见 [data-model.md](data-model.md)） |

> **成熟度结论**：可依赖的是「已完成」定期报告；法律文件、临时公告、关联关系图与部分统计为演示层。

---

## 2. 规则引擎（RulesView）

**定位**：规则治理台——维护配置，**不是**审核主路径里的 A/B/U 执行引擎。

> 命名注意：侧边栏「规则引擎」= 本页治理 UI；审核通道里旧称「规则引擎」的通道 A（DSL / `@register_rule`）**已退役**。硬勾稽主力是 Channel U。

### 2.1 六个 Tab / 模块

| Tab key | 显示名 | 数据来源 | 管什么 |
|---|---|---|---|
| `classification` | 报告分类 | `unified_rule` + `classification_rule` | 基金类型识别、报告类型识别等 |
| `fundInfo` | 基金信息 | 独立表 `fund_*`（原《基金信息表》xlsx） | 基金类别、表结构等元数据 |
| `extraction` | 数据提取 | 独立表 `ext_*`（原《表格提取规则表》） | 表格命名、元素定位、抽取字段 |
| `reconciliation` | 钩稽公式 | 独立表 `recon_*`（原《勾稽规则表》） | 四类勾稽公式 |
| `formulaEditor` | 公式编辑器 | 前端固定页（非 page_module 种子） | 写公式、校验、试算、批量校验 |
| `accountExtraction` | 账务提取 | `ext_account_rule` 等（原《账务数据提取规则表》） | 账务底稿抽取规则 |

页面模块注册：`page_module_registry`（`page_key=rules_engine`），种子见 `backend/scripts/seed_page_modules.py`；公式编辑器始终插在「钩稽公式」右侧。

### 2.2 钩稽公式 · 四个固定 sheet

| Sheet | 业务含义 | 主要消费方 |
|---|---|---|
| 当期勾稽 | 同一报告期内字段/表间等式 | Channel U |
| 跨期勾稽 | 本期 vs 上期/上年同期 | Channel U |
| 审计报告勾稽 | 定期报告 vs 审计报告数据 | Channel U |
| 账务数据勾稽 | 定期报告 vs 账务底稿 | Channel U |

### 2.3 各模块功能

**报告分类**

- 分类树二级筛选、规则列表 CRUD
- 启用 / 禁用
- 单规则测试、版本历史
- 导出；视图状态经 `usePageConfig` 持久化（Tab、筛选、分页等）

**基金信息 / 数据提取 / 钩稽公式 / 账务提取**（模式一致）

- 按 sheet 切换浏览
- 行级新增、编辑、删除
- Excel **导入 / 导出**
- 分页与搜索

**公式编辑器**（`FormulaEditorView`，三栏）

| 栏 | 能力 |
|---|---|
| 左 | 字段 key 树 |
| 中 | 公式编辑 + 自动语法校验 |
| 右 | 单条试算（dry-run）+ 多行批量校验；结果可导出 CSV |

API 示例：`/recon-rules/validate`、`/formula-editor/dry-run`、`/formula-editor/batch-validate`。

### 2.4 配置如何进入审核（关系边）

```mermaid
flowchart LR
  UI["RulesView / FormulaEditor"] --> CRUD["fund-info / extraction-rules<br/>recon-rules / account-extraction-rules<br/>unified rules API"]
  CRUD --> DB[("fund_* / ext_* / recon_*<br/>unified_rule")]
  DB --> LOAD["ufa/rules_manager<br/>启动加载 + AST 预编译"]
  LOAD --> CU["Channel U 审核主路径"]
  DB --> EXT["抽取调度 / fund_extractor"]
  UI -.->|dry-run / 测试| TRY["管理端试算<br/>不写入 audit_issue"]

  style CU fill:#e8f5e9
  style TRY fill:#fff3e0
```

要点：

- 改规则在此页；真正出问题在审核工作台 / 问题中心
- 管理端 dry-run、规则测试 **与** `audit_pipeline` 解耦
- 通道 A 已退役；数值问题主要来自 **U + B**
- 权威 Excel 仍在 `docs/rule_engine/*.xlsx`，经迁移脚本入库（见 [业务流程 §6](business-flows.md#6-规则治理流程策略-a)）

### 2.5 前端 → API 映射

| Tab | 前端 API 模块 | 后端前缀（示例） |
|---|---|---|
| 报告分类 | `api/rule.ts` | `/api/rules/unified*`、`/api/rule-categories` |
| 基金信息 | `api/fundInfo.ts` | `/api/fund-info` |
| 数据提取 | `api/extractionRules.ts` | `/api/extraction-rules` |
| 钩稽公式 | `api/reconRules.ts` | `/api/recon-rules` |
| 账务提取 | `api/accountExtractionRules.ts` | `/api/account-extraction-rules` |
| 公式编辑器 | `api` formula 相关 | `/api/formula-editor/*`、validate |
| 页面状态 | `api/pageConfig.ts` | `/api/page-config/*` |

---

## 3. 相关实体速查

| 实体 | 图谱位置 |
|---|---|
| `DocsView` / `RulesView` 路由 | [frontend.md](frontend.md) 路由表 |
| `document` 表 | [data-model.md](data-model.md) |
| 统一规则族 / `recon_*` / `ext_*` | [data-model.md](data-model.md) · AGENTS.md「规则统一治理」 |
| 规则治理流水线 | [business-flows.md §6](business-flows.md#6-规则治理流程策略-a) |
| 能力模块「规则治理」 | [capability-modules.md §8](capability-modules.md) |
| 知识库管理（产品/模板/历史问题） | [knowledge-base-page.md](knowledge-base-page.md) |
| `reconGraph` 单测 | `frontend/src/views/__tests__/reconGraph.spec.ts` |
