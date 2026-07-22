# 项目知识图谱 · 总览索引

> **定期报告数字员工**：面向公募基金定期报告（季报/中报/年报）的智能审核与辅助修订系统。
> 核心管线：DOCX/PDF 解析 → 结构化数据抽取 → 规则引擎（A/B/U 通道）+ LLM 文本审核（C 通道）→ 问题生成与修复建议。

本目录以知识图谱形式（实体 + 关系 + Mermaid 图）描述整个项目。生成日期：2026-07-22。

## 图谱导航

| 文件 | 覆盖范围 | 主要实体类型 |
|---|---|---|
| [architecture.md](architecture.md) | 系统分层架构、技术栈、部署拓扑 | 层、服务、基础设施 |
| [backend-modules.md](backend-modules.md) | FastAPI 后端模块依赖 | Router、Service、Core、fund_extractor |
| [frontend.md](frontend.md) | Vue 3 前端结构 | Route、View、Composable、Store、API |
| [data-model.md](data-model.md) | PostgreSQL 表族与关系、Redis 键 | Table、外键、Redis Key |
| [business-flows.md](business-flows.md) | 端到端审核流、状态机、RBAC | 流程、通道、状态、角色 |
| [integrations.md](integrations.md) | LLM、Redis、文件存储、解析库、异步机制 | 外部系统、库、配置 |

## 全局架构图

```mermaid
graph TB
    subgraph 浏览器["浏览器 (localhost:5173)"]
        UI["Vue 3 SPA<br/>Vite + Pinia + Vue Router"]
    end

    subgraph 后端["FastAPI 后端 (localhost:8000)"]
        direction TB
        ROUTERS["routers/<br/>29 个路由注册"]
        PIPELINE["audit_pipeline<br/>审核总编排"]
        CHANNELS{"四通道审核"}
        A["A: rules_engine<br/>规则引擎"]
        B["B: db_validator<br/>DB 验证"]
        U["U: channel_u_service<br/>UFA 底稿勾稽"]
        C["C: text_auditor<br/>LLM 文字审核"]
        FE["src/fund_extractor/<br/>抽取+勾稽子系统"]
        ROUTERS --> PIPELINE --> CHANNELS
        CHANNELS --> A & B & U & C
        U --> FE
    end

    subgraph 数据层["数据层"]
        PG[("PostgreSQL 16<br/>auditdb · ~38 表")]
        REDIS[("Redis 7<br/>任务进度/限流/规则同步")]
        FS[("本地文件系统<br/>/tmp/audit-uploads")]
    end

    subgraph 外部["外部服务"]
        LLM["Kimi LLM API<br/>api.kimi.com/coding/v1<br/>k3(审核) + kimi-for-coding(对话)"]
    end

    UI -- "axios /api (JWT Bearer)" --> ROUTERS
    PIPELINE --> PG
    ROUTERS --> REDIS
    ROUTERS --> FS
    C --> LLM
    ROUTERS -- "审文对话 SSE" --> LLM

    style UI fill:#e1f5ff
    style LLM fill:#fff3e0
    style PG fill:#e8f5e9
    style REDIS fill:#e8f5e9
```

## 核心概念词典（图谱节点类型）

| 节点 | 定义 | 详见 |
|---|---|---|
| **审核管线 (audit_pipeline)** | 报告审核总编排器，驱动解析→提取→四通道→复核→落库 | [business-flows.md](business-flows.md) |
| **A/B/U/C 通道** | 四类并行审核机制：规则引擎 / DB 验证 / UFA 勾稽 / LLM 文字 | [business-flows.md](business-flows.md) |
| **统一规则治理** | UnifiedRule 主表 + 版本/审批/发布 + 执行调度器 | [backend-modules.md](backend-modules.md) |
| **UFA** | 统一字段地址（Unified Field Address）底稿数据稽核子系统 | [backend-modules.md](backend-modules.md) |
| **fund_extractor** | `backend/src/` 下的 DOCX 抽取与勾稽引擎子系统 | [backend-modules.md](backend-modules.md) |
| **审文对话 (robot)** | 基于报告上下文 + 规则检索的 LLM 流式问答 | [business-flows.md](business-flows.md) |
| **审核工作台** | 前端三栏式审核界面（文档树/内容/问题面板） | [frontend.md](frontend.md) |

## 仓库布局

```
数字员工/
├── backend/            # FastAPI 后端
│   ├── app/            # 主应用：routers / services / core / models
│   ├── src/fund_extractor/  # DOCX 抽取 + 勾稽引擎子系统
│   ├── alembic/        # 22 个迁移版本（单线链）
│   ├── scripts/        # 运维/诊断/迁移脚本
│   └── tests/          # pytest
├── frontend/           # Vue 3 + Vite + Pinia
│   └── src/            # views / router / stores / composables / api
├── docs/               # PRD、TDD、规则 Excel、知识库模板
│   └── agents/         # ★ 本知识图谱
├── deliverables/       # 交付物清单
└── docker-compose.yml  # postgres + redis + api
```
