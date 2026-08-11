# 知识图谱 · 后端模块依赖

[← 返回总览](README.md) | 相关：[完整知识图谱](project-knowledge-graph.md) · [架构](architecture.md) · [业务流程](business-flows.md) · [数据模型](data-model.md)

> 路径根：`backend/`。主应用包为 `app/`，领域子系统为 `src/fund_extractor/`。服务清单与调用关系详见 [完整知识图谱 §E](project-knowledge-graph.md#e-后端分层与关键服务)。

## 模块依赖总图

```mermaid
graph TB
    MAIN["app/main.py<br/>~30 路由 · 中间件 · lifespan"]

    subgraph ROUTERS["app/routers/"]
        R_REPORTS["reports.py<br/>上传/审核触发/下载"]
        R_ISSUES["issues.py<br/>状态流转"]
        R_ROBOT["robot.py<br/>审文对话 SSE"]
        R_RULES["rules.py<br/>统一规则/版本/审批/dry-run"]
        R_RULETABLES["规则表路由群<br/>extraction_rules · reconciliation_rules_excel<br/>account_extraction_rules · fund_info"]
        R_RECON["reconciliation.py<br/>勾稽矩阵/跨期/UFA 查询"]
        R_CL["channel_l.py<br/>技能 CRUD + 按需 runs"]
        R_ADMIN["admin · scanner · scan_tasks<br/>page_config · dictionary · metrics<br/>memory · text_audit_config"]
    end

    subgraph SERVICES["app/services/"]
        S_PIPE["audit_pipeline.py<br/>★ 审核总编排"]
        S_AGG["result_aggregator.py<br/>persist_pipeline_issues"]
        S_RULES["rules_engine.py<br/>仅 dry-run/管理端（A 已退役）"]
        S_DISP["rule_execution_dispatcher.py<br/>按 engine_type 路由"]
        S_DSL["dsl_engine.py"]
        S_DBV["db_validator.py<br/>B 通道"]
        S_CU["channel_u_service.py<br/>U 通道"]
        S_TEXT["text_auditor.py<br/>C 通道"]
        S_CL["channel_l_runtime.py<br/>L 通道唯一 LLM 循环"]
        S_ROBOT["robot_service.py<br/>对话上下文构建"]
        S_EXTR["extraction.py /<br/>extraction_dispatcher.py<br/>LLM 结构化提取"]
        S_SCAN["scanner.py → extraction_pipeline.py<br/>文件夹扫描链"]
        S_UFA_RM["ufa/rules_manager.py<br/>UFA 规则 DB-only"]
        S_UFA_DB["ufa/db_config_loader.py<br/>读独立业务表"]
        S_GOV["rule_registry_service.py<br/>rule_version_service.py"]
        S_SYNC["worker_sync_service.py<br/>多 worker 规则同步"]
    end

    subgraph FE["src/fund_extractor/"]
        FE_ORCH["pipeline/orchestrator.py<br/>ExtractPipeline"]
        FE_ENG["reconciliation/engine.py<br/>ReconciliationEngine"]
        FE_EVAL["reconciliation/evaluator.py<br/>FormulaEvaluator"]
        FE_FORMULA["formula_parser · formula_ast<br/>formula_cache · formula_semantics"]
        FE_DL["reconciliation/data_loader.py"]
    end

    subgraph CORE["app/core/"]
        C_LLM["llm_client.py<br/>重试/熔断/流式"]
        C_SEC["security.py · rbac.py<br/>JWT + 角色"]
        C_DB["database.py"]
        C_REDIS["redis_client.py"]
        C_MISC["config · metrics · circuit_breaker<br/>rate_limiter · file_safety<br/>data_access · db_sheet_crud"]
    end

    MAIN --> ROUTERS
    R_REPORTS --> S_PIPE
    R_REPORTS --> S_EXTR
    R_ISSUES --> C_MISC
    R_ROBOT --> S_ROBOT
    R_RULES --> S_GOV
    R_RULES --> S_DISP
    R_RULES --> S_SYNC
    R_RULETABLES --> C_MISC
    R_RECON --> S_DBV

    R_CL --> S_CL
    S_PIPE --> S_EXTR
    S_PIPE --> S_CU
    S_PIPE --> S_DBV
    S_PIPE --> S_TEXT
    S_PIPE -.->|可选| S_CL
    S_PIPE --> S_AGG
    S_SCAN --> S_PIPE
    R_RULES --> S_RULES

    S_RULES --> S_DISP
    S_DISP --> S_DSL
    S_DISP --> S_UFA_RM
    S_CU --> FE_ORCH
    S_CU --> FE_ENG
    S_CU --> S_UFA_RM
    S_UFA_RM --> S_UFA_DB
    FE_ENG --> FE_EVAL
    FE_ENG --> FE_FORMULA
    FE_ENG --> FE_DL

    S_TEXT --> C_LLM
    S_CL --> C_LLM
    S_ROBOT --> C_LLM
    S_EXTR --> C_LLM
    SERVICES --> C_SEC
    SERVICES --> C_DB
    S_SYNC --> C_REDIS

    style S_PIPE fill:#ffe0b2
    style S_CL fill:#f3e5f5
    style FE fill:#f3e5f5
    style CORE fill:#e8f5e9
```

## 路由清单（实体：文件 → 前缀 → 职责）

| Router 文件 | URL 前缀 | 职责 | 关键依赖 |
|---|---|---|---|
| `auth.py` | `/api` | 登录/刷新/注册/改密 | `core.security`, `rate_limiter` |
| `reports.py` | `/api` | 报告上传、列表、审核触发、下载、清空 | `audit_pipeline`, `export` |
| `issues.py` | `/api` | 问题列表、状态流转、导出 | `core.data_access` |
| `tasks.py` | `/api` | 任务进度、事件流 | `core.redis_client` |
| `robot.py` | `/api` | 审文对话（SSE）、历史 | `robot_service` |
| `analytics.py` | `/api` | 仪表盘(`dashboard`→Dashboard) + 统计分析九模块数据（summary/trend/…）；页面说明见 [统计分析](analytics-page.md) | `analytics_*` |
| `admin.py` | `/api` | 用户列表/编辑、系统配置；审计日志函数存在但装饰器缺失；页面说明见 [系统管理](admin-page.md) | `audit_logger` |
| `rules.py` | `/api` | 统一规则/分类树/测试/dry-run/版本/审批/Worker 状态 | `rule_registry_service`, `rule_execution_dispatcher`, `rule_version_service`, `worker_sync_service` |
| `scanner.py` | `/api` | 文件夹扫描启停/配置/状态 | `services.scanner` |
| `scan_tasks.py` | `/api/scan-tasks` | 扫描日志、分类、重试 | `scanner`, `extraction_pipeline` |

> **批量扫描链**：`scanner` → `extraction_pipeline`（Semaphore≤3）→ `run_audit_pipeline(audit_only=True)`。完整流程与看板五阶段对照见 [业务流程 §1.1](business-flows.md#11-批量处理流程文件夹扫描管线)。
| `audit_tasks.py` | `/api/audit-tasks` | 审核任务详情 | 模型层 |
| `extraction_profiles.py` | `/api/extraction-profiles` | 提取规则配置 CRUD | 模型层 |
| `extraction_rules.py` | `/api/extraction-rules` | 表格提取规则 CRUD（ExtElementRule/ExtNamingRule/ExtRule31） | `db_sheet_crud`, `ufa.rule_change` |
| `account_extraction_rules.py` | `/api/account-extraction-rules` | 账务数据提取规则 CRUD | `db_sheet_crud`, `ufa.account_rule_sync` |
| `reconciliation_rules_excel.py` | `/api/recon-rules` | 勾稽规则表 CRUD（四张 sheet） | `db_sheet_crud`, `ufa.rule_change` |
| `reconciliation.py` | `/api` | 验证摘要、勾稽矩阵、跨期、UFA 字段/结果导出 | `data_resolver`, `db_validator` |
| `formula_editor.py` | `/api/formula-editor` | 公式批量校验、dry-run | `ufa.fund_extractor_bridge`, `pg_data_loader` |
| `fund_info.py` | `/api/fund-info` | 基金信息表 CRUD | `db_sheet_crud` |
| `funds.py` | `/api` | 基金产品 CRUD/导入 | 模型层 |
| `account_data.py` | `/api` | 报告级账务文件/字段管理 | `ufa.account_service` |
| `audit_data.py` | `/api` | 审计报告文件/字段管理 | `ufa.audit_service` |
| `page_config.py` | `/api/page-config` | 页面模块/视图状态/草稿持久化 | `page_config_service` |
| `channel_l.py` | `/api`（`/channel-l/*`） | 技能 CRUD/版本/回滚/导入导出 + 按需 runs | `channel_l_runtime`, `channel_l_skills` |
| `text_audit_config.py` | `/api/text-audit-config` | 通道 C 审核参数/提示词 | `text_audit_config_service` |
| `memory.py` | `/api/memory` | 文件系统记忆 CRUD/propose | `memory_service` |
| `dictionary.py` / `metrics.py` / `search.py` / `docs.py` / `templates.py` / `issue_library.py` | `/api*` | 字典 / Prometheus / 搜索 / 文档库 / 模板 / 问题库 | 各异 |

## 审核编排核心：audit_pipeline.py

```mermaid
graph LR
    P["audit_pipeline.run_audit_pipeline"] --> PRE["preprocessor /<br/>docx_preprocessor"]
    P --> EXT["extraction +<br/>extraction_dispatcher"]
    P --> CH{"并行审核 U∥B∥C"}
    CH --> B["db_validator<br/>(B)"]
    CH --> U["channel_u_service<br/>(U，仅 DOCX)"]
    CH --> C["text_auditor<br/>(C)"]
    B & U & C --> L{"channel_l_runtime?<br/>audit_channel_l_enabled"}
    L --> AGG["result_aggregator<br/>persist_pipeline_issues"]
    AGG --> DB[("audit_issue 表")]
```

> 通道 A（`rules_engine`）仅管理端 dry-run；按需 L 由 `workers/channel_l_worker.py` 执行，不在 API 进程内跑。

## 统一规则执行调度：rule_execution_dispatcher.py

| engine_type | 路由到 | 说明 |
|---|---|---|
| `dsl` | `services/dsl_engine.evaluate_dsl` | DSL 表达式求值 |
| `ufa_ast` | `ufa/rules_manager` AST 缓存 + `fund_extractor/reconciliation/evaluator` | 预编译公式 AST |
| `regex` | 本地 `re.findall` | 正则规则 |

批量执行特性：排序、灰度过滤、异常隔离、去重、写 `RuleExecutionLog`。

## fund_extractor 子系统（backend/src/fund_extractor/）

```mermaid
graph TB
    subgraph 抽取管线["抽取管线"]
        ORCH["pipeline/orchestrator.py<br/>ExtractPipeline"]
        ORCH --> ADP["adapters/docx_raw.py"]
        ORCH --> PARSE["parser/report_parser.py<br/>parser/table_detector.py"]
        ORCH --> NAME["naming/keyword_matcher.py<br/>naming/table_namer.py<br/>标准表名匹配+多份额展开"]
        ORCH --> EXTR["extraction/field_extractor.py<br/>generic_extractor · paragraph_extractor<br/>special_tables · period_splitter"]
        ORCH --> CLEAN["cleaning/cleaner.py"]
        ORCH --> STORE["ufa/store.py → output/sqlite_sink.py"]
    end

    subgraph 勾稽引擎["Reconciliation 勾稽引擎"]
        ENG["reconciliation/engine.py<br/>ReconciliationEngine"]
        ENG --> DL["data_loader.py<br/>SQLiteReconciliationDataLoader"]
        ENG --> FILT["规则过滤<br/>基金类型/新基金/历史缺失<br/>份额/跨期前缀"]
        ENG --> EVAL["evaluator.py<br/>FormulaEvaluator<br/>AST 求值+容差判断"]
        ENG --> FP["formula_parser → formula_ast<br/>formula_cache → formula_semantics"]
    end

    STORE --> DL

    style 勾稽引擎 fill:#f3e5f5
```

## app/core/ 基础设施（被依赖关系）

| 模块 | 职责 | 主要消费者 |
|---|---|---|
| `config.py` | Pydantic Settings（DB/LLM/Redis/上传/扫描/UFA） | 全应用 |
| `database.py` | engine / SessionLocal / get_db | 全部 routers/services |
| `security.py` + `rbac.py` | JWT、密码哈希、`get_current_user`、`require_role`、层级角色 | 全部路由 |
| `llm_client.py` | OpenAI 兼容客户端（JSON/流式/重试/熔断/temperature 自动降级） | `text_auditor`, `robot_service`, `extraction` |
| `circuit_breaker.py` | LLM 熔断器 | `llm_client`, metrics |
| `metrics.py` | Prometheus counter/gauge | `llm_client`, metrics router |
| `redis_client.py` | Redis 连接池 | tasks router, `worker_sync_service` |
| `rate_limiter.py` | Redis 滑动窗口登录限流 | auth |
| `file_safety.py` | 上传路径安全解析 | reports, docs, scanner |
| `data_access.py` | 报告/问题查询与基金白名单访问控制 | issues, reports, robot |
| `db_sheet_crud.py` | 类 Excel 行式规则表通用 CRUD | 各规则表 router |
