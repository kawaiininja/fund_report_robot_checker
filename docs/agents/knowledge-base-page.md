# 知识图谱 · 知识库管理页面

[← 返回总览](README.md) | 相关：[前端](frontend.md) · [文档库与规则引擎](docs-and-rules-pages.md) · [能力大模块](capability-modules.md) · [系统管理](admin-page.md)

> 侧边栏「知识库管理」：基金产品主数据 + 标准报告模板 + 历史问题参考文档。
> 路由：`/knowledge-base`（`/funds` 重定向至此）。主文件：`frontend/src/views/KnowledgeBaseView.vue`。

## 对照总图

```mermaid
graph TB
  KB["知识库管理 /knowledge-base"]

  KB --> F["产品管理 Tab"]
  KB --> T["模板管理 Tab"]
  KB --> I["历史问题库 Tab"]

  F --> PG[("PostgreSQL · fund 表")]
  T --> FS1["文件系统<br/>report-templates"]
  I --> FS2["文件系统<br/>issue-library"]

  F -.->|白名单/分拣| SCAN["扫描器 / 数据权限"]
  T -.->|人工参照| AUDIT["审核作业"]
  I -.->|≠ audit_issue| ISSUES["问题中心"]

  style F fill:#e8f5e9
  style T fill:#e8f5e9
  style I fill:#e8f5e9
```

| Tab key | 显示名 | 存什么 | 后端 |
|---|---|---|---|
| `funds` | 产品管理 | 基金产品主数据 | `/api/funds*` → DB |
| `templates` | 模板管理 | 证监会标准报告模板文件 | `/api/report-templates*` → 文件系统 |
| `issues` | 历史问题库 | 历史问题参考文档 | `/api/issue-library*` → 文件系统 |

权限：登录即可进页；上传/删除等写操作以后端 `require_role`（多为 admin / rule_admin / auditor / reviewer）为准。

---

## 1. 产品管理（funds）

**定位**：基金产品主数据（从原独立 `FundsView` 迁入；`/funds` 仅作重定向）。

### 功能

| 功能 | 说明 |
|---|---|
| 列表 | 代码、名称、投资类型、产品阶段、成立日、最后运作日 |
| 搜索 | 基金代码 / 名称 |
| 筛选 | 类型、阶段（选项来自 `GET /funds/filters`） |
| 分页 | 每页 9 条，`useQuickPagination` 快捷页码 |
| 新增 / 编辑 | 弹窗表单；编辑时基金代码不可改 |
| 删除 | 二次确认 |
| Excel 导入 | `.xlsx/.xls`；结果提示新增 / 更新 / 跳过条数 |

### 表单字段

- 必填：基金代码、基金名称
- 可选：投资类型（混合/债券/货币/FOF/REITS 等）、产品阶段、成立日、最后运作日

### API / 落点

- 前端：`api/fund.ts`（注意：该文件尚未做 snake_case → camelCase 映射，见技术债）
- 后端：`routers/funds.py`
- ORM：`fund` 表（见 [data-model.md](data-model.md)）

> **边界**：规则引擎「基金信息」Tab 管的是勾稽/抽取用的 `fund_*` 元数据表，**不是**本页的产品主数据。

---

## 2. 模板管理（templates）

**定位**：「证监会标准报告模板」文件库（非 DB 行记录）。

### 功能

| 功能 | 说明 |
|---|---|
| 列表 | 文件名、类型、是否 REITS、大小、更新时间 |
| 上传 | 新增模板文件 |
| 预览 | PDF 内嵌（JWT → blob object URL） |
| 下载 | 带 Authorization 触发浏览器下载 |
| 版本更新 | 用新文件替换，**文件名保持不变** |
| 删除 | 二次确认 |
| 刷新 | 重新拉列表 |

类型、是否 REITS 多从文件名解析（后端 `templates.py`）。

### API / 落点

- 前端：`api/reportTemplate.ts`
- 后端：`routers/templates.py` → `/api/report-templates`
- 存储：上传根目录下模板子目录（文件系统）

---

## 3. 历史问题库（issues）

**定位**：历史审核问题参考文档沉淀，供人工查阅。

### 功能

| 功能 | 说明 |
|---|---|
| 列表 | 文件名、类型、大小、更新时间 |
| 上传 | `.pdf/.doc/.docx/.xlsx/.xls/.csv` |
| 预览 / 下载 | 同模板：JWT blob 预览 |
| 删除 | 二次确认 |
| 刷新 | 重新拉列表 |

与模板管理模式相近，但**无「替换版本」**能力。

### API / 落点

- 前端：`api/issueLibrary.ts`
- 后端：`routers/issue_library.py` → `/api/issue-library`
- 存储：文件系统

> **边界**：问题中心 / 工作台里的 `audit_issue` 是**当前审核产出的结构化问题**；本 Tab 是参考文档文件，二者不共用一张表。

---

## 4. 与相近模块的边界

```mermaid
flowchart LR
  KB["知识库管理"]
  RE["规则引擎·基金信息"]
  DOC["文档库"]
  IC["问题中心"]
  MOCK["api/knowledgeBase.ts<br/>localStorage mock"]

  KB -->|"产品主数据 fund"| PROD["扫描白名单 / 报告归属"]
  RE -->|"fund_* 规则元数据"| UFA["抽取 / Channel U"]
  DOC -->|"定期报告等业务文档"| PIPE["审核流水线输入"]
  IC -->|"audit_issue 实时问题"| WB["工作台处理"]
  MOCK -.->|"未接入本页"| KB
```

| 概念 | 区别 |
|---|---|
| 规则引擎 · 基金信息 | 勾稽/抽取表结构元数据（`fund_*`），不是产品主数据 |
| 文档库 | 定期报告 / 法律文件等业务文档；知识库管产品 + 模板 + 历史问题材料 |
| 问题中心 | 当前审核 `audit_issue`；历史问题库是参考文档文件 |
| `api/knowledgeBase.ts` | localStorage mock（法规库/规则库/案例库/模板库/术语库/培训资料），**本页未使用**；真实 `/knowledge-bases` 仍为技术债 |

---

## 5. 相关实体速查

| 实体 | 图谱位置 |
|---|---|
| 路由 `/knowledge-base` | [frontend.md](frontend.md) |
| `fund` / 文档 / 问题表 | [data-model.md](data-model.md) |
| 文档库 / 规则引擎页 | [docs-and-rules-pages.md](docs-and-rules-pages.md) |
| 前端技术债 `knowledgeBase.ts` mock | [architecture.md](architecture.md) · [frontend.md](frontend.md) 已知事项 |
| 后端路由 | `funds.py` · `templates.py` · `issue_library.py`（见 [backend-modules.md](backend-modules.md)） |
