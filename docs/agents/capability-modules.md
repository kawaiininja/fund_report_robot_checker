# 知识图谱 · 产品能力大模块

[← 返回总览](README.md) | 相关：[系统架构](architecture.md) · [业务流程](business-flows.md) · [后端模块](backend-modules.md) · [前端](frontend.md) · [文档库与规则引擎](docs-and-rules-pages.md) · [知识库管理](knowledge-base-page.md)

> 按**业务能力**划分的十大模块（不是按文件夹）。用于回答「审文数字员工都有哪些大块、各自干什么」。

## 模块总图

```mermaid
flowchart LR
  IN["1. 文档接入<br/>与批量处理"] --> EXT["2. 解析与<br/>结构化提取"]
  EXT --> PIPE["3. 审核总编排<br/>audit_pipeline"]
  PIPE --> NUM["4. 数值稽核<br/>U + B"]
  PIPE --> TXT["5. 文字审核<br/>C"]
  PIPE -.->|可选| SKILL["5b. 技能 LLM<br/>通道 L"]
  NUM & TXT --> WB["6. 问题与<br/>复核工作台"]
  SKILL -.-> WB

  RULE["8. 规则治理"] -.->|配置| NUM
  RULE -.->|配置| EXT
  BOT["7. 审文对话<br/>Robot"] -.->|旁路问答 / 按需 L| WB
  UI["9. 前端业务页面"] --> IN & WB & RULE
  BASE["10. 基础设施<br/>与权限"] --- IN & EXT & PIPE & BOT & RULE

  style PIPE fill:#ffe0b2
  style NUM fill:#e8f5e9
  style TXT fill:#fff3e0
  style SKILL fill:#f3e5f5
  style BASE fill:#f3e5f5
```

**串起来记**：接入送报告 → 提取变数据 → 编排跑通道 → U/B 管数、C 管文、可选 L 做技能复核 → 工作台给人改；规则库管配置、机器人管问、底座管安全与运行。完整图谱见 [project-knowledge-graph.md](project-knowledge-graph.md)。

## 1. 文档接入与批量处理

**作用**：把定期报告送进系统，并支持无人值守批跑。

| 能力 | 说明 |
|---|---|
| 手工上传 | Reports 页 / `UploadModal` 多文件队列 |
| 文件夹扫描 | `scanner`：监控目录 → 分拣 → 入库 → 自动提审 |
| 批量监控 | Dashboard「批量处理流程监控」五阶段进度 |

入口决定后续是「单份人工触发」还是「扫描链式全自动」。详见 [业务流程 §1.1](business-flows.md#11-批量处理流程文件夹扫描管线)。

**关键实现**：`services/scanner.py` · `routers/scanner.py` · `DashboardView.vue`

## 2. 文档解析与结构化提取

**作用**：把 DOCX/PDF 变成可读、可抽、可定位的结构化数据。

| 子能力 | 说明 |
|---|---|
| DOCX 修/转/算 | 畸形 XML 修复 → 高保真 HTML → 编号计算 |
| PDF 解析 | pdfplumber 提文本再切章 |
| 字段抽取 | LLM + 规则调度（`extraction` / `ExtractionDispatcher`） |
| 落库 | `extracted_*`、`parsed_structure`、`content_html` |

没有这一层，后面的勾稽和文字审核没有输入。

**关键实现**：`docx_preprocessor` · `docx_html_converter` · `extraction_pipeline` · `extraction_persistence` · `src/fund_extractor/`

## 3. 审核总编排（audit_pipeline）

**作用**：一份报告的「总导演」——调度提取结果、多通道审核、LLM 复核、问题落库、更新报告状态。

- 手工路径：上传/提取后 `POST .../audit` 触发
- 批量路径：提取完成 → `run_audit_pipeline(audit_only=True)`，跳过再解析，直接进审

详见 [业务流程 §1](business-flows.md#1-端到端审核主流程)。

**关键实现**：`services/audit_pipeline.py` · `result_aggregator.py`

## 4. 数值稽核（通道 U + B；A 已退役）

**作用**：检查「数算得对不对」。

| 子模块 | 作用 |
|---|---|
| **通道 U（UFA）** | 底稿字段统一地址 + 公式 AST 勾稽（当期/跨期），硬勾稽主力 |
| **通道 B** | 库内校验：跨期、阈值、完整性等 |
| ~~通道 A~~ | 旧 DSL / `@register_rule`，**已从审核流水线退役** |

底下独立子系统 **`fund_extractor`**：真正跑抽取编排与勾稽引擎；UFA 经桥接调用。

**关键实现**：`channel_u_service` · `services/ufa/*` · `db_validator` · `src/fund_extractor/reconciliation/`

## 5. 文字审核（通道 C）

**作用**：检查「写得对不对、合不合规」。

- 按章节走 LLM 语义 / 合规 / 风险审核（配置见 `text_audit_*` 表）
- 可选再经通道 L filter 技能复核后入库（`audit_channel_l_enabled`）

与数值通道互补：**规则管确定性，LLM 管表述**。

**关键实现**：`text_auditor.py` · `text_audit_config_service.py` · `core/llm_client.py`

## 5b. 技能化 LLM（通道 L）

**作用**：可版本化的审核技能（filter / discover）；流水线内复核或按需运行。

| 模式 | 说明 |
|---|---|
| 流水线 filter | `run_filter_for_pipeline`；缺省关（fail-closed） |
| 按需运行 | API/机器人写 `audit_skill_run(queued)` → **独立** `channel_l_worker` 认领执行（本地须单独启动，见 AGENTS Quick Reference 方式 A/B） |
| 技能治理 | CRUD / 版本 / 回滚 / Markdown 导入导出 |

**关键实现**：`channel_l_runtime.py` · `channel_l_skills.py` · `workers/channel_l_worker.py` · `routers/channel_l.py` · `scripts/seed_channel_l_skills.py`

本地开发启动 worker（方式 A，推荐）：`cd backend && python -m app.workers.channel_l_worker`。Compose profile（方式 B，仅全家桶）：`docker compose --profile channel-l up -d channel-l-worker`。

## 6. 问题与复核工作台

**作用**：把审核结果给人用。

| 能力 | 说明 |
|---|---|
| 问题清单 | `audit_issue` 状态机：待处理 → 确认/驳回/忽略 → 修订/关闭 |
| 审核工作台 | 文档树 + 原文 + 高亮定位 + 多页签问题面板 |
| 人工复核 | 提交复核 → 报告「待复核 → 已完成」 |

系统产出建议与定位，**不直接替代披露报送**。

**关键实现**：`AuditWorkbenchView` · `issuePresentation` / `highlight` · `routers/issues.py`

## 7. 审文对话机器人（Robot）

**作用**：围绕报告/项目的 LLM 助手（SSE 流式），服务审核过程中的问答，**不是**主审核引擎。主审核在工作台上传/流水线自动跑；机器人支持统计、简报、勾稽排查、按需通道 L（需独立 worker）。

常见路由：

- `report_issues` / 启发式：报告问题统计（有面板时对齐工作台；无面板时诚实标注口径）
- `issue_triage`：勾稽/规则类问题排查（`rule` / `data_validator` 源）
- `channel_l`：按需启动/查询/取消通道 L filter 或 discover（`audit_skill_run` + worker）
- `data_query`：确定性指标（代码算数）
- `project_qa`：项目概念（知识图谱增强）
- `general`：通用闲聊

**边界**：对话**不**触发 `run_audit_pipeline` / `POST .../audit` 主流水线（一期）；引导用户去工作台上传或等待自动审核。

**问题排查（triage，一期）**：

| 项 | 说明 |
|---|---|
| 支持来源 | `issue_source` 为 `rule` / `data_validator`（与 `TRIAGE_SUPPORTED_SOURCES` 一致） |
| 证据优先级 | `highlight_pos.recon.ruleCode` → `UFAReconciliationResult.rule_code` → `UFAFieldValue.ufa_address` 精确匹配 → `unified_rule.code` → 子串兜底 |
| 勾稽证据 | 每 scope 取 `created_at` 最新 `UFAReconciliationRun` 中 actionable 失败行（`recon_results` ≤10 条） |
| 无问题单点名 | 点名 rule_code 但无 `audit_issue` 命中时，若最新 recon 有该码 actionable 行 → 临时证据包诊断（`assemble_recon_only_pack`），chunk 标注「未绑定问题单」，不回写 `ai_suggestion`、不建诊断标记 |
| 明确非目标 | 文本通道 C（`ai_audit`）、通道 L 产出（`channel_l`）、人工录入（`manual`）；修复闭环；对话触发主流水线 |

挂在全局浮层（`RobotFab` + `RobotChatPanel`）。详见 [业务流程 §4](business-flows.md#4-审文对话robot流程) · [通道 L 设计](../channel-l/) · 排查设计 `docs/superpowers/plans/2026-08-02-issue-triage-via-robot.md`。

**关键实现**：`routers/robot.py` · `robot_service.py` · `robot_channel_l_tools.py` · `issue_triage_service.py` · `get_chat_client()`

## 8. 规则治理

**作用**：维护「审什么、怎么审」，而不是当场跑审核主路径。

| 能力 | 说明 |
|---|---|
| 统一规则表族 | 分类等（`unified_rule` + 版本/审批） |
| 独立业务表 | 提取 `ext_*`、勾稽 `recon_*` |
| 管理 UI | Rules 页 / 公式编辑器：导入、编辑、dry-run、批量校验 |
| 运行时加载 | 启动加载 UFA 规则并预编译 AST；多 worker Redis 同步 |

规则改这里；真正进审核主路径的主要是 Channel U/B（及 C 的 prompt / L 技能），管理端 dry-run 与流水线解耦。

页面六 Tab（报告分类 / 基金信息 / 数据提取 / 钩稽公式 / 公式编辑器 / 账务提取）、功能与配置→审核关系见 **[文档库与规则引擎页面](docs-and-rules-pages.md)**。

**关键实现**：`rule_*_service` · `ufa/rules_manager` · `RulesView` · `FormulaEditorView`

## 9. 前端业务页面（人机界面）

**作用**：按角色暴露能力。

| 页面模块 | 作用 |
|---|---|
| Dashboard | KPI、批量任务启停、进度 |
| 报告列表 | 上传、筛选、触发审核 |
| 审核工作台 | 主作业面 |
| 问题中心 | 全局问题与导出 |
| 规则 / 公式编辑 | 规则治理（六 Tab） |
| 文档库 | 材料浏览/上传（定期报告实接，其余偏示意） |
| 知识库管理 | 产品主数据 + 报告模板 + 历史问题文档 |
| 分析 / 管理 | 统计、用户与系统配置 |

详见 [前端图谱](frontend.md) · [文档库与规则引擎](docs-and-rules-pages.md) · [知识库管理](knowledge-base-page.md)。

## 10. 基础设施与权限

**作用**：让上面模块能安全跑起来。

| 能力 | 说明 |
|---|---|
| 认证 RBAC | admin → rule_admin → reviewer → auditor / fund_accountant |
| PostgreSQL | 报告 / 规则 / 问题等 |
| Redis | 任务进度、限流、规则同步 pub/sub |
| 双 LLM | 审核高精度 vs 对话低延迟（可独立配置回退） |
| 安全与可观测 | 上传鉴权、限流、审计日志、健康检查 / metrics |

详见 [系统架构](architecture.md) · [外部集成](integrations.md) · [业务流程 · RBAC](business-flows.md#5-rbac-角色体系)。

## 与代码分层的对应

| 本篇能力模块 | 主要落点（图谱文件） |
|---|---|
| 1 接入/批量 | [business-flows §1.1](business-flows.md#11-批量处理流程文件夹扫描管线) |
| 2 解析提取 | [backend-modules](backend-modules.md) · fund_extractor |
| 3 编排 | [business-flows §1](business-flows.md#1-端到端审核主流程) |
| 4 数值 U/B | [business-flows §2](business-flows.md#2-u--b--c-审核通道a-已退役) · UFA |
| 5 文字 C | 同上 |
| 6 工作台 | [frontend](frontend.md) |
| 7 Robot | [business-flows §4](business-flows.md#4-审文对话robot流程) |
| 8 规则治理 | [business-flows §6](business-flows.md#6-规则治理流程策略-a) · [docs-and-rules-pages](docs-and-rules-pages.md) |
| 9 前端页面 | [frontend](frontend.md) · [docs-and-rules-pages](docs-and-rules-pages.md) · [knowledge-base-page](knowledge-base-page.md) |
| 10 底座 | [architecture](architecture.md) · [integrations](integrations.md) |
