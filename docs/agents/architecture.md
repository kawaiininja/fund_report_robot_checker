# 知识图谱 · 系统架构

[← 返回总览](README.md) | 相关：[**能力大模块**](capability-modules.md) · [后端模块](backend-modules.md) · [前端](frontend.md) · [数据模型](data-model.md) · [外部集成](integrations.md)

> 本篇按**技术分层**描述系统。若需要「产品有哪些大块、各自干什么」，先看 [capability-modules.md](capability-modules.md)。

## 分层架构图谱

```mermaid
graph TB
    subgraph L1["接入层"]
        VITE["Vite Dev Server :5173<br/>代理 /api → :8000"]
        CORS["CORSMiddleware"]
        REQID["RequestIdMiddleware<br/>(trace_middleware)"]
        UPLAUTH["AuthorizedUploadsMiddleware<br/>(uploads_auth)"]
    end

    subgraph L2["路由层 app/routers/ (29 个注册)"]
        R_BIZ["业务路由<br/>auth · reports · issues · tasks<br/>robot · analytics · search"]
        R_RULE["规则路由<br/>rules · extraction-rules<br/>recon-rules · formula-editor<br/>account-extraction-rules · fund-info"]
        R_ADM["管理路由<br/>admin · scanner · scan-tasks<br/>page-config · dictionary<br/>docs · metrics"]
    end

    subgraph L3["服务层 app/services/"]
        S_PIPE["audit_pipeline<br/>审核总编排"]
        S_EXTRACT["extraction · extraction_dispatcher<br/>extraction_pipeline"]
        S_RULE["rules_engine · db_validator<br/>channel_u_service · text_auditor"]
        S_GOVERN["rule_registry_service<br/>rule_version_service<br/>rule_execution_dispatcher<br/>worker_sync_service"]
        S_UFA["ufa/ 子包<br/>rules_manager · db_config_loader<br/>extract_pipeline_service · pg_sink"]
        S_MISC["robot_service · scanner<br/>result_aggregator · analytics_*"]
    end

    subgraph L4["基础设施 app/core/"]
        CORE["config · database · security/rbac<br/>llm_client · circuit_breaker · metrics<br/>redis_client · rate_limiter<br/>file_safety · data_access · db_sheet_crud"]
    end

    subgraph L5["领域子系统 backend/src/fund_extractor/"]
        FE_PIPE["pipeline/orchestrator<br/>ExtractPipeline"]
        FE_RECON["reconciliation/engine<br/>ReconciliationEngine + FormulaEvaluator"]
    end

    subgraph L6["数据与外部"]
        PG[("PostgreSQL")]
        REDIS[("Redis")]
        FS[("本地文件存储")]
        LLM["Kimi LLM API"]
    end

    VITE --> CORS --> REQID --> UPLAUTH
    UPLAUTH --> R_BIZ & R_RULE & R_ADM
    R_BIZ --> S_PIPE & S_MISC
    R_RULE --> S_GOVERN & S_UFA
    R_ADM --> S_MISC
    S_PIPE --> S_EXTRACT & S_RULE
    S_RULE --> S_UFA
    S_UFA --> FE_PIPE & FE_RECON
    L3 --> CORE
    CORE --> PG & REDIS & FS & LLM

    style L5 fill:#f3e5f5
    style L6 fill:#e8f5e9
```

## 技术栈节点

| 层 | 技术 | 说明 |
|---|---|---|
| 前端 | Vue 3 · Vite · Pinia · Vue Router · ECharts · axios | SPA，JWT 存 localStorage，401 自动刷新 |
| 后端 | FastAPI · Python ≥3.12 · SQLAlchemy 2 · Pydantic v2 · httpx | 异步优先；同步 DB/CPU 操作用 `asyncio.to_thread` |
| 数据库 | PostgreSQL 16（容器 `audit-postgres`） | 单库 `auditdb`，alembic 管理 22 个迁移 |
| 缓存/消息 | Redis 7（容器 `audit-redis`） | 任务进度、滑动窗口限流、规则重载 pub/sub |
| LLM | Kimi API（OpenAI 兼容） | 审核模型 `k3` + 对话模型 `kimi-for-coding` |
| 文档解析 | python-docx · pdfplumber · openpyxl/xlrd/pandas | DOCX 走自定义预处理链；PDF 用 pdfplumber |
| 部署 | Docker Compose（postgres/redis/api） | 生产 `uvicorn --workers 4`，TLS 终结见 `docs/deploy-tls.md` |

## 应用启动序列（main.py lifespan）

```mermaid
sequenceDiagram
    participant M as app/main.py
    participant DB as PostgreSQL
    participant UFA as ufa.rules_manager
    participant SC as scanner
    participant PG as page_config

    M->>DB: 连通性检查
    M->>M: seed_page_modules.seed_modules()
    M->>UFA: load_at_startup()<br/>从 8 张 DB 规则表加载配置<br/>预编译公式 AST 并缓存
    M->>SC: 可选启动文件夹扫描后台循环
    M->>PG: 启动 page_config 清理后台任务
    Note over M: 应用服务中...
    M->>SC: 关闭: 停止扫描
    M->>M: 关闭 LLM 客户端 / 释放 DB engine
```

## 关键架构决策（来自 docs/TDD_v3.md）

1. **单体 FastAPI**：无 Celery/RQ，后台任务用 FastAPI `BackgroundTasks` + `asyncio.create_task`。
2. **双模型 LLM 策略**：高精度审核模型（提取/复核，JSON 稳定）与轻量对话模型（流式交互）分离，配置可独立回退。
3. **规则引擎 + LLM 双主力**：规则负责"算得对不对"（确定性），LLM 负责"读得懂不懂"（语义）。
4. **多 worker 规则同步**：生产多 uvicorn worker 间通过 Redis pub/sub（`rules.reload`）+ `ruleset_revision` 心跳表同步规则缓存；Redis 不可用时降级轮询。
5. **策略 A 规则统一治理**：统一规则表族（UnifiedRule）+ 业务规则表（ext_*/recon_*）并存，执行统一走 `RuleExecutionDispatcher`。

## 已知技术债（来自 docs/TDD_v3.md / AGENTS.md §13）

- Pipeline 部分同步代码阻塞事件循环的风险
- `rules_engine.py` 单体文件偏大
- 前端 `knowledgeBase.ts` 仍用 localStorage mock，真实 `/knowledge-bases` 端点被注释
