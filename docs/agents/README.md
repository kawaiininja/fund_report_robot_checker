# 项目知识图谱 · 总览索引

> **定期报告数字员工**：面向公募基金定期报告（季报/中报/年报）的智能审核与辅助修订系统。  
> 核心管线：DOCX/PDF 解析 → 结构化抽取 → **数值通道 U（UFA）+ B（DB）** + **文字通道 C（LLM）** + **可选通道 L（技能化 LLM）** → 问题落库 → 工作台。  
> 通道 A（DSL / `@register_rule`）已从审核流水线**退役**。

本目录以知识图谱形式（实体 + 关系 + Mermaid）描述整个项目。  
**完整单篇总图**：[project-knowledge-graph.md](project-knowledge-graph.md)（2026-08-07 代码实扫）。分篇如下，冲突时以完整总图与代码为准。

## 图谱导航

| 文件 | 覆盖范围 | 主要实体类型 |
|---|---|---|
| **[project-knowledge-graph.md](project-knowledge-graph.md)** | **★ 完整项目知识图谱**（目录/管线/通道/表/API/部署/陷阱/文件索引） | 全局 |
| [capability-modules.md](capability-modules.md) | 产品能力模块（接入/提取/编排/U·B·C·L/工作台/机器人/规则/前端/底座） | 能力模块 |
| [architecture.md](architecture.md) | 系统分层、技术栈、部署拓扑 | 层、服务、基础设施 |
| [backend-modules.md](backend-modules.md) | FastAPI 后端模块依赖 | Router、Service、Core、fund_extractor |
| [frontend.md](frontend.md) | Vue 3 前端结构 | Route、View、Composable、Store、API |
| [docs-and-rules-pages.md](docs-and-rules-pages.md) | 文档库 & 规则引擎页面 | Tab、Sheet、API |
| [knowledge-base-page.md](knowledge-base-page.md) | 知识库管理页面 | Tab、文件系统 vs DB |
| [analytics-page.md](analytics-page.md) | 统计分析页面 | Module、API |
| [admin-page.md](admin-page.md) | 系统管理页面 | Tab、配置 |
| [data-model.md](data-model.md) | PostgreSQL 表族与 Redis 键 | Table、外键 |
| [business-flows.md](business-flows.md) | 端到端审核流、批量扫描、状态机、RBAC | 流程、通道 |
| [integrations.md](integrations.md) | LLM、Redis、文件存储、解析库 | 外部系统 |

## 全局架构图

```mermaid
graph TB
    subgraph 浏览器["浏览器 (dev:5173 / prod nginx:8080)"]
        UI["Vue 3 SPA<br/>Vite + Pinia + Vue Router"]
    end

    subgraph 后端["FastAPI 后端 (:8000)"]
        direction TB
        ROUTERS["routers/<br/>~30 个路由注册"]
        PIPELINE["audit_pipeline<br/>审核总编排"]
        CHANNELS{"审核通道"}
        U["U: channel_u_service<br/>UFA 底稿勾稽"]
        B["B: db_validator<br/>DB 验证"]
        C["C: text_auditor<br/>LLM 文字审核"]
        L["L: channel_l_runtime<br/>技能化 LLM（可选）"]
        FE["src/fund_extractor/<br/>抽取+勾稽子系统"]
        LW["channel_l_worker<br/>按需 L 独立进程"]
        ROUTERS --> PIPELINE --> CHANNELS
        CHANNELS --> U & B & C
        PIPELINE -.->|audit_channel_l_enabled| L
        U --> FE
        L -.-> LW
    end

    subgraph 数据层["数据层"]
        PG[("PostgreSQL 16<br/>auditdb")]
        REDIS[("Redis 7<br/>进度/限流/规则同步")]
        FS[("本地文件系统<br/>UPLOAD_DIR + memory/")]
    end

    subgraph 外部["外部服务"]
        LLM["LLM API（OpenAI 兼容）<br/>审核 + 对话；本机常为 Moonshot"]
    end

    UI -- "axios /api (JWT Bearer)" --> ROUTERS
    UI -- "审文对话 SSE" --> ROUTERS
    PIPELINE --> PG
    ROUTERS --> REDIS
    ROUTERS --> FS
    C --> LLM
    L --> LLM
    ROUTERS --> LLM

    style UI fill:#e1f5ff
    style LLM fill:#fff3e0
    style PG fill:#e8f5e9
    style REDIS fill:#e8f5e9
    style L fill:#f3e5f5
```

## 核心概念词典

| 节点 | 定义 | 详见 |
|---|---|---|
| **完整知识图谱** | 单篇总览：目录树、管线、通道、表、API、部署、陷阱、文件索引 | [project-knowledge-graph.md](project-knowledge-graph.md) |
| **产品能力大模块** | 按业务能力划分的模块：接入、提取、编排、数值/文字/技能审核、工作台、机器人、规则、前端、底座 | [capability-modules.md](capability-modules.md) |
| **审核管线** | `audit_pipeline`：解析→提取→U/B/C→可选 L→落库 | [business-flows.md](business-flows.md) |
| **批量处理** | scanner：监控目录→分拣→提取→链式审核 | [business-flows.md](business-flows.md) |
| **U / B / C / L 通道** | UFA 勾稽 / DB 验证 / LLM 文字 / 技能化 LLM；**A 已退役** | [project-knowledge-graph.md](project-knowledge-graph.md#g-规则--ufa--通道体系) |
| **统一规则治理** | UnifiedRule + 分类子表 + 版本/审批；审核管线不自动执行 DSL | [backend-modules.md](backend-modules.md) |
| **UFA** | 统一字段地址；规则 DB-only；双写 `recon_*` + `recon_audit_detail` | [backend-modules.md](backend-modules.md) |
| **fund_extractor** | `backend/src/` 下抽取与勾稽引擎 | [backend-modules.md](backend-modules.md) |
| **审文对话** | 报告上下文 + 规则检索的 LLM 流式问答；可触发按需 L | [business-flows.md](business-flows.md) |
| **审核工作台** | 三栏式界面（文档树/内容/问题面板） | [frontend.md](frontend.md) |
| **文档库 / 规则引擎页** | `/docs`、`/rules`（治理 UI ≠ 退役通道 A） | [docs-and-rules-pages.md](docs-and-rules-pages.md) |
| **知识库 / 统计 / 管理** | `/knowledge-base`、`/analytics`、`/admin` | 对应分篇 |

> **新人 / AI 阅读顺序**：本文 → [完整知识图谱](project-knowledge-graph.md) → [能力大模块](capability-modules.md) → [业务流程](business-flows.md) → 按需下钻架构/后端/前端；权威开发约定见仓库根 `AGENTS.md`。

## 仓库布局

```
数字员工/
├── AGENTS.md                 # AI/开发权威指南
├── backend/                  # FastAPI
│   ├── app/                  # routers / services / core / models / workers
│   ├── src/fund_extractor/   # DOCX 抽取 + 勾稽引擎
│   ├── alembic/              # 迁移
│   ├── scripts/              # 运维/诊断/规则迁移
│   └── tests/
├── frontend/                 # Vue 3 + Vite + Pinia（含生产 Dockerfile）
├── docs/
│   ├── agents/               # ★ 本知识图谱
│   ├── channel-l/            # 通道 L 设计
│   ├── rule_engine/          # Excel 规则源
│   └── knowledge_base/       # 知识库 + memory/
├── docker-compose.yml        # 开发：postgres + redis + api
└── docker-compose.prod.yml   # 生产：frontend + api + channel-l-worker
```

## 与旧版图谱差异（2026-07-22 → 2026-08-07）

| 项 | 旧版 | 现状 |
|----|------|------|
| 审核通道 | 画 A/B/U/C | **U+B+C+可选 L**；A 退役 |
| LLM 复核入口 | `_batch_llm_review` | `channel_l_runtime.run_filter_for_pipeline` |
| 前端生产镜像 | 记为缺失 | `frontend/Dockerfile` + prod compose |
| 表族 | ~38 表 | 含 `text_audit_*`、`audit_skill*`、`ext_account_rule` 等 |
| 记忆 | 未强调 | `memory_service` + `docs/knowledge_base/memory/` |
