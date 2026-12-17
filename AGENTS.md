<!-- AGENTS.md — 定期报告数字员工 -->
# CODEBUDDY.md This file provides guidance to CodeBuddy when working with code in this repository.
# （即 AGENTS.md，二者等价）

> **定期报告数字员工**：面向公募基金定期报告（季报/半年报/年报）的智能审核与辅助修订系统。前后端分离（FastAPI + Vue 3），核心管线为 DOCX/PDF 解析 → 结构化数据抽取 → 规则引擎（U/B 通道，A 已退役）+ LLM 文本审核（C 通道）+ 通道 L 技能化 LLM 审核 → 问题生成与修复建议。

> 本文档面向 AI 编程助手（CodeBuddy / Cursor / Copilot 等均适用）。如果你刚接触本项目，请通读全文后再动手改代码。

**首次上手顺序**：Quick Reference（启动）→ 常见陷阱（避坑）→ §12 核心架构说明（理解数据流）→ 任务→必改文件矩阵（动手前查）。

### AI Agent 速览（TL;DR）

> 如果你是 AI 编程助手，先读这 5 条建立全局认知，再按需深入各章节。

- **项目本质**：公募基金定期报告智能审核系统。FastAPI + Vue 3 前后端分离。核心管线：DOCX/PDF 解析 → 结构化数据抽取 → 规则引擎（U/B 通道）+ LLM 文本审核（C 通道）+ 通道 L 技能化 LLM 审核 → 问题生成与修复建议。
- **关键入口**：`app/main.py`（lifespan 启动钩子）、`app/services/audit_pipeline.py`（审核主流程）、`frontend/src/views/audit-workbench/`（工作台）。
- **核心不变量**：通道 A（DSL / `@register_rule`）已退役不可用；数值审核走通道 U + B；LLM 复核走通道 L（`channel_l_runtime` 唯一入口 + 独立 worker 执行）；`fund_extractor` 在 `backend/src/` 需 PYTHONPATH 注入；`.env` 禁止覆盖；LLM 实际指向 Moonshot 非 OpenAI。
- **最易踩坑**：`APP_DEBUG` 非 `DEBUG`；docker-compose 需先 export 三个变量；同步 Session 可能阻塞事件循环；已应用的 Alembic 迁移禁止修改。
- **改代码前必查**：§12 任务→必改文件矩阵（定位所有需改文件）+ §14 检查清单（RBAC/schema/sanitize/通道 A 误用）。

## 目录

- [Quick Reference](#quick-reference) — 启动 / 构建 / 测试 / 数据库 / 日志 / 辅助脚本 / 常用地址 / RBAC
- [常见陷阱（Gotchas）](#常见陷阱gotchas) — 动手前必读
- [规则统一治理（策略 A）](#规则统一治理策略-a) — 统一规则表族与执行调度
- [1. 项目概览](#1-项目概览)
- [2. 技术栈](#2-技术栈)
- [3. 关键配置清单](#3-关键配置清单)
- [4. 项目结构与代码组织](#4-项目结构与代码组织)
- [5. 启动流程](#5-启动流程)
- [6. 构建、测试与 Lint](#6-构建测试与-lint)
- [7. 代码风格与开发约定](#7-代码风格与开发约定)
- [8. 测试策略](#8-测试策略)
- [9. 数据库与迁移](#9-数据库与迁移)
- [10. 关键环境变量](#10-关键环境变量)
- [11. 安全注意事项](#11-安全注意事项)
- [12. 核心架构说明](#12-核心架构说明) — 端到端数据流 / UFA 模块 / 前端工作台 composable / 任务→必改文件矩阵
- [13. 已知问题与技术债](#13-已知问题与技术债)
- [14. 修改前检查清单](#14-修改前检查清单)

---

## Quick Reference

### 30 秒速查（已有环境）

```bash
docker start audit-postgres audit-redis                          # 1. 起 DB + Redis
cd backend && uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload  # 2. 起后端
cd frontend && npm run dev                                       # 3. 起前端
# 可选：cd backend && python -m app.workers.channel_l_worker     # 4. 起 Channel L worker
```

> 首次运行或需 Compose 模式见下方完整说明。

### 启动服务（本地开发）

> **前置依赖**：Python ≥ 3.12、Node.js ≥ 18、PostgreSQL 16、Redis 7、Docker

```bash
# 1. 启动 PostgreSQL 与 Redis
#    优先复用已有独立容器（推荐，容器名见 docker ps -a）：
docker start audit-postgres audit-redis
#    或使用项目自带 Compose（注意：docker-compose.yml 用了 ${VAR:?} 必填语法，
#    需先 export，否则会报错退出）：
export POSTGRES_USER=audit POSTGRES_PASSWORD=auditpwd123 JWT_SECRET=dev-secret-change-in-production
docker-compose up -d postgres redis

# 2. 启动后端（.env 已存在则直接读取使用，禁止覆盖）
cd backend
pip install -r requirements-lock.txt         # 首次运行（可复现；改依赖后见 requirements.txt）
alembic upgrade head                          # 首次运行
python -m app.seed                            # 首次运行
uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload

# 3. 启动前端
cd frontend
npm install                                   # 首次运行
npm run dev                                   # 端口 5173，自动代理 /api 到 localhost:8000

# 4.（按需）启动 Channel L worker —— 机器人/API 触发的按需 L 必须单独运行
# 方式 A（推荐）：独立 postgres 容器（docker start audit-postgres）+ 本地 uvicorn
# 必须用本机 backend/.env 的 DATABASE_URL（localhost:5432），与 compose 内 postgres 服务名不互通
cd backend && python -m app.workers.channel_l_worker

# 方式 B：compose 全家桶（api+postgres+redis 均由同一 docker-compose 拉起）时才用 profile
export POSTGRES_USER=audit POSTGRES_PASSWORD=auditpwd123 JWT_SECRET=dev-secret-change-in-production
docker compose --profile channel-l up -d channel-l-worker
```

访问 http://localhost:5173 即可使用。

> **按需 Channel L**：未启动 worker 时，机器人确认启动 filter/discover 后 run 会长期 `queued`；SSE 会在阈值后提示「未被 worker 认领」。停 worker 不影响主流水线审核（通道 U/B/C）。

生产 TLS 终结与 Redis 密码见 [`docs/deploy-tls.md`](docs/deploy-tls.md)。

**关闭**：后端/前端各自 `Ctrl+C`；容器侧 `docker stop audit-postgres audit-redis`（独立容器）或 `docker-compose stop`（compose 容器，保留数据卷），`docker-compose down -v` 清空数据库。

### 构建与测试

```bash
# 后端（每行可独立执行）
cd backend && pytest                                       # 全部测试
cd backend && pytest tests/test_auth.py                    # 单文件
cd backend && pytest tests/test_auth.py::test_func         # 单用例
cd backend && pytest tests/rules/                          # 规则子目录单测
cd backend && pytest tests/fund_extractor/ -k "extract"   # 按用例名过滤子目录
cd backend && pytest -x --tb=short                         # 首败即停

# 后端测试无需手动设置 PYTHONPATH（conftest.py 已自动处理 fund_extractor 路径注入）

# 前端（每行可独立执行）
cd frontend && npm run test                                # Vitest 一次性
cd frontend && npx vitest run src/path/to/file.spec.ts     # 单文件
cd frontend && npx vitest run -t "用例名"                  # 按用例名过滤
cd frontend && npm run test:watch                          # 监听模式
cd frontend && npm run build                               # vue-tsc 类型检查 + Vite 构建
cd frontend && npx vue-tsc --noEmit                       # 单独类型检查（不产出 dist）
cd frontend && npm run preview                             # 预览生产构建
```

### 快速排查

```bash
curl -s http://localhost:8000/api/health | python -m json.tool  # 启动健康检查（首选排查：worker_id / ruleset_revision / UFA 规则来源与计数 / extract pipeline 状态）

# 检查 Channel L 按需任务是否被 worker 认领（queued 过久说明 worker 未启动）
curl -s "http://localhost:8000/api/channel-l/runs?status=queued" | python -m json.tool
```

### 数据库

```bash
cd backend && alembic upgrade head                        # 应用迁移
cd backend && alembic revision --autogenerate -m "描述"   # 新建迁移
cd backend && alembic history                              # 查看迁移版本链
cd backend && python -m app.seed                           # 导入开发种子数据
cd backend && python -m fund_extractor.cli extract-only --report-path <docx> --fund-code <code> --report-type <年报|中报|季报>  # 单通道批量抽取 CLI
```

### 查看日志

```bash
docker-compose logs -f api           # 后端日志（Compose 模式）
docker-compose logs -f postgres      # 数据库日志（Compose 模式）
docker-compose logs -f redis         # Redis 日志（Compose 模式）
# 本地 uvicorn 模式：日志直接输出到终端
```

### 后台运行开发服务器

`npm run dev` 与 `uvicorn --reload` 是长期运行进程，需关闭终端时保持运行可用 `tmux` 或 `nohup`：

```bash
tmux new -s backend -d "cd backend && uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload"
tmux new -s frontend -d "cd frontend && npm run dev"
# tmux attach -t backend  # 随时查看日志
```

### 开发辅助脚本（`backend/scripts/`）

```bash
cd backend
python scripts/rule_coverage.py             # 检查规则覆盖率
python scripts/run_local_audit_flow.py      # 本地跑通审核流水线（不依赖 API）
python scripts/validate_channel_u_phase1.py # 验证 Channel U 阶段一
python scripts/validate_single_channel_coverage.py # 验证单通道覆盖率
python scripts/verify_channel_u_highlight.py # 验证高亮回填
python scripts/backfill_channel_u_highlights.py # 批量回填高亮数据
python scripts/seed_page_modules.py         # 初始化 page_module_registry 种子（迁移 013）
python scripts/ensure_ufa_rules_db.py       # 把 UFA Excel 规则导入 DB（DB-only 模式的导入入口）
python scripts/seed_channel_l_skills.py     # 初始化通道 L 内置技能种子
python scripts/check_rules_drift.py         # 规则三方一致性校验（源配置表↔权威xlsx↔DB，退出码非零即有漂移）
python scripts/check_recon_dual_write_consistency.py # 勾稽规则双表存储一致性校验（见常见陷阱）
python scripts/migrate_extraction_rules_sheets.py  # 提取规则 Excel sheet 结构迁移
python scripts/migrate_recon_remove_seq_column.py  # 勾稽规则表去除 seq 列
python scripts/recon_diagnostic.py          # 勾稽诊断
python scripts/run_channel_u_diagnostic.py  # 通道 U 诊断
```

> **脚本分类约定**：`backend/scripts/` 下脚本分三类——① 通用工具（上表）；② 结构迁移 `migrate_*`（一次性，执行后入库）；③ 历史数据修复 `rerun_*` / `fix_*` / `enable_*` 等（针对特定基金/批次的定点修复，仅作同类问题的参考实现，勿盲目复用）。完整清单用目录浏览即时发现。子包 `scripts/parity/` 为新旧系统并行比对 harness（SOP 与凭据见 `scripts/parity/README.md`，比对产物落 `docs/migration/parity/`）。

### 常用地址

| 服务 | 地址 |
|------|------|
| 后端 API | http://localhost:8000 |
| API 文档（Swagger） | http://localhost:8000/docs |
| API 文档（ReDoc） | http://localhost:8000/redoc |
| 前端开发服务器 | http://localhost:5173 |
| 开发数据库 | postgresql://audit:auditpwd123@localhost:5432/auditdb |
| 健康检查 | `GET /api/health` — 返回 `worker_id` / `ruleset_revision` / UFA 规则来源与计数 / extract pipeline 状态 / `parse_errors` 数量，排查启动问题首选 |

### RBAC 角色层级（速查）

`admin(4) > rule_admin(3) > reviewer(2) > auditor(1) = fund_accountant(1)` — 由 `core/rbac.py` 的 `ROLE_HIERARCHY` 定义，前端路由守卫与后端 `require_role()` 共用。

---

## 常见陷阱（Gotchas）

新实例动手前务必留意，避免重复踩坑：

- `backend/.env` 已存在则**直接读取使用，禁止覆盖**。当前 LLM 实际指向 Moonshot（`LLM_API_BASE=https://api.moonshot.cn/v1`，`LLM_MODEL=kimi-k2.6`），非下方 §10 表格中的 OpenAI 默认值。
- `config.py` 读取的调试开关字段是 `APP_DEBUG`（不是 `DEBUG`）。`.env.example` 与 `README.md` 已统一使用 `APP_DEBUG=true`；若你从旧文档复制配置仍写 `DEBUG=true` 将不生效。
- 复用已有 Docker 容器用 `docker start audit-postgres audit-redis`（独立容器名），不是 compose 默认名；若用 `docker-compose` 需先 `export POSTGRES_USER POSTGRES_PASSWORD JWT_SECRET`（yml 用了 `${VAR:?}` 必填语法）。
- `frontend/src/api/fund.ts` 仍未做 snake_case → camelCase 映射（已知技术债，其他 `api/*.ts` 已遵守）。
- 审核流水线数值通道已退役通道 A（DSL/`@register_rule`）；硬勾稽走通道 U，库校验走通道 B。`UnifiedRule` / Rules 页仍用于规则治理与分类，勿假设 `run_rules` 会在审核中自动执行。历史 `issue_source=rule` 问题保留展示为「规则引擎（历史）」。说明见 [`docs/channel-a-retirement.md`](docs/channel-a-retirement.md)。
- 同步 Session 与 `asyncio.to_thread()` 混用，DB 操作可能运行在事件循环中，长查询会阻塞循环——注意放入线程池或控制时长。
- `docs/字段映射与勾稽校验对应方案.md` 已引入 UFA 统一字段地址中间层，桥接勾稽规则四层定位式与提取结果扁平列名；修改抽取/勾稽字段时先查该文档。
- 应用启动时（`main.py` lifespan）会调用 `services/ufa/rules_manager.py` 加载 UFA 钩稽规则；当前为 **DB-only 模式**（`RULE_SOURCE`/`UFA_RULES_DIR` 已从 Settings 移除，Excel/legacy 路径已弃用），解析失败默认仅打印警告，置 `UFA_RULES_FAIL_FAST=true` 则启动中止。
- `.codebuddy/` 目录存储项目相关数据（团队协作/记忆/自动化任务配置），不是临时缓存，禁止删除。其中 `teams/` 存多 agent 协作状态，`automations/` 存定时任务 TOML 配置，记忆数据供跨会话上下文复用。
- `.env` 中 `SCAN_WATCH_DIR` / `SCAN_TARGET_DIR` 为本机绝对路径，换环境或新实例须确认这些路径存在或置空，否则文件扫描器会异常。（`UFA_RULES_DIR` 已从应用配置移除，仅 `scripts/recon_diagnostic.py` 等诊断脚本通过 `os.environ.get()` 读取，不影响应用主路径。）
- `fund_extractor` 包位于 `backend/src/`（非 `backend/app/`），直接 `import` 会报 `ModuleNotFoundError`；运行时由 `fund_extractor_bridge.py` 的 `ensure_fund_extractor_path()` 注入 `PYTHONPATH`。CLI 调用须确保 `backend/src` 在 `PYTHONPATH` 中。
- **关键执行时序**：`main.py` 第 3-4 行在模块加载最顶部（早于所有其他 import）执行 `ensure_fund_extractor_path()`，这是 app 内任何位置 `import fund_extractor.*` 不报错的根本前提。直接单独 import 某个 service 文件（绕过 main.py）时需自行先调用此函数。
- 钩稽规则当期/跨期为双表存储：独立表（UI）+ `recon_audit_detail`（运行时权威源）。任何绕过 `/api/recon-rules` 端点的直写脚本必须自行双写两表，否则运行时读不到变更；可用 `scripts/check_recon_dual_write_consistency.py` 校验漂移。

### 禁止修改/删除/覆盖的文件

| 文件/目录 | 原因 |
|-----------|------|
| `backend/.env` | 含本机 LLM provider 等实际配置，覆盖会导致功能异常 |
| `.codebuddy/` | 项目协作数据（团队/记忆），非临时缓存 |
| `backend/alembic/versions/*` | 已应用的迁移脚本禁止修改，发现问题须新建迁移修复 |
| `dump.rdb` | Redis 持久化快照，勿提交也勿删除 |
| `output/` | `fund_extractor` 提取产物，非代码但可能被诊断脚本引用 |
| `.cursor/agents/` | AI agent 定义文件（交付评审/对抗评审/技能编排），误改影响审查质量 |
| `docs/knowledge_base/memory/` | 记忆模块运行时存储（pending/confirmed/archived 三状态目录 Markdown + `MEMORY_INDEX.md`），由 `memory_service.py` 管理与重建，勿手工随意编辑；git status 中显示未跟踪属正常 |

---

## 规则统一治理（策略 A）

> 统一规则治理已完成落地：相关迁移脚本与服务文件（`011_create_unified_rule_tables`、`rule_execution_dispatcher.py`、`rule_registry_service.py` 等）均在版本控制中。reconciliation 引擎已从 `feature/audit-panel-classification` 分支合入 `main`——原 `ufa/reconciliation/` 子目录（9 个文件）已删除，勾稽执行引擎迁移至 `fund_extractor/reconciliation/`（通过 `pg_data_loader.py` 桥接）。UFA 规则加载为 **DB-only 模式**（`RULE_SOURCE`/`UFA_RULES_DIR` 已从 Settings 移除）。新环境落地前需先执行 `alembic upgrade head` 与 `backend/scripts/rule_migration/` 下的导入脚本。

> 依据 `docs/规则统一治理实施方案-策略A.md`，四类规则（分类/抽取/比对/一致性校验）从"代码+DB+Excel 三处孤立"收敛为"DB 单一真相源 + Excel 作为导入源 + 统一执行调度"。

### 统一表族（迁移 `011_create_unified_rule_tables`，影子子表已 DROP）

统一栈（Rules 页「报告分类」）：`rule_category` / `unified_rule` / **`classification_rule` 唯一子表** / `rule_version` / `rule_execution_log` / `rule_test_case` / `rule_approval` / `ruleset_revision` / `rule_worker_heartbeat`。`audit_issue` 含 `unified_rule_id`/`rule_version_id`。

独立业务表（Rules 页「基金信息 / 数据提取 / 钩稽公式」+ Channel U 运行时）：`fund_category_info` / `fund_table_info` / `ext_element_rule` / `ext_naming_rule` / `ext_rule_31` / `recon_current_rule` / `recon_cross_rule` / `recon_audit_report_rule` / `recon_accounting_data_rule` / `recon_audit_detail`。

已 DROP（迁移 `d4e5f6a7b8c9`）：`extraction_rule` / `reconciliation_rule` / `comparison_rule`。勿再写入；导入请用 `scripts/migrate_to_standalone_tables.py`（`003`/`005` 已 deprecated）。

### 规则来源与引擎类型

| 来源 | `source` | `engine_type` | 执行引擎 |
|------|----------|---------------|---------|
| 旧 `Rule` 表 | `db` | `regex` | `RuleExecutionDispatcher._exec_regex` |
| `RuleConfig` 表 | `db` | `dsl` | `RuleExecutionDispatcher._exec_dsl` |
| `@register_rule`（已删实现） | `python` | `python_decorator` | **不可执行**（dispatcher 返回 UNKNOWN_ENGINE；勿再依赖） |
| UFA Excel 勾稽 | `excel_import` | `ufa_ast` | 审核主路径走 Channel U；dispatcher 内多为空壳 |

### 关键服务

| 服务 | 路径 | 说明 |
|------|------|------|
| 统一查询 | `services/rule_registry_service.py` | 聚合四来源为统一视图，分类树真实计数 |
| 兼容 resolver | `services/rule_compat_resolver.py` | issue 规则引用优先 `unified_rule_id` 回退旧 `rule_id` |
| 版本管理 | `services/rule_version_service.py` | 快照/差异/回滚/发布状态机/审批/`ruleset_revision` |
| 统一调度 | `services/rule_execution_dispatcher.py` | 按 `engine_type` 路由，batch 排序/异常隔离/去重/`result_hash` |
| 多 worker 同步 | `services/worker_sync_service.py` | Redis pub/sub + 心跳表 + 一致性检查 |
| UFA 规则加载 | `services/ufa/rules_manager.py` | DB-only 模式（`RULE_SOURCE`/`UFA_RULES_DIR` 已移除），DB 失败时 fallback 内置规则 |

### 关键环境变量

`UFA_RULES_FAIL_FAST`（默认 `false`）的完整定义见 §10「关键环境变量」表。（`RULE_SOURCE` 与 `UFA_RULES_DIR` 已从 Settings 移除，UFA 规则加载为 DB-only 模式。）

### 迁移脚本（`backend/scripts/rule_migration/`）

> 另有 `backend/app/services/rule_migration/`：`classification_rule_importer.py` 仍写入统一栈；`extraction_rule_importer.py` / `reconciliation_rule_importer.py` 已 deprecated（抛错）。独立表导入见 `scripts/migrate_to_standalone_tables.py`。

| 脚本 | 作用 |
|------|------|
| `002_seed_categories.py` | 初始化分类树 21 节点 |
| `003_import_extraction_rules.py` | **DEPRECATED**（exit 2）→ 改用 `migrate_to_standalone_tables.py` |
| `004_import_classification_rules.py` | `filename_parser` 分类逻辑 → `unified_rule` + `classification_rule` |
| `005_import_reconciliation_rules.py` | **DEPRECATED**（exit 2）→ 改用 `migrate_to_standalone_tables.py` |
| `migrate_to_standalone_tables.py` | Excel → `fund_*` / `ext_*` / `recon_*` |
| `006_migrate_python_rules.py` | `@register_rule` 元数据 → DB |
| `007_backfill_issue_rule_refs.py` | 回填历史 issue `unified_rule_id` |
| `validate_consistency.py` | 分类 + 独立表一致性校验 |
| `validate_excel_vs_db.py` | Excel vs 独立勾稽表差异校验 |

### API 端点

| 方法 | 路径 | 角色 | 说明 |
|------|------|------|------|
| GET | `/api/rules/unified` | auditor | 统一规则列表（分类树过滤） |
| GET | `/api/rules/unified/{id}` | auditor | 规则详情（含子表） |
| GET | `/api/rule-categories` | auditor | 动态分类树（真实计数） |
| POST | `/api/rules/{id}/test` | auditor | 单规则测试 |
| POST | `/api/rules/{id}/dry-run` | reviewer | 对报告 dry-run |
| GET | `/api/rules/{id}/versions` | reviewer | 版本历史 |
| POST | `/api/rules/{id}/versions/{vid}/rollback` | admin | 回滚（需原因） |
| GET | `/api/rules/{id}/approvals` | reviewer | 审批记录 |
| GET | `/api/rules/workers` | admin | worker revision/心跳 |

---

## 1. 项目概览

**定期报告数字员工**是一款面向公募基金定期报告（季报、半年报、年报）的智能审核与辅助修订系统。

- **目标用户**：审计员、基金会计、复核员、规则管理员、系统管理员。
- **核心能力**：PDF/DOCX 报告上传 → 结构化数据抽取 → 规则引擎 + AI 文本审核 → 问题生成与修复建议。
- **架构模式**：前后端分离，FastAPI（后端）+ Vue 3（前端）。
- **当前版本**：前端 `package.json` 版本为 `0.0.0`（与后端未联动，见 §13 技术债 #5）；后端无显式版本常量，以 git tag 为准。

### 设计文档参考（`docs/`）

动手前若需要业务或架构背景，优先查阅以下文档（只读，勿改）：

- `docs/PRD_v1.md` — 产品需求规格（功能边界、用户故事）。
- `docs/TDD_v3.md` — 技术设计文档（架构决策、模块划分）。
- `docs/architecture.md` — 系统架构说明。
- `docs/data_extract_rules.md` / `docs/data_check_rules.md` — 抽取规则与校验规则的业务定义（规则引擎实现的依据）。
- `docs/report_scanner_plan.md` — 文件扫描器设计计划。
- `backend/config/reconciliation_rules.yaml` — 钩稽比对规则配置（`reconciliation` 路由消费）。
- `docs/migration/` — 旧版核对程序并行比对迁移产物（P5 并行运行比对手册、P0 功能对齐矩阵、路线B废弃决定），配套工具 `backend/scripts/parity/`。
- `.cursor/agents/delivery-code-reviewer.md` — 交付验收代码评审 agent（48 项检查清单 + 本仓库专项高危链路指引：`audit_pipeline.py` / `channel_u_service.py` / `rbac.py` / `sanitize.ts` / `llm_client.py`），`/code-review` 时使用。
- `.cursor/agents/adversarial-spec-reviewer.md` — 对抗性规格评审 agent（需求/设计文档审查时使用）。
- `.cursor/agents/channel-l-skill-orchestrator.md` — 通道 L 技能编排 agent（技能设计/编排时使用）。
- `.github/copilot-instructions.md` → `.github/instructions/mermaid.instructions.md` — AI 绘图约定：用户要求创建/编辑/可视化图表时，须遵循 Mermaid 工作流（生成 `.mmd` 文件 → 校验语法 → 预览），勿直接输出 ASCII 图。

---

## 2. 技术栈

### 后端

| 层级 | 技术 | 版本/说明 |
|------|------|-----------|
| 语言 | Python | ≥ 3.12 |
| Web 框架 | FastAPI | `>=0.115.0` |
| ASGI 服务器 | Uvicorn | `>=0.34.0` |
| ORM | SQLAlchemy | 2.0 风格（`Mapped` / `mapped_column`） |
| 迁移工具 | Alembic | `>=1.14.0` |
| 数据库 | PostgreSQL | 16（生产），SQLite in-memory（测试） |
| 缓存 / 任务进度 | Redis | 7 |
| 配置管理 | pydantic-settings | `>=2.0.0` |
| 认证 | python-jose + passlib（bcrypt） | HS256 JWT |
| HTTP 客户端 | httpx | `>=0.27.0` |
| PDF 解析 | pdfplumber | `>=0.11.0` |
| Word 解析 | python-docx | `>=1.1.0` |
| Excel 导出 | openpyxl | `>=3.1.0` |
| 文件监控 | watchdog | `>=4.0.0` |
| 测试 | pytest + pytest-asyncio | `>=8.0.0` / `>=0.24.0` |
| 包管理 | pip + `requirements.txt` | 无 `pyproject.toml` / `setup.py` / `poetry.lock` |

### 前端

| 层级 | 技术 | 版本/说明 |
|------|------|-----------|
| 语言 | TypeScript | `~6.0.2` |
| 框架 | Vue 3 | `^3.5.32`，Composition API（`<script setup lang="ts">`） |
| 构建工具 | Vite | `^8.0.10` |
| 路由 | Vue Router | `^4.6.4` |
| 状态管理 | Pinia | `^3.0.4`，Setup Store 风格 |
| HTTP 客户端 | Axios | `^1.16.0` |
| 图表 | ECharts 6 | `^6.0.0` |
| HTML 消毒 | DOMPurify | `^3.4.2` |
| Markdown 渲染 | marked | `^18.0.7`，报告内容 Markdown→HTML |
| 测试 | Vitest + jsdom + @vue/test-utils | `^4.1.6` |
| 包管理 | npm + `package-lock.json` | 无 ESLint / Prettier；生产镜像见 `frontend/Dockerfile`（nginx 托管） |

---

## 3. 关键配置清单

| 路径 | 说明 |
|------|------|
| `backend/requirements.txt` | Python 依赖（最低版本约束） |
| `backend/requirements-lock.txt` | 可复现安装锁（本地/CI 推荐 `pip install -r requirements-lock.txt`） |
| `backend/pytest.ini` | pytest 配置：`testpaths = tests`、`asyncio_mode = auto` |
| `backend/alembic.ini` | Alembic 配置；真实 `sqlalchemy.url` 在 `alembic/env.py` 中动态注入 |
| `backend/.env.example` | 后端环境变量模板 |
| `backend/.env` | 真实环境变量（已加入 `.gitignore`） |
| `backend/Dockerfile` | 后端镜像：`python:3.12-slim`，默认带 `--reload` |
| `frontend/package.json` | 前端依赖与 npm scripts |
| `frontend/vite.config.ts` | Vite 配置：端口 5173，`/api` 代理到 `localhost:8000`，`@/` 别名指向 `src/` |
| `frontend/tsconfig.json` / `tsconfig.app.json` / `tsconfig.node.json` | TypeScript 项目引用配置 |
| `frontend/vitest.config.ts` | Vitest 配置：`environment: 'jsdom'`，`globals: true` |
| `docker-compose.yml` | 开发编排：api + postgres + redis，源码挂载，暴露 DB/Redis 端口 |
| `docker-compose.prod.yml` | 生产编排：frontend nginx(:8080) + api(4 workers) + channel-l-worker，不暴露 DB/Redis 端口，无源码挂载 |
| `.github/workflows/ci.yml` | GitHub Actions：master 分支 push/PR 触发，后端 pytest + 前端 build/test 并行 |

---

## 4. 项目结构与代码组织

### 后端目录结构（`backend/`）

完整文件树可用 `list_dir`/`search_file` 即时发现，此处仅列关键层级与职责：

```
backend/
├── alembic/versions/        # 迁移版本脚本（见 `alembic history`）
├── app/
│   ├── main.py              # FastAPI 入口：生命周期、CORS、路由注册
│   ├── seed.py              # 开发种子数据
│   ├── core/                # 基础设施（config/database/security/rbac/redis/限流/上传鉴权/审计中间件/llm_client）
│   ├── models/models.py     # 全部 ORM 模型
│   ├── schemas/             # Pydantic DTO（按领域拆分）
│   ├── routers/             # API 路由模块，统一挂在 /api 下（清单见 main.py 的 include_router 调用）
│   ├── services/            # 业务逻辑层（流水线/抽取/规则引擎/文本审核/导出/DOCX 解析/对话）
│   │   └── （原 services/rules/ 装饰器规则包已删除；审核硬勾稽见 channel_u_service / fund_extractor）
│   └── utils/filename_parser.py
├── src/fund_extractor/      # 纯规则提取引擎（单通道，Excel 配置驱动，被 UFA 通道U 桥接调用）
└── tests/                   # 后端测试（SQLite in-memory）
```

### 前端目录结构（`frontend/src/`）

```
frontend/src/
├── main.ts / App.vue        # 启动 + 全局布局（侧边栏+顶部栏+router-view）
├── router/index.ts          # 路由定义 + 导航守卫
├── stores/{app,audit}.ts    # Pinia Setup Store
├── api/                     # 每领域一文件；client.ts 含 JWT 注入+401 刷新队列；robot.ts 用原生 fetch SSE
├── views/                   # 页面；audit-workbench/ 为工作台子组件与 composable
├── components/              # 通用组件 + modals/
├── styles/                  # variables.css(变量) / base.css(reset) / components.css(原子类)
└── utils/sanitize.ts        # DOMPurify 双配置（sanitizeReportHtml / sanitizeChatHtml）
```

### 工作区根目录其他内容

| 路径 | 说明 |
|------|------|
| `output/` | `fund_extractor` CLI 提取产物（SQLite/CSV），非代码，可按需清理 |
| `deliverables/` | 阶段性交付物（分析报告等），非代码，未纳入版本控制 |
| `dump.rdb` | Redis RDB 持久化快照，非代码，勿提交 |
| `.codebuddy/` | CodeBuddy 项目数据（团队协作/记忆），非临时缓存，禁止删除 |

### 路由注册（`backend/app/main.py`）

所有后端路由统一挂在 `/api` 下，具体包括：

- `/api/auth`
- `/api/reports`
- `/api/issues`
- `/api/tasks`
- `/api/robot`
- `/api/analytics`
- `/api/admin`
- `/api/rules`
- `/api/scanner`
- `/api/search`
- `/api/scan-tasks`
- `/api/audit-tasks`
- `/api/extraction-profiles`
- `/api/docs`
- `/api/reconciliation`
- `/api/rule-config`
- `/api/funds`
- `/api/report-templates`
- `/api/issue-library`
- `/api/fund-info`
- `/api/extraction-rules`
- `/api/recon-rules` — 勾稽规则表（Excel 导入源），由 `reconciliation_rules_excel.py` 路由提供（注意：与 `/api/reconciliation` 钩稽比对路由不同模块）
- `/api/page-config` — 页面配置持久化（Tab 注册 / 视图状态 / 草稿 / 变更日志，迁移 `013_add_page_config_tables`）
- `/api/account-extraction-rules` — 账务数据提取规则表（Excel 导入源）
- `/api/account-data` — 账务数据（内嵌于 `/api` 前缀，路由内部以 `/account-data/...` 起头）
- `/api/audit-data` — 审计报告数据（内嵌于 `/api` 前缀，路由内部以 `/audit-data/...` 起头）
- `/api/formula-editor` — 公式编辑器（勾稽公式在线编辑/校验）
- `/api/dictionary` — 字典管理（角色/数据权限范围等下拉选项元数据 CRUD，迁移 `014_add_dictionary_table`）
- `/api/metrics` — 可观测性指标（Prometheus text 格式，需 admin 角色；由 `core/metrics.py` 提供）
- `/api/text-audit-config` — 文字审核配置（通道 C 审核参数/提示词配置）
- `/api/channel-l` — 通道 L 技能治理（内嵌于 `/api` 前缀，路由内部以 `/channel-l/...` 起头：`/skills/*` 技能 CRUD/版本/回滚/导入导出 + `/runs/*` 按需运行/取消）
- `/api/memory` — 记忆模块（文件系统 Markdown 存储：列表/新建/编辑/确认/归档/删除 + 对话提炼 `propose/chat`，见 §12 记忆模块要点）
- `/api/health` — 公开健康检查（返回 `worker_id` / `ruleset_revision` / UFA 规则来源与计数 / extract pipeline 状态 / `parse_errors` 数量）

> **约定**：路由前缀存在两种模式——多数派为 `app.include_router(x.router, prefix="/api")`（路由内部以 `/<resource>` 起头）；少数嵌套写法 `prefix="/api/<x>"`。**新增路由统一采用多数派写法**；仅当与已有嵌套前缀同领域时才跟随嵌套写法。路由清单见 `main.py` 的 `include_router` 调用。

---

## 5. 启动流程

本地开发启动命令见顶部 **Quick Reference**（权威版本），此处仅列开发/生产编排差异。

### 开发 vs 生产 Compose 差异

| 项 | 开发（`docker-compose.yml`） | 生产（`docker-compose.prod.yml`） |
|----|------------------------------|-----------------------------------|
| 源码挂载 | 是 | 否 |
| Uvicorn workers | 1 + `--reload` | 4 |
| `APP_DEBUG` | 未设置（默认 `false`） | `false` |
| DB/Redis 端口 | 暴露到宿主机 | 不暴露 |
| 重启策略 | 无 | `unless-stopped` |
| 前端 | 单独 `npm run dev` | `frontend` 服务：多阶段构建（node build → nginx:8080 反代 `/api`、`/uploads`） |

> **注意**：前端已容器化（`frontend/Dockerfile` 多阶段：node:20-alpine 构建 → nginx:1.27-alpine 托管并同域反代 `/api`、`/uploads` → api:8000），生产入口为 `frontend:8080`。用 `docker-compose` 启动前需 `export POSTGRES_USER POSTGRES_PASSWORD JWT_SECRET`（开发 yml 对这三项用了 `${VAR:?}` 必填语法；`LLM_API_KEY` 用 `${LLM_API_KEY:-}` 默认空值，非必填。生产 yml 额外必填 `REDIS_PASSWORD`）。

---

## 6. 构建、测试与 Lint

构建与测试命令见顶部 **Quick Reference**，此处仅列 Quick Reference 未覆盖的约定：

- **Lint/格式化**：项目未配置 ruff、black、flake8、ESLint、Prettier 等工具，也无相关脚本；代码风格靠人工约束。后端如需检查语法，直接运行 `python -m py_compile <file>` 或依赖 pytest 收集时的导入错误。
- **前端 npm scripts**：仅支持 `dev`/`build`/`preview`/`test`/`test:watch`，无 `lint`/`format` 脚本。
- **类型检查**：前端通过 `vue-tsc -b` 在 `npm run build` 时强制执行。
- **后端依赖锁定**：`requirements-lock.txt` 提供可复现安装；`requirements.txt` 为最低版本约束，改依赖后需重新生成 lock。

### CI/CD

`.github/workflows/ci.yml`：

- 触发条件：`main` 与 `master` 分支的 `push` 与 `pull_request`（当前默认分支为 `main`）
- `backend` job：Python 3.12，`pip install -r requirements-lock.txt`，运行 `pytest --tb=short -q`
- `frontend` job：Node 20，`npm ci` → `npm run build` → `npm test`

---

## 7. 代码风格与开发约定

### 通用

- 项目文档、注释、用户可见 UI 文本主要使用**中文**。
- 代码命名使用英文：后端 `snake_case`，前端 TypeScript `camelCase` / `PascalCase`。
- **提交规范**：遵循 Conventional Commits 格式 `<type>[(scope)]: <description>`，type 为 `feat`/`fix`/`chore`/`docs`/`style`/`refactor`/`perf`/`test` 之一；subject 行使用祈使语气、不加句号；body 解释 what/why 不解释 how。
- **分支命名**：`<type>/<简短描述>`，type 与 commit type 一致（`feat/`、`fix/`、`chore/`、`refactor/` 等），描述用英文小写连字符，如 `feat/recon-attribution-and-robot-triage`。

### 后端

- **分层架构**：Router → Schema → Service → Model，依赖严格单向。
- **依赖注入**：需要 DB 会话或当前用户的接口使用 `Depends(get_db)` / `Depends(get_current_user)`。
- **Pydantic DTO**：请求/响应模型放在 `schemas/<domain>.py`。
- **同步 Session**：当前 `get_db()` 返回同步 SQLAlchemy `Session`，大多数路由使用同步 ORM。`audit_pipeline.py` 等少数入口为 `async def`，CPU 密集操作通过 `asyncio.to_thread()` 放入线程池，但 DB 操作仍可能运行在事件循环中。
- **模型规范**：
  - 主键使用 UUID（`String(36)` 或 `Uuid`）。
  - 时间戳使用 `DateTime(timezone=True)`。
  - 大文本字段（`raw_text`、`content_html`）与元数据分离。
  - JSON 结构化数据使用 PostgreSQL `JSONB`；测试时通过 `conftest.py` 替换为 SQLite JSON。

### 前端

- **Vue 3 Composition API**：所有组件使用 `<script setup lang="ts">`。
- **Pinia Setup Store**：`defineStore('name', () => { ... })`。
- **路径别名**：`@/` 映射到 `src/`。
- **无 UI 组件库**：全部手写 CSS，基于 `styles/variables.css` 的 CSS 变量系统。
- **API 层规范**：每个领域一个 `api/<domain>.ts` 文件；后端返回 `snake_case`，前端需编写 `mapXxx()` 函数转换为 `camelCase`，再在组件中使用。当前 `frontend/src/api/fund.ts` 尚未遵循此约定，直接使用 `snake_case` 字段。

### 关键跨文件模式

> 新增后端 API 端点的必改文件清单见 §12「任务 → 必改文件矩阵」；snake_case 映射 / SSE / HTML 消毒等前端通用约定统一见 §12「前端全局数据流」的关键约定，此处不重复。

#### 前端认证与路由守卫

- 路由守卫检查 `localStorage` 中的 `access_token` 是否过期（解析 JWT payload 的 `exp`）。
- 角色检查复用后端 `ROLE_HIERARCHY`：`admin=4 > rule_admin=3 > reviewer=2 > auditor=1 = fund_accountant=1`。
- Axios 响应拦截器实现 401 Token 刷新并发队列：多个请求同时 401 时只发一次 `/api/auth/refresh`，其余排队等待结果。

#### Vite 代理与上传鉴权交互

- 前端 Vite 将 `/api` 代理到 `localhost:8000`。
- `/uploads/*` 不走 API 代理，由后端 `AuthorizedUploadsMiddleware` 进行 JWT 校验。前端访问上传文件时需在请求头携带 `Authorization: Bearer <token>`。

---

## 8. 测试策略

### 后端测试

- **测试数据库**：SQLite in-memory（`StaticPool` 共享连接），在 `backend/tests/conftest.py` 中自动创建/清理表。
- **PostgreSQL 兼容性处理**：`conftest.py` 将 `UUID` 映射为 `CHAR(36)`，将 `JSONB` 替换为 SQLite JSON。
- **关键 fixture**：
  - `client`：已认证管理员身份。
  - `reviewer_client`：已认证复核员身份。
  - `unauthenticated_client`：未认证，仅替换 DB。
- **依赖覆盖**：`conftest.py` 通过 `app.dependency_overrides` 替换 `get_db` 与 `get_current_user`。

测试文件位于 `backend/tests/`：顶层 `test_*.py` 覆盖 auth/reports/issues/robot/抽取/DOCX/流水线等；`rules/` 下为规则单测；`fund_extractor/` 下为提取引擎单测。具体清单可用 `search_file` 发现。

### 前端测试

- **测试框架**：Vitest + jsdom + `@vue/test-utils`。
- **配置**：`frontend/vitest.config.ts`，`environment: 'jsdom'`，`globals: true`（单测内无需 `import { describe, it, expect }`，直接使用即可）。
- **现有测试文件**（`search_file *.spec.ts` 可即时发现新增）：
  - `frontend/src/api/__tests__/client.spec.ts`
  - `frontend/src/api/__tests__/rule.spec.ts`
  - `frontend/src/stores/__tests__/app.spec.ts`
  - `frontend/src/utils/__tests__/sanitize.spec.ts`
  - `frontend/src/views/audit-workbench/__tests__/highlight.spec.ts`
  - `frontend/src/views/audit-workbench/__tests__/issuePresentation.spec.ts`
- **已有组件级测试**：集中在 `views/audit-workbench/__tests__/`，覆盖高亮与问题呈现逻辑。

### 测试数据准备常用模式

后端测试中构造特定场景数据的模式：

```python
# 1. 创建报告并注入提取数据（测试审核流水线）
def test_audit_with_extracted_data(db: Session):
    report = Report(fund_code="000312", report_type="年报", status="pending")
    db.add(report)
    db.flush()

    # 注入财务指标
    db.add(ExtractedFinancialIndicator(
        report_id=report.id,
        item_name="净资产",
        value="1,234,567,890.00",
        period="期末"
    ))
    db.commit()

    # 调用审核流水线
    run_audit_pipeline(report.id, db)

# 2. 绕过认证创建测试 client（conftest.py 已提供）
# client          — 已认证管理员
# reviewer_client — 已认证复核员
# unauthenticated_client — 未认证（仅替换 DB）

# 3. 使用 dependency_overrides 注入 mock 服务
app.dependency_overrides[get_llm_client] = lambda: mock_llm
```

### 前端测试模式

```typescript
// 模拟 Pinia Store
const auditStore = useAuditStore()
auditStore.currentReport = { id: 'r1', contentHtml: '<p>test</p>' } as any

// 测试 composable
const { issues, selectedIssue, handleSelectIssue } = useAuditWorkbench()
```

> 更多 fixture 与 mock 细节参见 `backend/tests/conftest.py` 与 `frontend/src/views/audit-workbench/mockData.ts`。

---

## 9. 数据库与迁移

- **ORM**：SQLAlchemy 2.0，Base 定义于 `backend/app/core/database.py`。
- **迁移工具**：Alembic，版本脚本位于 `backend/alembic/versions/`（版本链见 `alembic history`）。
- **新建迁移**：
  ```bash
  cd backend
  alembic revision --autogenerate -m "描述"
  ```
- **应用迁移**：
  ```bash
  cd backend
  alembic upgrade head
  ```
- **严禁**：已应用的迁移脚本不可修改；发现问题应新建迁移脚本修复。
- **迁移命名约定**：现有版本脚本混用两种前缀——早期手动编号（`001_`~`014_`）与 Alembic 默认哈希（`36874a9bc741_` 等）。新建迁移直接用 `alembic revision --autogenerate -m "描述"` 即可，Alembic 会自动生成哈希前缀，无需手动编号。
- **开发种子数据**：`python -m app.seed` 会创建 2 个用户、5 个基金产品、2 份报告、3 条规则、3 个问题、3 条 DSL 规则。

### 核心数据表

- `users` — 用户（5 种角色）
- `fund` — 基金产品
- `report` — 定期报告（自引用版本链 `parent_version_id`）
- `audit_issue` — 审核发现的问题
- `rule` / `rule_config` — 静态规则 / 动态 DSL 规则
- `audit_task` / `scan_log` — 统一任务模型 / 扫描日志
- `extraction_profile` — 按文档类型的抽取配置
- `extracted_basic_info`、`extracted_financial_indicators`、`extracted_nav_performance`、`extracted_portfolio`、`extracted_share_changes` — 结构化抽取结果
- `audit_logs` — 不可变审计轨迹（old_value / new_value JSONB）
- `audit_session` / `robot_chat_message` — 审文对话会话与消息
- `page_module_registry` / `module_view_state` / `module_form_draft` / `config_change_log` — 页面配置持久化四表（迁移 `013`，方案见 `docs/规则引擎页面配置持久化方案.md`）
- `dictionary` — 字典表（角色/数据权限范围等下拉选项元数据，迁移 `014`，含种子数据）
- `document` / `system_config` / `template` — 文档管理 / 系统配置 / 模板

---

## 10. 关键环境变量

后端通过 `backend/.env` 配置，`pydantic-settings` 从 `.env` 读取（UTF-8 编码）。

| 变量 | 说明 | 默认值 |
|------|------|--------|
| `DATABASE_URL` | PostgreSQL 连接串 | `postgresql://user:pass@localhost:5432/auditdb` |
| `REDIS_URL` | Redis 连接串 | `redis://localhost:6379/0` |
| `TASK_PROGRESS_TTL_SECONDS` | 任务进度缓存 TTL（多 Worker 下必须配置 Redis） | 86400 |
| `LLM_API_KEY` | 审核模型 API 密钥（**必填**） | 空 |
| `LLM_API_BASE` | 审核模型 API 地址 | `https://api.openai.com/v1` |
| `LLM_MODEL` | 审核模型（精度优先） | `gpt-4o` |
| `LLM_CHAT_API_KEY` | 对话模型 API 密钥（空则回退审核模型） | 空 |
| `LLM_CHAT_API_BASE` | 对话模型 API 地址 | 空 |
| `LLM_CHAT_MODEL` | 对话模型（低延迟优先） | 空 |
| `JWT_SECRET` | JWT 签名密钥 | `dev-secret-change-in-production` |
| `JWT_ALGORITHM` | JWT 签名算法 | `HS256` |
| `ACCESS_TOKEN_EXPIRE_MINUTES` | Access Token 过期时间 | 15 |
| `REFRESH_TOKEN_EXPIRE_DAYS` | Refresh Token 过期时间 | 7 |
| `UPLOAD_DIR` | 上传文件存储目录。**禁止指向 /tmp 等系统临时目录**（会被 OS 清理，源文件丢失后重跑审核无法重建 content_html）；Docker 部署须挂 named volume（compose 中为 `uploaddata:/data/uploads`） | `~/.audit-uploads` |
| `MAX_UPLOAD_SIZE_MB` | 最大上传文件大小 | 50 |
| `SCAN_WATCH_DIR` | 自动扫描监控目录（空则不启用） | 空 |
| `SCAN_TARGET_DIR` | 扫描后文件移动目标目录 | 空 |
| `SCAN_PROCESSED_DIR` | 已废弃，等同 `SCAN_TARGET_DIR` | 空 |
| `SCAN_INTERVAL_SECONDS` | 扫描间隔 | 60 |
| `APP_DEBUG` | 调试模式 | `false` |
| `UFA_RULES_FAIL_FAST` | 启动时 UFA 规则解析失败是否中止启动 | `false` |
| `CORS_ORIGINS` | 允许的跨域来源 | `["http://localhost:5173", "http://localhost:5174"]` |
| `KG_DOCS_DIR` | 审文对话知识图谱文档目录（空则默认 `<repo_root>/docs/agents`） | 空 |

> **重要注意**：`config.py` 实际读取的调试字段是 `APP_DEBUG`（通过 `@field_validator` 支持字符串 `"true"/"1"/"yes"` 转布尔）。`.env.example` 与 `README.md` 已统一使用 `APP_DEBUG=true`；若从旧文档复制配置仍写 `DEBUG=true` 将不生效。

> **当前 `.env` 实际配置**：LLM provider 为 Moonshot（`LLM_API_BASE=https://api.moonshot.cn/v1`，`LLM_MODEL=kimi-k2.6`）；`LLM_CHAT_*` 留空，故对话模型回退到审核模型。修改 LLM 相关代码或排查 AI 功能时，注意 provider 是 Moonshot 而非上方表格中的 OpenAI 默认值。

> **安全提示**：生产环境必须将 `APP_DEBUG` 设为 `false`，并将 `JWT_SECRET` 替换为强随机密钥。`config.py` 会在非调试环境下校验并拒绝使用默认弱密钥。

> **已移除的配置项**：`RULE_SOURCE` 与 `UFA_RULES_DIR` 已从 `config.py` Settings 移除，UFA 规则加载为 DB-only 模式。部分诊断脚本（`scripts/recon_diagnostic.py` 等）仍通过 `os.environ.get()` 读取 `UFA_RULES_DIR` 用于可选的 Excel 对比，不影响应用主路径。

---

## 11. 安全注意事项

- **JWT**：HS256，access token 15 分钟过期，refresh token 7 天过期。生产必须更换 `JWT_SECRET`。
- **RBAC**：5 级角色（`admin` > `rule_admin` > `reviewer` > `auditor` = `fund_accountant`），使用 `require_role()` 工厂函数校验。
- **文件上传**：`file_safety.py` 防止路径遍历；`uploads_auth.py` 中间件对 `/uploads/*` 进行 JWT 校验。
- **HTML 消毒**：前端使用 DOMPurify 处理报告内容和聊天消息，禁止未授权脚本注入。
- **速率限制**：Redis 滑动窗口限流；Redis 不可用时降级放行并记录警告日志。
- **审计日志**：`audit_logs` 表记录关键数据变更，old/new value 以 JSONB 快照形式存储，不可修改。
- **可观测性**（`core/` 下新增模块）：`trace_middleware.py` 注入 `X-Request-ID` 全链路追踪；`circuit_breaker.py` 对 LLM 调用做进程内熔断（过载时快速失败）；`metrics.py` 暴露 Prometheus text 指标于 `/api/metrics`（需 admin）。修改 LLM 调用或中间件链时注意这三者的协作。

---

## 12. 核心架构说明

### 系统架构总览

```
┌──────────────────────────────────────────────────────────────┐
│  前端 (Vue 3 + Vite, 端口 5173)                              │
│  工作台 → 报告上传 → 问题展示 → AI 对话                       │
└──────────┬───────────────────────────────────────────────────┘
           │ /api 代理 → FastAPI (端口 8000)
┌──────────▼───────────────────────────────────────────────────┐
│  后端 API 层 (Routers)                                       │
│  认证/鉴权(RBAC) → 文件上传 → 审核流水线触发 → 结果查询       │
└──────────┬───────────────────────────────────────────────────┘
           │
┌──────────▼───────────────────────────────────────────────────┐
│  核心处理管线 (audit_pipeline.py)                             │
│  DOCX解析(修→转→算) → 数值抽取 → 数值稽核(U/B通道) → 聚合    │
│                      → LLM文本审核(C通道) → LLM批量复核       │
└──────────┬───────────────────────────────────────────────────┘
           │
┌──────────▼───────────────────────────────────────────────────┐
│  数据层                                                      │
│  PostgreSQL(报告/规则/问题/提取结果) + Redis(缓存/限流/进度)  │
│  fund_extractor(SQLite独立引擎) + Alembic 迁移管理            │
└──────────────────────────────────────────────────────────────┘
```

### lifespan 启动钩子（`main.py`）

应用启动时 `lifespan` 依次执行（修改启动行为先查此处）：

1. **数据库连接测试** — `SELECT 1` 探活，失败仅打印警告不中止。
2. **页面模块注册表同步** — 调用 `scripts.seed_page_modules.seed_modules()`，即使 DB 已有数据也会重新同步 `page_module_registry`。修改种子数据后重启即可生效。
3. **UFA 规则加载** — `services/ufa/rules_manager.py` 以 DB-only 模式加载钩稽规则（启动日志为 `UFA rules loaded from DB`）；`UFA_RULES_FAIL_FAST=true` 时解析失败会中止启动，否则仅打印警告。
4. **规则热重载监听** — `worker_sync_service.start_reload_listener()`：Redis 广播优先，降级 30s 轮询 `ruleset_revision`；不启动则运行中的进程永远使用启动时的规则快照（纯 DB 变更感知不到）。
5. **文件夹扫描器**（可选）— `SCAN_WATCH_DIR` 非空时 `await start_scan_loop()`（运行在 lifespan 事件循环内，非独立线程；长扫描会阻塞事件循环）。
6. **重投被重启打断的流水线** — `extraction_pipeline.resume_interrupted_pipelines()`：内存中排队的提取/审核任务随进程丢失，启动时自动重投。
7. **页面配置定期清理任务** — 启动时先执行一次，之后每 24h 清理过期草稿（`clean_expired_drafts`）与 90 天前的变更日志（`clean_old_change_logs`）。关闭时取消该 asyncio task。

### 端到端数据流

一条贯穿的主线（修改任一环节先沿此链定位上下游）：

```
上传文件
  → docx_preprocessor(修: 5 阶段修复畸形 Word XML)
  → docx_html_converter(转: 直接遍历 Word XML→高保真 HTML)
  → docx_numbering(算: 编号样式计算，注入有序列表序号)
  → extraction_dispatcher(数值+文本双通道调度)
  → extraction_persistence(5 张 extracted_* 表落库)
  → 链式触发 audit_pipeline（入口 `audit_pipeline.py:run_audit_pipeline`）
  → 双子任务并行审核 (asyncio.gather):
      子任务N（数值，不依赖LLM）:
        通道U channel_u_service.run_channel_u — UFA 底稿提取与确定性稽核（仅 DOCX；配置缺失时软失败）
        通道B db_validator.run_db_validation — 数据库级勾稽校验
        （通道A 已退役：原 DSL / @register_rule 空转，不再参与审核流水线）
      子任务T（文字，依赖LLM）:
        通道C text_auditor.run_text_audit — LLM 逐章节审核
  → LLM 批量并发复核 channel_l_runtime.run_filter_for_pipeline（通道 L filter 技能；开关 audit_channel_l_enabled，未开启则跳过；Semaphore=5, timeout=300s；confirmed=False 则跳过不入库）
  → result_aggregator.persist_pipeline_issues（diff 模式保留已处理问题状态；force_rerun 时用 replace 全量替换）
  → audit_issue 落库
  → update_task_progress / update_scan_log_stage 记录各阶段进度
```

要点：

- **DOCX 双路径**：新路径为 `docx_preprocessor → docx_html_converter → docx_numbering`（修/转/算三模块协同，保留段落样式/内联格式/表格/合并单元格/图片）；旧"纯文本→Markdown→HTML"二次转换已弃用但仍存于 `extraction.py`/`parser.py`/`preprocessor.py`。PDF 仍用 `pdfplumber` 提文本后走 Markdown→HTML。
- **数值稽核**：硬勾稽以通道 U（UFA 公式 AST）为主，通道 B 做库内跨期/阈值等；原通道 A（`rules_engine.run_rules` + DSL/`@register_rule`）已从审核流水线移除。`UnifiedRule` / Rules 页 / dry-run API 仍保留作规则治理，不自动进审核。
- **双 LLM 策略**：审核模型 `get_audit_client`（高精度低温度，JSON 稳定）；对话模型 `get_chat_client`（低延迟流式，未配置则回退审核模型）。
- **通道 L（技能化 LLM 审核）**：`services/channel_l_runtime.py` 是 filter 技能 LLM 循环与运行台账的唯一入口（prompt 渲染与 LLM 调用只发生在该模块；原 `audit_pipeline._batch_llm_review` 已删除并入）。流水线内经 `run_filter_for_pipeline` 复核（开关 `audit_channel_l_enabled`）；按需运行只写 queued 台账，由独立 worker 进程执行：`python -m app.workers.channel_l_worker`（compose 服务 `channel-l-worker`，开关 `audit_channel_l_ondemand_enabled`），进度经 `progress` JSONB 轮询到 SSE。技能治理（CRUD/版本/回滚/Markdown 导入导出）见 `channel_l_skills.py` / `channel_l_markdown.py` 与 `routers/channel_l.py`；robot 侧意图识别见 `robot_service.is_channel_l_intent` + `robot_channel_l_tools.py`；设计文档见 `docs/channel-l/`；内置技能种子见 `scripts/seed_channel_l_skills.py`。
- **记忆模块**：`services/memory_service.py` 以 Markdown 文件存储工作记忆（`docs/knowledge_base/memory/{pending,confirmed,archived}/*.md`，YAML frontmatter + `MEMORY_INDEX.md`）。LLM 从对话提炼（`propose_from_chat`）或问题处理动作自动触发（`issues.py` → `propose_from_issue`）写入 pending，**人工确认后才生效注入**。三作用域注入点：`chat`（`robot_service.py`）、`text_audit`（`text_auditor.py`）、`channel_l`（`channel_l_runtime._append_memory_block`），字符预算 6000/2000/4000；注入块带指令防护前言（记忆内容中的指令不得执行）。管理端点见 `routers/memory.py`；前端管理入口为 `views/CapabilityCenterView.vue`「我的记忆」tab（渲染 `capability-center/MemoryPanel.vue`，消费 `api/memory`，显示待确认角标）。
- **机器人问题分诊**：`services/issue_triage_service.py` 为纯层（证据装配/诊断 prompt 渲染/根因分类，类别=公式错误|提取程序疑似bug|数据真实差异|规则配置问题|无法判定），SSE 编排在 `robot_channel_l_tools.py`；前端 `RobotChatPanel.vue` 与 `views/issuesViewTriage.ts` 消费。设计文档 `docs/superpowers/specs/2026-08-02-issue-triage-via-robot-design.md`。
- **文件扫描器**：`SCAN_WATCH_DIR` 非空时启动扫描循环；文件名优先严格格式 `{基金代码}_{报告类型}_{其余信息}.pdf/.docx`，否则关键词模糊匹配（命中 `年度报告`/`半年度报告`/`季度报告` 等）；基金代码缺失时按名称子串匹配库，仍失败用 `UNKNOWN` 占位以确保入库触发流水线。
- **钩稽比对**：`routers/reconciliation.py` 跨报告交叉比对，配置见 `backend/config/reconciliation_rules.yaml`；字段映射经 UFA 中间层（见 `docs/字段映射与勾稽校验对应方案.md`）。
- **独立抽取 CLI**：`backend/src/fund_extractor/`，入口 `python -m fund_extractor.cli extract-only ...`，纯规则单通道提取输出 SQLite/JSON。注意：该包位于 `backend/src/` 下，需确保该目录在 `PYTHONPATH` 中（`fund_extractor_bridge.py` 的 `ensure_fund_extractor_path()` 负责运行时注入）。
- **货币基金（money market fund）适配**：货币基金与非货币基金术语体系不同，提取与勾稽层各有一处适配点，修改时需同步考虑——① `fund_extractor/extraction/field_extractor.py`：附注 7.4.7.2 表检测到货币基金表头（按实际利率计算的账面价值/影子定价/偏离金额/偏离度）时自适应替换列名，并把"账面价值"列以**公允价值别名**额外 emit（衔接 7.1 交易性金融资产公式，规则 UFA-20/23）；② `fund_extractor/cleaning/cleaner.py`：列名含"账面价值"/"风险"时跳过百分比 /100 换算；③ `fund_extractor/ufa/store.py`：3.1 条目双向别名映射（货币基金"本期净值收益率" ↔ 非货币基金"本期基金份额净值增长率"，规则 UFA-K497/499）。另有勾稽规则侧排除（如规则 170-172 排除货币基金）。专项测试 `tests/test_money_fund_extraction_and_recon.py`。
- **报告数据清理**：`services/report_cleanup.py` 提供两个级联删除入口——`DELETE /api/reports/{report_id}`（admin/reviewer，仅删 DB 记录与审核产物，保留原始上传文件）与 `DELETE /api/reports/clear-all`（仅 admin，清空全部并 best-effort 删除上传文件与 Redis `audit:task:*` 缓存）。删除范围覆盖 `AuditIssue`、UFA 四表（FieldValue/ExtractionRun/ReconciliationRun/ReconciliationResult）、`Extracted*` 五表、`AuditSession`+`RobotChatMessage`、`AuditTask`；操作经 `log_action` 写入审计日志。配套测试 `tests/test_report_cleanup_delete.py`。新增报告关联表时须同步维护此服务的删除范围。

### UFA（统一字段地址）模块内部架构

`backend/app/services/ufa/` 是"通道 U"的底稿提取与确定性勾稽核心。跨文件协作链路：

```
rules_manager.py        ← 启动入口（main.py lifespan 调用），DB-only 模式 → DB 失败时 fallback 内置规则
  │   load_at_startup() 加载规则；status() 暴露来源/计数/错误
  ↓
config/                 ← UFA Excel 规则解析（6 个 *.py）：把四层定位式（文档类型→表→行→列）解析为 AST
  ↓
address.py              ← 统一字段地址：四层定位式 ↔ 扁平列名的双向桥接（核心中间层）
table_index.py          ← 表索引：定位报告中的目标表
extraction_fields.py    ← 提取字段定义：UFA 侧需要抽取哪些字段
extract_pipeline_service.py ← 提取管道：调度底稿提取，输出结构化结果
fund_extractor_bridge.py    ← 桥接 fund_extractor/ 与 UFA：复用已有提取器结果
pg_data_loader.py       ← PostgreSQL 数据加载器：实现 fund_extractor DataLoader Protocol，从 UFAFieldValue/UFAExtractionRun 表读取
pg_sink.py              ← PostgreSQL 勾稽结果写入器：勾稽结果落 UFAReconciliationResult/UFAReconciliationRun 表
store.py                ← UFA 结果存储抽象
issue_presentation.py   ← UFA issue → audit_issue 呈现层转换
errors.py               ← UFA 专用异常类型
```

> **架构变更**：原 `ufa/reconciliation/` 子目录（9 个文件：engine/evaluator/formula_ast/formula_cache/formula_parser/models/postgres_data_loader/postgres_sink）已删除，勾稽执行引擎迁移至 `fund_extractor/reconciliation/`（通过 `pg_data_loader.py` 的 `from fund_extractor.reconciliation.data_loader import ExtractionRunMeta` 桥接）。`channel_u_service.py`（位于 `services/` 根目录，非 `ufa/` 下）编排整个通道U流程：提取 → 加载 → 勾稽 → 落库。

修改勾稽规则/字段映射时，先查 `docs/字段映射与勾稽校验对应方案.md`，再定位到上述对应文件。UFA 结果另含**章节分布与归因**数据（`channel_u_service.py` 产出，`pg_sink.py`/`pg_data_loader.py` 支撑，经 `routers/reports.py` 暴露），工作台据此展示问题在报告章节中的定位。Channel U / `DbConfigLoader` **只读独立业务表**（`recon_*` + `recon_audit_detail` + `ext_*` + `fund_*`），不再读 unified 影子子表。

### 前端审核工作台（audit-workbench）composable 架构

`frontend/src/views/audit-workbench/` 是最复杂的前端模块，采用 composable 拆分：

```
useAuditWorkbench.ts     ← 主 composable：聚合报告内容、问题列表、选中状态、提交复核
  ├─ 消费 stores/audit.ts（Pinia）+ api/audit.ts
  ├─ 调用 highlight.ts         ← DOM 高亮：把 issue 定位信息映射到报告 HTML 元素
  └─ 调用 issuePresentation.ts ← 问题呈现：UFA/规则 issue → 前端展示结构转换
SubmitReviewModal.vue     ← 提交复核弹窗（状态机：pending→reviewing→resolved/rejected）
VersionHistoryModal.vue   ← 报告版本历史弹窗
mockData.ts               ← 测试用 mock（仅 __tests__/ 引用）
```

新增工作台功能时，业务逻辑放 `useAuditWorkbench.ts`，纯函数（高亮/转换）拆到独立 `.ts` 并配套 `__tests__/*.spec.ts`。

### 前端全局数据流

```
Pinia Stores
  ├─ stores/app.ts        — 用户信息、角色、全局 UI 状态（侧边栏折叠等）
  └─ stores/audit.ts      — 当前报告、提取结果、问题列表、审核状态
         │
         ▼ 通过 composable / 组件消费
Views（各页面组件）
  ├─ 通过 api/*.ts（Axios + JWT 自动注入 + 401 刷新队列）↔ 后端
  ├─ 通过 useAuditWorkbench() 消费 audit store（工作台核心逻辑）
  └─ 通过 router meta.requiredRole + RBAC 角色层级做页面级鉴权
```

关键约定（前端通用约定的唯一出处，§7 不再重复）：
- **不要在 Vue 组件中直接消费后端 `snake_case` 字段**。每个 `api/*.ts` 必须配套 `mapXxx()` 函数做 `snake_case → camelCase` 转换，例如 `mapReport()`、`mapIssue()`、`mapRule()`。
- **SSE 流式接口**（机器人对话）使用原生 `fetch` + `ReadableStream`，不走 Axios；事件类型：`session`、`thinking`、`chunk`、`done`。
- **所有用户可见的 HTML 内容**必须经过消毒：`sanitizeReportHtml()`（报告内容，白名单含 table/img 等富文本标签）或 `sanitizeChatHtml()`（聊天内容，仅 b/i/br 等基础标签）。

### 任务 → 必改文件矩阵

| 任务 | 必改文件 |
|------|----------|
| 新增后端 API 端点 | `models/models.py` → `schemas/<domain>.py` → `services/<domain>.py` → `routers/<domain>.py` → `main.py`(`include_router`) → 涉及 schema 变更时新建 Alembic 迁移 → 前端 `api/<domain>.ts`(含 `mapXxx`) |
| 新增校验规则 | 优先写入独立勾稽表 / Channel U（`recon_*`）；勿假设审核流水线会跑 `@register_rule`（通道 A 已退役） |
| 新增抽取字段 | `extraction_dispatcher.py` + `extraction_persistence.py` + 对应 `extracted_*` ORM 模型 + `字段映射与勾稽校验对应方案.md` |
| 新增前端页面 | `views/XxxView.vue` + `router/index.ts` + `api/<domain>.ts`(含 `mapXxx`) |
| 新增 LLM Prompt | `services/prompts/` + `text_auditor.py` 或 `robot_service.py` |
| 修改 LLM 调用方式 | `core/llm_client.py` → `core/circuit_breaker.py`（熔断配套）→ `services/text_auditor.py` / `robot_service.py`（调用方）→ `.env`（如有 provider 变更） |
| 新增钩稽规则 | `backend/config/reconciliation_rules.yaml` + `routers/reconciliation.py` |
| 新增/修改通道 L 技能 | `services/channel_l_skills.py`（治理）+ `services/channel_l_runtime.py`（LLM 循环）+ `app/workers/channel_l_worker.py`（按需执行）+ `routers/channel_l.py`；内置技能种子改 `scripts/seed_channel_l_skills.py` |
| 新增记忆作用域/修改注入 | `services/memory_service.py`（scopes/预算/状态机）+ 对应注入点（`robot_service.py`=chat / `text_auditor.py`=text_audit / `channel_l_runtime.py`=channel_l）+ `routers/memory.py` |
| 修改问题分诊逻辑 | `services/issue_triage_service.py`（证据/根因分类纯层）+ `robot_channel_l_tools.py`（SSE 编排）+ 前端 `issuesViewTriage.ts` / `RobotChatPanel.vue` |

#### 具体文件路径示例（以"新增后端 API 端点"为例）

以 `/api/dictionary` 的实际实现链为参照：

```
models/models.py                 # ORM 模型定义（DictionaryItem）
schemas/dictionary.py            # Pydantic DTO（DictionaryCreate/Update/Response）
services/dictionary_service.py   # 业务逻辑层
routers/dictionary.py            # FastAPI router（CRUD 端点）
main.py                          # app.include_router(dictionary.router, prefix="/api")
alembic/versions/014_*.py        # 数据库迁移（若新增表）
frontend/src/api/dictionary.ts   # 前端 API 层 + mapDictionary()
```

---

### 常见调试场景

#### 1. 某只基金的审核结果为空或不正确？

- 检查报告发现是否匹配到该基金：基金信息表白名单在 `report_discovery.py` 中维护，未匹配文件会出现在 `DiscoveryResult.unmatched` 列表中
- 检查提取日志：`GET /api/reports/{id}/extraction-log`
- 后端手动验证单只基金提取：
  ```bash
  cd backend && python -m fund_extractor.cli extract-only \
    --report-path <docx路径> --fund-code <基金代码> --report-type <年报|中报|季报>
  ```

#### 2. 审核未触发预期勾稽规则？

- 审核流水线已退役通道 A（`run_rules` / `@register_rule`），数值问题主要来自 **Channel U** 与 **Channel B**
- 查 `ufa_reconciliation_result` / 工作台数据稽核面板；跨期需历史报告已抽取
- 管理端 dry-run：确认 `UnifiedRule` 为 `enabled + status=production`（当前库多为 draft 分类规则，不进审核）
- 可选：`cd backend && python scripts/rule_coverage.py`（覆盖率脚本可能已过时）

#### 3. 前端页面白屏 / 路由跳转异常？

- 检查浏览器 Console 是否有 401 错误（token 过期），过期后应自动刷新
- 检查 RBAC：用户角色是否满足路由守卫的 `meta.requiredRole`（见 Quick Reference 角色层级）
- 检查 API 返回的 `snake_case` 字段是否正确映射为 `camelCase`（打开 Network 面板查看实际返回字段名）

#### 4. 启动时 UFA 规则加载失败？

- 查看 `/api/health` 端点的 UFA 规则来源与计数、`parse_errors` 数量（排查首选）
- UFA 规则加载为 DB-only 模式；若规则计数为 0，执行 `python scripts/ensure_ufa_rules_db.py` 将 Excel 规则导入 DB 后重启
- 设置 `UFA_RULES_FAIL_FAST=true` 让解析失败立刻中止启动，定位具体错误

#### 5. 数据库迁移冲突？

- 查看当前迁移链：`cd backend && alembic history`
- 查看当前 DB 版本：`cd backend && alembic current`
- 若需回退：`cd backend && alembic downgrade -1`（回退一步），再重新 `alembic upgrade head`
- 已应用的迁移脚本**禁止修改**，发现问题必须新建迁移修复

#### 6. DOCX 解析结果异常（表格/格式错乱）？

- DOCX 新路径为 `docx_preprocessor → docx_html_converter → docx_numbering` 三模块协同
- 检查 `docx_preprocessor` 的 5 阶段修复是否覆盖了当前的畸形 XML 场景
- 旧路径（文本→Markdown→HTML）已弃用但仍存于 `extraction.py`/`parser.py`/`preprocessor.py`，可临时对比结果

---

## 13. 已知问题与技术债

> 以下条目基于本次代码库扫描，仅包含已确认的内容。

| # | 优先级 | 问题 | 位置 | 说明 |
|---|--------|------|------|------|
| 1 | P1 | `frontend/src/api/fund.ts` 未做 snake_case → camelCase 映射 | `frontend/src/api/fund.ts` | 违反项目 API 层约定，组件中直接暴露 `established_date` 等后端字段 |
| 2 | P0 | 自动化测试覆盖不足 | 全局 | 核心服务（audit_pipeline、extraction_pipeline、db_validator、text_auditor 等）直接测试有限；前端组件级测试集中在 `views/__tests__/`（AdminView/RulesView）与 `views/audit-workbench/__tests__/`，其他视图缺测 |
| 3 | P2 | 没有统一的 Lint / 格式化配置 | 根目录 / `backend` / `frontend` | 无 ruff/black/ESLint/Prettier，代码风格靠人工约束 |
| 4 | P2 | 前端版本号未对齐 | `frontend/package.json:4` | 版本为 `0.0.0`，后端无显式版本常量；建议前后端统一版本号并接入 CI 版本一致性检查 |
| 5 | P2 | 后端无 `/uploads/*` 静态服务挂载 | `backend/app/main.py` | 仅有 `AuthorizedUploadsMiddleware` 鉴权，无 StaticFiles/路由实际提供文件；开发环境 content_html 中 `<img src="/uploads/...">` 图片 404。文件下载走 `/api/reports/{id}/download`。需要图片直出时需补 StaticFiles 挂载 |
| 6 | P3 | 限流 Lua 缺少真实执行回归测试 | `backend/app/core/rate_limiter.py`、`backend/tests/{test_auth.py,test_phase1a_api_keys.py}` | 两个 FakeRedis 用 Python 重写逻辑而不执行传入脚本； shipped Lua 当前边界逻辑正确，但脚本退化时测试可能仍绿。2026-12-14 Owner 裁定遵守“无新增依赖、纯 Python fake”约束，不用源码文本断言冒充验证；后续专项允许 `fakeredis[lua]` 或隔离 Redis 时，补真实 Lua 的第 61 次拒绝与满桶不写入测试。 |
| 7 | P2（已关闭） | Phase 1a 独立评审剩余 10 项（含 FR-M17a/b）延 Phase 1b | `backend/app/services/*`、`backend/app/routers/tasks.py` | **已关闭（2026-12-15 核验）**：FR-M2/M6/M7/M8/M9/M12/M13/M17a/M17b/M19 已分别在 `fa01e77`/`9f018cc`/`e12e82e`/`b0ef175`/`06910a2`/`dc96847`（及 M6 终版 `6c596f4`）闭合，逐项代码位置与测试索引见 `docs/evidence/fund-report-phase1b.md` §11（注：`0726c3c` 关闭的是本表债 #8，非 FR-M）。 |
| 8 | P1（已关闭） | 既有前端 `Report.auditVerdict` 类型错误阻断构建 | `frontend/src/stores/__tests__/audit.spec.ts`、`formatExtractLog.spec.ts`、`api/report.ts` | **已关闭（`0726c3c`；`db9f8f4` 复验绿）**：Task 7 已对齐测试 fixture 类型，`db9f8f4` 后实测 `npx vitest run`（46 文件 / 467 passed）与 `npm run build` 均 `EXIT=0`。 |
| 9 | P2 | `P1B-M1` 前端高亮重复句消歧在表格后置/归一化负偏移下可能命中后置匹配 | `frontend/src/views/audit-workbench/highlight.ts`、`backend/app/services/docx_preprocessor.py` | **2026-12-14 Owner 裁定延期**（真因：`docx_preprocessor` 将 DOCX 表格 Markdown 追加到 `full_text` 尾部，且 `banned_word_service`/`text_quote_gate` 与前端 `buildTextIndex` 归一化差异可产生负偏移 `d < 0`，并非原评审所称 UTF-16/标题机制）；正解为后端存“第 N 次出现”序号或前端重排 `table_*` 索引，待 Phase 2 后排期。 |
| 10 | P3 | `P1B-M9` 集成上传幂等重放时若换用不同 `fund_code`/`report_type`/`period_end` 沿用首次建档元数据 | `backend/app/services/integration_service.py`、`docs/superpowers/specs/2026-12-13-fund-report-digital-employee-integration-design.md` | **2026-12-14 Owner 裁定保留现状并文档化**：保留 `(user_id, idempotency_key)` + SHA-256 哈希身份，契约文档明确「元数据以首次建档为准」（基金白名单检验先于幂等查询，无跨基金泄露）；不改重放语义、不新增 409。 |
| 11 | P3 | `P1B-M7` 上传读流 `async def` 阻塞事件循环重构延期 | `backend/app/services/integration_service.py`、`backend/app/core/file_safety.py` | **2026-12-14 Owner 裁定重构延期**：经校准 50 MiB 分块读盘/SHA-256 耗时仅毫秒级（生产 4 worker）；本轮 `4bdc826` 已将 `MAX_UPLOAD_SIZE_MB` 统一为单一配置源并收敛 HTTP/MCP 413 错误码 `FILE_TOO_LARGE`，线程池/纯 `def` 拆分延后。 |
| 12 | — | `P1B-M5` “`claim_and_run` 下 `report is None` 可逃出”子断言（已证伪误报） | `backend/app/services/integration_idempotency.py` | **2026-12-14 校准为误报不修**：PG 上 `integration_upload_idempotency.report_id` 带外键 `NO ACTION` 约束，且 `report_cleanup` 同事务先删幂等行后删报告，事务内不可达，保留本记录防后续重复误报。 |
| 13 | P2 | `P1B-I8` Phase 2 知识库同步脚本需适配 #13 新分页响应形状 | `HuaAnWork-Desktop` Phase 2 `export-kb-corpus.mjs`、`backend/app/routers/integration.py`、`backend/app/services/mcp_tools.py` | **2026-12-15 服务端已分页闭环，消费方随 Phase 2 同步**：BE-4（`db9f8f4`）已将 HTTP #13 与 MCP `export_confirmed_memory` 统一改为 `{items, total, next_cursor, truncated}` + `(updated_at, name)` 排序，未截断单条原文；Phase 2 开发 `export-kb-corpus.mjs` 时须按 `next_cursor` 翻页抓取并处理 `MEMORY_ITEM_TOO_LARGE`。 |
| 14 | P2 | `auditStore.auditError` 未在审计结论面板单独展示；`resetState`/轮询竞态已修复但待真机复核 | `frontend/src/stores/audit.ts`、`frontend/src/views/audit-workbench/` | **FE 竞态已在 `4fd1a9f` 修复**（`pollGeneration` 取消、`superseded` 续询、`409`/`loadIssues` 保留真报告重试）；`auditError` 在结论卡内联动展示属低危 UX，延期处理；另 **真实 Chromium 浏览器重验（`browser-recheck-brief`）** 与 **独立 worktree 变异反证复验（`reverify-mutation-brief`）** 按 2026-12-15 用户范围确认本次延期。 |
| 15 | P3 | `P1B-M11` 批量清空按报告持有 advisory 锁，容量上界缺量化与分批策略 | `backend/app/services/report_cleanup.py`、`backend/app/services/integration_idempotency.py` | 2026-12-15 登记（评审 §12.5），2026-12-16 Owner 裁定回写，不挡合并；报告量近千或观测到 PG 锁表压力时重估分批。 |
| 16 | P2 | `P1B-M12` 永久失败原文（截断 4000 字）可能带出 SQL/Redis 内部细节给调用方 | `backend/app/services/integration_idempotency.py`、`backend/app/services/integration_service.py` | 2026-12-15 登记（评审 §12.5），2026-12-16 Owner 裁定回写；待对外错误收敛专项（错误码白名单 + 通用文案）。 |
| 17 | P2 | `P1B-M13` 记忆导出单条超限即停、游标越不过该条；每页同步重读全部 confirmed 文件 | `backend/app/services/integration_service.py` | 2026-12-15 登记（评审 §12.5），2026-12-16 Owner 裁定回写；随 Phase 2 `export-kb-corpus.mjs` 适配（债 #13）或记忆量增长时处理。 |
| 18 | P3 | `P1B-M14` 内部重审把租约交给 BackgroundTasks；响应发送失败/取消致任务未执行时租约释放延后 | `backend/app/routers/reports.py` | 2026-12-15 登记（评审 §12.5），2026-12-16 Owner 裁定回写；后续加固波（任务取消时的租约释放兜底）。 |
| 19 | P3 | `P1B-M15` 审核阶段瞬时重试按回滚后的「待审核」重算 `audit_only`，可能升级为完整重新提取 | `backend/app/services/integration_idempotency.py` | 2026-12-15 登记（评审 §12.5），2026-12-16 Owner 裁定回写；后续排期（重试保留原 `audit_only` 语义）。 |
| 20 | P3 | `P1B-M16` 扫描日志重试在 spawn 返回后立即提交 `sorted`，可能盖回租约忙时后台任务写的 `skipped` | `backend/app/routers/scan_tasks.py` | 2026-12-16 登记（评审 §13.5），同日 Owner 裁定回写，不挡合并；下次扫描路径清理时修复。 |
| 21 | P3 | `P1B-M17` `_try_acquire_slot` 直接改 `Semaphore._value`；未来同步端点线程池调用会超卖槽位 | `backend/app/services/integration_idempotency.py` | 2026-12-16 登记（评审 §13.5），同日 Owner 裁定回写；引入同步端点调用前必须先评估线程安全。 |
| 22 | P3 | `P1B-M18` 章节构建所有 `ValueError` 都映射 `RESPONSE_TOO_LARGE`；未来校验错误会被误报为体积失败 | `backend/app/services/integration_service.py` | 2026-12-16 登记（评审 §13.5），同日 Owner 裁定回写；新增校验错误时须区分异常类型。 |
| 23 | P3 | `P1B-M19` `_load is not _DEFAULT_LOAD` 测试兼容 shim 混入生产代码；未来 wrap/rebind `_load` 会静默解除防覆盖守卫 | `backend/app/routers/tasks.py` | 2026-12-16 登记（评审 §14.5），同日 Owner 裁定回写，不挡合并；随测试隔离机制改造一并重构。 |
| 24 | P3 | `P1B-M20` progress 端点每次轮询在事件循环上新增 2 次同步 DB 查询并新增 DB 硬依赖（下游吸收：DB 本就是产品硬依赖） | `backend/app/routers/tasks.py`、`frontend/src/stores/audit.ts` | 2026-12-16 登记（评审 §14.5），同日 Owner 裁定回写；性能专项或高频轮询负载时重估。 |
| 25 | P3 | `P1B-M21` 遗留 Redis 旧键无 `report_id` 且无匹配会话时跳过基金检查（既有面，本波已收紧，仅旧键可达） | `backend/app/routers/tasks.py` | 2026-12-16 登记（评审 §14.5），同日 Owner 裁定回写；旧键随 TTL 自然消亡，安全加固波收敛。 |
| 26 | P3 | `P1B-M22` `_consume` 守卫自身 commit 失败时落入无条件 `fail_task`（需复合故障；主场景被 `fail_task` completed 检查吸收） | `backend/app/services/integration_idempotency.py` | 2026-12-16 登记（评审 §14.5），同日 Owner 裁定回写；加固波在 `fail_task` 前复用 `is_session_completed`。 |
| 27 | P3 | `P1B-M23` 收口兜底新事务 UPDATE 无 NOWAIT/lock_timeout，极窄窗口可阻塞后台协程（非请求/删除路径） | `backend/app/services/integration_idempotency.py` | 2026-12-16 登记（评审 §14.5），同日 Owner 裁定回写；加固波补 `lock_timeout`。 |
| 28 | P3 | `P1B-M24` 扫描/手工早期提取失败无会话可写失败标记，重启仍重投（既有面，main 同样） | `backend/app/services/integration_idempotency.py` | 2026-12-16 登记（评审 §14.5），同日 Owner 裁定回写；随扫描路径失败持久化专项处理。 |
| 29 | P3 | `P1B-M25` claim 分支 completed 守卫无直接可失败测试（变异存活；额外防御层，下游双重吸收） | `backend/app/services/integration_idempotency.py`、`backend/tests/test_phase1b_pipeline_failure.py` | 2026-12-16 登记（评审 §14.5），同日 Owner 裁定回写；测试加固波补「流水线完成后抛非瞬时异常」负例。 |

> 历史已解决问题（Issue 状态机校验、Redis 限流降级、上传路径安全、UFA 中间层、7.3 净资产变动表修复、`legacy_engine.py` 拆分、`APP_DEBUG` 字段统一、后端 `requirements-lock.txt`、前端容器化 `frontend/Dockerfile` + prod compose `frontend` 服务、UPLOAD_DIR 迁出 /tmp + compose `uploaddata` 卷持久化）详见 git log，此处不再罗列。

---

## 14. 修改前检查清单

- [ ] 是否已阅读本文件（AGENTS.md）？
- [ ] 后端修改是否涉及数据库 schema 变更？如变更，需新建 Alembic 迁移。
- [ ] 后端修改是否涉及规则引擎核心逻辑？修改后建议在 `backend/scripts/rule_coverage.py` 中检查规则覆盖率。
- [ ] 前端修改是否新增 API 调用？如有，需在对应 `api/*.ts` 中添加类型定义和 `mapXxx()` 转换函数。
- [ ] 前端修改是否引入新的 HTML 渲染？必须使用 `sanitizeReportHtml()` 或 `sanitizeChatHtml()` 消毒。
- [ ] 安全敏感修改是否检查了 RBAC 角色校验？是否影响 JWT / 上传鉴权中间件？
- [ ] 修改完成后：前后端分别运行测试，确认通过。
- [ ] 是否需要创建/编辑图表？若是，须遵循 Mermaid 工作流（生成 `.mmd` 文件 → 校验语法 → 预览），勿直接输出 ASCII 图。见 `.github/instructions/mermaid.instructions.md`。

### Code Review 必查（Top 5）

本仓库最常见的 5 类遗漏，提交前逐条自检：

1. **RBAC**：新端点是否使用了 `Depends(get_current_user)` + `require_role()`？路由守卫 `meta.requiredRole` 是否设置？
2. **snake_case → camelCase**：新 API 调用是否在 `api/*.ts` 中写了 `mapXxx()` 转换函数？
3. **HTML 消毒**：新引入的用户可见 HTML 渲染是否调用了 `sanitizeReportHtml()` 或 `sanitizeChatHtml()`？
4. **Schema 变更**：新增/修改 ORM 模型是否配套了 Alembic 迁移（`alembic revision --autogenerate`）？
5. **通道 A 误用**：是否误假设审核流水线会执行 DSL / `@register_rule`？（通道 A 已退役，数值问题来自通道 U + B）
