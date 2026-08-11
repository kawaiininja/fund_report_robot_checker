# 知识图谱 · 系统架构

[← 返回总览](README.md) | 相关：[**完整知识图谱**](project-knowledge-graph.md) · [能力大模块](capability-modules.md) · [后端模块](backend-modules.md) · [前端](frontend.md) · [数据模型](data-model.md) · [外部集成](integrations.md)

> 本篇按**技术分层**描述系统。完整单篇总图见 [project-knowledge-graph.md](project-knowledge-graph.md)。若需要「产品有哪些大块」，先看 [capability-modules.md](capability-modules.md)。

## 分层架构图谱

```mermaid
graph TB
    subgraph L1["接入层"]
        VITE["Vite Dev Server :5173<br/>代理 /api → :8000"]
        CORS["CORSMiddleware"]
        REQID["RequestIdMiddleware<br/>(trace_middleware)"]
        UPLAUTH["AuthorizedUploadsMiddleware<br/>(uploads_auth)"]
    end

    subgraph L2["路由层 app/routers/ (~30 个注册)"]
        R_BIZ["业务路由<br/>auth · reports · issues · tasks<br/>robot · analytics · search · memory"]
        R_RULE["规则路由<br/>rules · extraction-rules<br/>recon-rules · formula-editor<br/>account-extraction-rules · fund-info"]
        R_ADM["管理路由<br/>admin · scanner · scan-tasks<br/>page-config · dictionary<br/>docs · metrics · channel-l · text-audit-config"]
    end

    subgraph L3["服务层 app/services/"]
        S_PIPE["audit_pipeline<br/>审核总编排"]
        S_EXTRACT["extraction · extraction_dispatcher<br/>extraction_pipeline"]
        S_RULE["channel_u_service · db_validator<br/>text_auditor · channel_l_runtime<br/>(rules_engine 仅 dry-run)"]
        S_GOVERN["rule_registry_service<br/>rule_version_service<br/>rule_execution_dispatcher<br/>worker_sync_service"]
        S_UFA["ufa/ 子包<br/>rules_manager · db_config_loader<br/>extract_pipeline_service · pg_sink"]
        S_MISC["robot_service · scanner<br/>result_aggregator · analytics_* · memory_service"]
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
| 数据库 | PostgreSQL 16（容器 `audit-postgres`） | 单库 `auditdb`，alembic 单线链（001–014 + 哈希前缀） |
| 缓存/消息 | Redis 7（容器 `audit-redis`） | 任务进度、滑动窗口限流、规则重载 pub/sub |
| LLM | OpenAI 兼容 API | 审核/对话双客户端；本机常为 Moonshot（见 `backend/.env`，勿覆盖） |
| 文档解析 | python-docx · pdfplumber · openpyxl/xlrd/pandas | DOCX 走自定义预处理链；PDF 用 pdfplumber |
| 部署 | Docker Compose | 开发：api+pg+redis；生产：frontend(nginx)+api(4w)+channel-l-worker；TLS 见 `docs/deploy-tls.md` |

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
    M->>UFA: load_at_startup() DB-only<br/>读独立 recon_*/ext_*/fund_* + recon_audit_detail
    M->>M: worker_sync_service.start_reload_listener()
    M->>SC: 可选 start_scan_loop（SCAN_WATCH_DIR 非空）
    M->>M: extraction_pipeline.resume_interrupted_pipelines()
    M->>PG: page_config 日清理任务
    Note over M: 应用服务中...（按需 L 由独立 channel_l_worker 进程执行）
    M->>SC: 关闭: 停止扫描
    M->>M: 取消清理 task / 关闭资源
```

## 关键架构决策

1. **单体 FastAPI**：无 Celery/RQ；后台任务用 `BackgroundTasks` / `asyncio.create_task`；按需通道 L 用独立 worker 进程。
2. **双模型 LLM 策略**：高精度审核模型与轻量对话模型分离，配置可独立回退。
3. **确定性数值 + LLM 语义**：硬勾稽走通道 U（+B）；文字走 C；可选技能化复核/发现走 L。通道 A 已退役。
4. **多 worker 规则同步**：Redis pub/sub + `ruleset_revision`；不可用时降级轮询。
5. **策略 A 规则统一治理**：UnifiedRule（分类治理）+ 独立业务表（Channel U 运行时）；审核主路径不跑 `RuleExecutionDispatcher`。
6. **UFA 规则 DB-only**：`RULE_SOURCE`/`UFA_RULES_DIR` 已从 Settings 移除；勾稽 UI 表与 `recon_audit_detail` 必须双写。

## 已知技术债（摘要）

- Pipeline 同步 Session 可能阻塞事件循环
- `frontend/src/api/fund.ts` 未做 snake→camel
- 前端 `package.json` version `0.0.0` 与后端 API `1.1.0` 未对齐
- 核心流水线自动化测试仍偏集成/混合（详见 [完整知识图谱 §L](project-knowledge-graph.md#l-陷阱--技术债--检查清单)）
