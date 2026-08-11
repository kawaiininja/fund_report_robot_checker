# 完整项目知识图谱

[← 返回总览](README.md)

> **扫描日期**：2026-08-07（代码实扫，非仅复述 AGENTS.md）  
> **定位**：公募基金定期报告（季报/半年报/年报）智能审核与辅助修订系统。  
> **栈**：FastAPI + Vue 3；管线 = 解析 → 抽取 → **U + B + C +（可选）L** → 问题落库 → 工作台。  
> **重要变更**：通道 A 已退役；通道 L 已落地；生产 compose 含 frontend 镜像与 `channel-l-worker`。

---

## A. 一句话定位

**定期报告数字员工**：DOCX/PDF 上传或目录扫描 → 结构化抽取 → 数值硬勾稽（通道 U / UFA）+ 库校验（B）+ LLM 文字审核（C）+ 可选技能化 LLM（L）→ `audit_issue` 落库 → 审核工作台复核与修复建议。

---

## B. 目录树（职责）

```
数字员工/
├── AGENTS.md                 # AI/开发权威指南（陷阱/矩阵/架构）
├── README.md                 # 人类入门
├── docker-compose.yml        # 开发：api + postgres + redis
├── docker-compose.prod.yml   # 生产：frontend(nginx) + api(4w) + channel-l-worker + pg + redis
├── backend/
│   ├── app/
│   │   ├── main.py           # 入口；顶部 ensure_fund_extractor_path()
│   │   ├── seed.py
│   │   ├── core/             # config / DB / JWT / RBAC / LLM / Redis / 中间件 / metrics
│   │   ├── models/models.py  # 全量 ORM（~55 表级实体）
│   │   ├── schemas/          # Pydantic DTO
│   │   ├── routers/          # ~30 路由模块，挂 /api
│   │   ├── services/         # pipeline / 通道 / 规则 / UFA / robot / scanner …
│   │   ├── workers/          # channel_l_worker（按需 L）
│   │   └── utils/
│   ├── src/fund_extractor/   # 纯规则抽取 + 勾稽引擎（PYTHONPATH 注入）
│   ├── alembic/versions/     # 迁移（001–014 + 哈希前缀）
│   ├── scripts/              # 运维 / 诊断 / 规则迁移 / 重跑勾稽
│   ├── config/reconciliation_rules.yaml
│   ├── tests/
│   └── Dockerfile
├── frontend/
│   ├── src/{views,api,stores,components,router,utils,composables}
│   ├── Dockerfile + nginx.conf   # 生产静态托管
│   └── package.json
├── docs/
│   ├── agents/               # ★ 本知识图谱目录
│   ├── channel-l/            # 通道 L 设计
│   ├── rule_engine/          # Excel 规则源
│   ├── knowledge_base/       # 知识库 + memory/
│   ├── PRD_v1.md / TDD_v3.md / architecture.md
│   └── channel-a-retirement.md / deploy-tls.md
├── .github/workflows/ci.yml
├── .cursor/agents/
├── output/                   # fund_extractor 产物（非代码）
└── dump.rdb                  # Redis 快照（勿提交）
```

---

## C. 运行时组件图

```mermaid
graph TB
  UI["Vue3 SPA :5173 / prod nginx:8080"]
  API["FastAPI app.main :8000"]
  PIPE["audit_pipeline"]
  U["channel_u_service"]
  B["db_validator"]
  C["text_auditor"]
  L["channel_l_runtime"]
  LW["channel_l_worker 独立进程"]
  FE["fund_extractor.ReconciliationEngine"]
  UFA["ufa/rules_manager DB-only"]
  PG[(PostgreSQL)]
  REDIS[(Redis)]
  LLM[Moonshot/Kimi LLM]

  UI -->|/api JWT| API
  UI -->|SSE /api/robot| API
  API --> PIPE
  PIPE --> U & B & C
  PIPE -->|audit_channel_l_enabled| L
  U --> UFA --> FE
  U & B & C & L --> PG
  L -.->|按需 queued| LW
  LW --> L
  C & L --> LLM
  API --> REDIS
```

**依赖方向（文字）**

```
浏览器 → Axios/JWT → routers → services → models/PG
       → fetch SSE → robot_service → LLM
       → /uploads/* → AuthorizedUploadsMiddleware

lifespan → DB 探活 → seed_page_modules → UFARulesManager(DB-only)
        → worker_sync reload listener → [可选 scanner]
        → resume_interrupted_pipelines → page_config 日清理

上传/扫描 → extraction_pipeline → audit_pipeline
  → DOCX: preprocessor → html_converter(+numbering)
  → PDF: pdfplumber（通道 U 跳过）
  → ExtractionDispatcher → extracted_*
  → gather(U ∥ B ∥ C) → [可选 L filter] → persist_pipeline_issues

按需 L：channel_l API → audit_skill_run(queued)
      → channel_l_worker SKIP LOCKED → runtime 执行（API 进程不跑按需）
```

---

## D. 端到端审核数据流

| 步骤 | 行为 | 关键文件 |
|------|------|----------|
| 0 接入 | 上传或 scanner 分拣 | `routers/reports.py`, `services/scanner.py`, `utils/filename_parser.py` |
| 1 类型 | DOCX vs PDF；路径安全 | `docx_parser`, `core/file_safety.py` |
| 2 模板 | `ReportTemplateRegistry` / `ExtractionProfile` | `report_template.py` |
| 2.5 解析 | DOCX 修/转/算；PDF 提文本 | `docx_preprocessor.py`, `docx_html_converter.py`, `docx_numbering.py`, `parser.py` |
| 落结构 | `raw_text` / `content_html` / `parsed_structure` | `models.Report`, `audit_pipeline.py` |
| 3 抽取 | LLM 可选 + `ExtractionDispatcher` | `extraction.py`, `extraction_dispatcher.py`, `extraction_persistence.py` |
| 3.5 数值 | **U**（DOCX only）+ **B** | `channel_u_service.py`, `db_validator.py` |
| 3.5 文字 | **C** + 置信度降级 | `text_auditor.py`, `text_audit_config_service.py` |
| 4 通道 L | 全局闸 `audit_channel_l_enabled`（缺省关） | `channel_l_runtime.py` |
| 5 落库 | `persist_pipeline_issues`（diff / force_rerun） | `result_aggregator.py` → `audit_issue` |
| 6 进度 | Redis / tasks / scan_log | `routers/tasks.py`, `scanner.py` |
| 7 工作台 | 内容 + issues + 高亮 | `AuditWorkbenchView.vue`, `useAuditWorkbench.ts` |

**通道开关**（`system_config`）

| 开关 | 缺省 | 语义 |
|------|------|------|
| `audit_channel_u/b/c_enabled` | 开 | 仅 `"false"` 关闭 |
| `audit_channel_l_enabled` | **关** | 仅 `"true"` 开启（流水线 fail-closed） |
| `audit_channel_l_ondemand_enabled` | 开 | 按需 L（fail-open）；health 暴露 |

```mermaid
flowchart TB
  START(["上传 / 扫描"]) --> PARSE["解析 DOCX/PDF"]
  PARSE --> HTML["content_html + parsed_structure"]
  HTML --> EXT["提取 extracted_* / UFA fields"]
  EXT --> CHAN{"并行审核"}
  CHAN --> U["U: UFA 勾稽"]
  CHAN --> B["B: DB 校验"]
  CHAN --> C["C: LLM 文字"]
  U & B & C --> L{"L filter?<br/>audit_channel_l_enabled"}
  L -->|是| LF["channel_l_runtime"]
  L -->|否| AGG
  LF --> AGG["result_aggregator → audit_issue"]
  AGG --> WB(["审核工作台"])
```

---

## E. 后端分层与关键服务

**分层单向**：Router → Schema → Service → Model；Core 横切。

| 服务 | 职责 | 调用方 |
|------|------|--------|
| `audit_pipeline.py` | 审核总编排 | reports / extraction_pipeline / tasks |
| `extraction_pipeline.py` | 提取管线 + 并发限制 + 中断恢复 | lifespan / scanner / reports |
| `channel_u_service.py` | 通道 U 闭环 | audit_pipeline |
| `db_validator.py` | 通道 B | audit_pipeline |
| `text_auditor.py` | 通道 C | audit_pipeline |
| `channel_l_runtime.py` | L filter/discover/按需台账 | pipeline / channel_l router / worker / robot |
| `channel_l_skills.py` / `channel_l_markdown.py` | 技能治理 / MD 导入导出 | channel_l router |
| `result_aggregator.py` | issue 持久化合并 | audit_pipeline |
| `rules_engine.py` | **仅** dry-run/管理端（流水线不调） | rules / dispatcher |
| `rule_execution_dispatcher.py` | 按 `engine_type` 调度 | rules dry-run/test |
| `rule_registry_service.py` | 统一规则视图 | rules |
| `rule_version_service.py` | 版本 / ruleset_revision | rules / worker_sync |
| `worker_sync_service.py` | Redis 热重载 + 心跳 | lifespan / rules |
| `ufa/rules_manager.py` | UFA 内存快照 DB-only | lifespan / channel_u / health |
| `ufa/db_config_loader.py` | 读 recon_*/ext_*/fund_* | rules_manager / channel_u |
| `ufa/pg_data_loader.py` / `pg_sink.py` | 勾稽读写桥 | channel_u → ReconciliationEngine |
| `ufa/extract_pipeline_service.py` | 桥接 fund_extractor 提取 | channel_u |
| `ufa/fund_extractor_bridge.py` | PYTHONPATH 注入 | main 顶部 |
| `ufa/recon_rule_sync.py` | UI 表 ↔ recon_audit_detail 双写 | recon-rules API |
| `robot_service.py` | 对话 / 复核 / KG / 意图 | robot / pipeline L |
| `robot_channel_l_tools.py` | 机器人触发按需 L | robot |
| `scanner.py` | 文件夹扫描入库 | lifespan / scanner routers |
| `memory_service.py` | 文件系统记忆（非 ORM） | memory router / channel_l |
| `page_config_service.py` | 页面模块 / 状态 / 草稿 | page_config / lifespan |
| `text_audit_config_service.py` | 通道 C 配置快照 | text_audit_config / text_auditor |
| `kg_service.py` | 知识图谱文档（默认 `docs/agents`） | robot |
| `workers/channel_l_worker.py` | 按需 L 执行器 | compose / `python -m` |
| `core/llm_client.py` | audit/chat 双客户端 + 熔断 | LLM 调用方 |
| `core/rbac.py` | ROLE_HIERARCHY + require_role | 几乎所有 router |

**fund_extractor**（`backend/src/fund_extractor/`）

| 路径 | 职责 |
|------|------|
| `pipeline/orchestrator.py` | CLI / 桥接提取 |
| `extraction/*` | 字段 / 特殊表 |
| `reconciliation/engine.py` | Channel U 权威勾稽执行 |
| `cli.py` | `extract-only` |
| `ufa/address.py` | 地址映射（与 `app/services/ufa/address.py` 双份，改时注意） |

---

## F. 前端模块与页面地图

**入口**：`main.ts` → `App.vue`（侧栏 `appStore.navItems` + RobotFab + 全局搜索）

| 路由 | View | 角色 | 说明 |
|------|------|------|------|
| `/login` | LoginView | public | JWT |
| `/dashboard` | DashboardView | — | 仪表盘 / 批量监控 |
| `/reports` | ReportsView | — | 报告中心 |
| `/audit`, `/audit/:reportId` | AuditWorkbenchView | — | 工作台 |
| `/issues` | IssuesView | — | 问题中心 |
| `/docs` | DocsView | — | 文档库 |
| `/rules` | RulesView | — | 分类 / 基金信息 / 提取 / 钩稽 / 公式编辑器 |
| `/formula-editor` | redirect → `/rules?tab=formulaEditor` | | |
| `/capabilities` | CapabilityCenterView | admin | 能力中心（含 MemoryPanel） |
| `/knowledge-base` | KnowledgeBaseView | — | 基金 / 模板 / 问题库 |
| `/analytics` | AnalyticsView | — | 九大统计模块 |
| `/admin` | AdminView | admin | 用户 / 配置 / 扫描 |
| `/robot-diary` | RobotDiaryView | — | 审文日记 |

**工作台 composable**

```
AuditWorkbenchView.vue
 └─ useAuditWorkbench.ts  ← stores/audit + api
     ├─ highlight.ts
     ├─ issuePresentation.ts
     ├─ auditPanelClassification.ts
     ├─ reconLocate.ts
     ├─ SubmitReviewModal.vue
     └─ VersionHistoryModal.vue
```

**Stores**：`app.ts`（用户/导航/批量）、`audit.ts`（当前报告/issues）  
**API 约定**：`api/*.ts` 做 `mapXxx` snake→camel；**例外** `fund.ts` 仍暴露 snake_case。  
**消毒**：`utils/sanitize.ts` — `sanitizeReportHtml` / `sanitizeChatHtml`。

---

## G. 规则 / UFA / 通道体系

```mermaid
flowchart LR
  Excel["docs/rule_engine/*.xlsx"] -->|import| Standalone["独立表 fund_*/ext_*/recon_*"]
  Standalone -->|双写| Detail["recon_audit_detail 运行时权威"]
  Detail --> DbLoader["DbConfigLoader"]
  DbLoader --> Mgr["UFARulesManager"]
  Mgr --> CU["Channel U"]
  CU --> Eng["ReconciliationEngine"]
  Eng --> UFARes["ufa_reconciliation_*"]

  Unified["unified_rule + classification_rule"] --> Disp["RuleExecutionDispatcher"]
  Disp -.->|审核管线不调用| X["退役通道 A"]
  Unified --> RulesUI["Rules 页·报告分类"]
  Standalone --> RulesUI2["Rules 页·提取/钩稽"]
```

| 通道 | 状态 | 实现 | 典型 issue_source |
|------|------|------|-------------------|
| A | **退役** | `rules_engine` 仅 dry-run；见 `docs/channel-a-retirement.md` | 历史 `rule` |
| U | 主数值 | `channel_u_service` + UFA + ReconciliationEngine | `data_validator` |
| B | 库校验 | `db_validator` | `data_validator` |
| C | 文字 LLM | `text_auditor` + `text_audit_*` | `ai_audit` |
| L | 技能 LLM | `channel_l_runtime` + `audit_skill*` + worker | 复核过滤 / 发现 |

**统一规则栈**（迁移 011；影子子表已 DROP）：  
`rule_category` / `unified_rule` / `classification_rule` / `rule_version` / `rule_execution_log` / `rule_test_case` / `rule_approval` / `ruleset_revision` / `rule_worker_heartbeat`

**独立业务表**：  
`fund_category_info`, `fund_table_info`, `ext_element_rule`, `ext_naming_rule`, `ext_rule_31`, `ext_account_rule`, `recon_current_rule`, `recon_cross_rule`, `recon_audit_report_rule`, `recon_accounting_data_rule`, `recon_audit_detail`

**UFA 加载**：DB-only（`RULE_SOURCE` / `UFA_RULES_DIR` 已从 Settings 移除）；`UFA_RULES_FAIL_FAST` 控制启动失败。  
**双写陷阱**：改勾稽必须同步 UI 表 + `recon_audit_detail`；校验 `scripts/check_recon_dual_write_consistency.py`。

---

## H. 数据模型知识图

| 表 / 族 | 用途 | 主要读写 |
|---------|------|----------|
| `users` | 用户 / 角色 / 基金范围 | auth, admin |
| `fund` | 基金产品 | funds, reports, scanner |
| `report` | 报告正文与状态 | reports, pipeline, 工作台 |
| `audit_issue` | 审核问题 | pipeline, issues, 工作台, L |
| `rule` / `rule_config` | 旧规则 / DSL | rules dry-run |
| `audit_session` / `robot_chat_message` | 审文会话 | robot |
| `audit_logs` | 不可变审计 | middleware |
| `audit_task` / `scan_log` | 任务 / 扫描 | audit_tasks, scan_tasks, scanner |
| `extraction_profile` | 按文档类型抽取配置 | pipeline |
| `document` / `template` / `system_config` | 文档 / 模板 / KV 开关 | docs, templates, admin |
| `extracted_*`（5 张） | 结构化提取结果 | extraction_persistence, B |
| `ufa_extraction_run` / `ufa_field_value` | UFA 提取 | channel_u, pg_data_loader |
| `ufa_reconciliation_run` / `ufa_reconciliation_result` | UFA 勾稽 | channel_u, pg_sink |
| 统一规则族 | 治理 / 分类 | rules API |
| 独立 recon/ext/fund 族 | Channel U 配置源 | recon-rules, DbConfigLoader |
| `page_module_*` / `config_change_log` | 页面配置 | page_config |
| `dictionary` | 下拉字典 | dictionary |
| `text_audit_*` | 通道 C 配置 | text_audit_config |
| `audit_skill*` | 通道 L | channel_l, worker |

**非 ORM**：记忆 Markdown 于 `docs/knowledge_base/memory/{pending,confirmed,archived}/`。

---

## I. API 路由地图

| 挂载 | 模块 | 领域 |
|------|------|------|
| `/api/auth` | auth | 登录 / 刷新 / me |
| `/api/reports` | reports | 上传 / 审核 / 内容 / issues / UFA |
| `/api/issues` | issues | 问题列表 / 状态 |
| `/api/tasks` | tasks | 进度 / SSE |
| `/api/robot` | robot | chat SSE / history / diary |
| `/api/analytics` | analytics | 统计 |
| `/api/admin` | admin | 用户 / system-config |
| `/api/rules`, `/api/rule-categories` | rules | 统一规则 / UFA reload |
| `/api/scanner` | scanner | 扫描控制 |
| `/api/search` | search | 全局搜索 |
| `/api/scan-tasks` | scan_tasks | 扫描日志 |
| `/api/audit-tasks` | audit_tasks | 审核任务 |
| `/api/extraction-profiles` | extraction_profiles | 提取配置 |
| `/api/docs` | docs | 文档库 |
| `/api` + reconciliation | reconciliation | validation / ufa-fields / matrix |
| `/api/rule-configs` | rule_config | DSL 配置 |
| `/api` + funds | funds | 基金 CRUD |
| `/api/report-templates` | templates | 标准模板 |
| `/api/issue-library` | issue_library | 历史问题库 |
| `/api/fund-info` | fund_info | 基金信息表 |
| `/api/extraction-rules` | extraction_rules | 表格提取规则 |
| `/api/account-extraction-rules` | account_extraction_rules | 账务提取规则 |
| `/api` + account-data | account_data | 账务数据 |
| `/api` + audit-data | audit_data | 审计报告数据 |
| `/api/formula-editor` | formula_editor | 公式校验 / dry-run |
| `/api/recon-rules` | reconciliation_rules_excel | 勾稽 CRUD / 导入 |
| `/api/page-config` | page_config | 模块 / 状态 / 草稿 |
| `/api/dictionary` | dictionary | 字典 |
| `/api/metrics` | metrics | Prometheus（admin） |
| `/api/text-audit-config` | text_audit_config | 通道 C 配置 |
| `/api/channel-l` | channel_l | skills + runs |
| `/api/memory` | memory | 记忆 CRUD / propose |
| `/api/health` | main 内联 | worker_id / ruleset_revision / UFA 计数 / L ondemand |

---

## J. 配置 / 启动 / 部署

**关键 Settings**（`core/config.py`）：`DATABASE_URL`, `JWT_*`, `LLM_*` / `LLM_CHAT_*`, `UPLOAD_DIR`, `REDIS_URL`, `SCAN_*`, `APP_DEBUG`, `CORS_ORIGINS`, `UFA_RULES_FAIL_FAST`, `KG_DOCS_DIR`。生产拒绝默认 JWT（`APP_DEBUG=false`）。

**本地**：postgres/redis → `alembic upgrade head` → `python -m app.seed` → `uvicorn app.main:app --reload` → `npm run dev`。

**lifespan**：DB → page modules → UFA DB load → reload listener → [scanner] → resume pipelines → page_config cleanup。

| | 开发 compose | 生产 compose |
|--|-------------|--------------|
| 源码挂载 | 是 | 否 |
| workers | 1 + reload | 4 |
| frontend | 本地 npm | nginx:8080 |
| channel-l-worker | 无 | 有 |
| DB/Redis 端口 | 暴露 | 不暴露 |

**健康检查**：`GET /api/health` → version、worker_id、ruleset_revision、rules_source=`db`、recon 计数、extract_pipeline、parse_errors、channel_l_ondemand_enabled。  
**TLS / Redis 密码**：`docs/deploy-tls.md`。

---

## K. 测试与质量门禁

| 层 | 命令 | 说明 |
|----|------|------|
| 后端 | `cd backend && pytest` | SQLite in-memory；`conftest` 注入 fund_extractor path |
| 前端 | `npm test` / `npm run build` | Vitest + vue-tsc |
| CI | `.github/workflows/ci.yml` | main/master；backend pip-audit+pytest；frontend build+test |

重点：`test_channel_a_removed_from_pipeline.py`, `test_channel_u_*`, `test_channel_l_*`, `test_audit_channel_flags.py`, `test_recon_rules_dual_write_api.py`；前端集中在 `audit-workbench/__tests__/`、`api/__tests__/`、部分 Views。无统一 ESLint/ruff CI 门禁。

---

## L. 陷阱 · 技术债 · 检查清单

### 陷阱

1. 勿覆盖 `backend/.env`；LLM 实指向 Moonshot（非 Settings 默认 OpenAI 文案）。
2. 调试字段是 `APP_DEBUG`，不是 `DEBUG`。
3. `ensure_fund_extractor_path()` 必须在任意 `import fund_extractor` 之前。
4. 通道 A 已退役；勿假设流水线跑 `run_rules`。
5. 勾稽双写；绕过 `/api/recon-rules` 会漂移。
6. 同步 Session 可能阻塞事件循环。
7. 已应用 Alembic 迁移禁止改。
8. compose `${VAR:?}` 必填；独立容器名可能是 `audit-postgres` / `audit-redis`。
9. Channel U **仅 DOCX**；PDF 跳过 U。
10. L：流水线缺省关、按需缺省开——语义不同。

### 技术债（相对旧文档校正）

| 项 | 现状 |
|----|------|
| `frontend/Dockerfile` | **已有**，prod compose 已引用 |
| `fund.ts` camelCase | **仍未**映射 |
| 前端 `package.json` version | 仍 `0.0.0`；API version `1.1.0` |
| 旧 agents README（2026-07-22） | 曾画通道 A；**以本文为准** |
| 自动化测试 | 文件数量可观，核心流水线仍偏集成/混合 |

### 任务 → 必改文件

| 任务 | 必改 |
|------|------|
| 新 API | `models.py` → `schemas/` → `services/` → `routers/` → `main.py` → 迁移 → `frontend/src/api/*`+mapXxx |
| 新勾稽规则 | 独立 `recon_*` + 双写 `recon_audit_detail`；经 `/api/recon-rules` |
| 新抽取字段 | dispatcher/persistence + `extracted_*` 或 UFA `ext_*` + 字段映射文档 |
| 新前端页 | `views/*` + `router/index.ts` + `app.ts` navItems + api |
| 改 LLM | `llm_client.py` + circuit_breaker + 调用方 |
| 通道 L 技能 | skills + runtime + worker + `routers/channel_l` + 可选 seed |
| 通道 C 配置 | `text_audit_*` + service + 前端 `textAuditConfig.ts` |

### 修改前检查

- [ ] Schema 变更 → 新 Alembic  
- [ ] 新 API → RBAC + mapXxx  
- [ ] 新 HTML → sanitize*  
- [ ] 勿误用通道 A  
- [ ] 勾稽/抽取先查字段映射文档 + 独立表  

---

## M. 推荐阅读顺序

1. `AGENTS.md` Quick Reference + 陷阱 + §12  
2. **本文**（完整知识图谱）  
3. `backend/app/main.py`（lifespan + 路由）  
4. `audit_pipeline.py`  
5. `channel_u_service.py` + `ufa/rules_manager.py` + `fund_extractor/reconciliation/engine.py`  
6. `channel_l_runtime.py` + `workers/channel_l_worker.py`  
7. `models/models.py`  
8. `frontend/src/router/index.ts` + `audit-workbench/useAuditWorkbench.ts`  
9. `docs/channel-a-retirement.md`、`docs/deploy-tls.md`、`docs/rule_engine/`  
10. 分篇下钻：[architecture](architecture.md) · [backend-modules](backend-modules.md) · [frontend](frontend.md) · [data-model](data-model.md) · [business-flows](business-flows.md)  
11. 动手前查任务矩阵；排查首选 `GET /api/health`

---

## N. 关键文件索引（约 70）

**根与运维**：`AGENTS.md`, `README.md`, `docker-compose.yml`, `docker-compose.prod.yml`, `.github/workflows/ci.yml`, `docs/channel-a-retirement.md`, `docs/deploy-tls.md`, `docs/architecture.md`

**后端入口**：`backend/app/main.py`, `seed.py`, `core/{config,database,rbac,security,llm_client,circuit_breaker,uploads_auth}.py`, `models/models.py`

**管线与通道**：`services/{audit_pipeline,extraction_pipeline,channel_u_service,db_validator,text_auditor,channel_l_runtime,channel_l_skills,result_aggregator,docx_preprocessor,docx_html_converter,extraction_dispatcher,scanner,robot_service,rules_engine,rule_execution_dispatcher,memory_service}.py`, `workers/channel_l_worker.py`

**UFA / fund_extractor**：`services/ufa/{rules_manager,db_config_loader,fund_extractor_bridge,extract_pipeline_service,pg_data_loader,pg_sink,recon_rule_sync,issue_presentation}.py`, `src/fund_extractor/{cli.py,pipeline/orchestrator.py,reconciliation/engine.py,reconciliation/evaluator.py,extraction/field_extractor.py}`

**关键路由**：`routers/{reports,rules,reconciliation,reconciliation_rules_excel,channel_l,robot,admin}.py`

**前端**：`frontend/src/{router/index.ts,stores/{app,audit}.ts,App.vue,views/AuditWorkbenchView.vue,views/audit-workbench/{useAuditWorkbench,highlight,issuePresentation}.ts,views/RulesView.vue,api/client.ts,utils/sanitize.ts}`, `frontend/{Dockerfile,nginx.conf}`

**脚本与规则源**：`backend/scripts/{ensure_ufa_rules_db,seed_channel_l_skills,seed_page_modules,check_recon_dual_write_consistency,migrate_to_standalone_tables}.py`, `docs/rule_engine/{勾稽规则表,表格提取规则表}.xlsx`

---

## 实体关系总览（概念层）

```mermaid
graph LR
  Fund --> Report
  Report --> ExtractedData
  Report --> UFARun
  UFARun --> UFAResult
  Report --> AuditIssue
  UnifiedRule -.->|治理/分类| RulesUI
  ReconTables -->|配置| ChannelU
  ChannelU --> AuditIssue
  ChannelB --> AuditIssue
  ChannelC --> AuditIssue
  ChannelL -->|过滤/发现| AuditIssue
  AuditSkill --> ChannelL
  User -->|RBAC| API
  API --> Report
  Robot --> AuditSession
  MemoryFS -.-> ChannelL
```

---

*本文为 2026-08-07 全库探索落盘版；分篇细节见同目录其他 md。冲突时以代码与本文为准。*
