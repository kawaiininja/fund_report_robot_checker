<!-- AGENTS.md — 定期报告数字员工 -->

> 本文档面向 AI 编程助手。如果你刚接触本项目，请通读全文后再动手改代码。

---

## Quick Reference

### 启动服务（本地开发）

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
pip install -r requirements.txt              # 首次运行
alembic upgrade head                          # 首次运行
python -m app.seed                            # 首次运行
uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload

# 3. 启动前端
cd frontend
npm install                                   # 首次运行
npm run dev                                   # 端口 5173，自动代理 /api 到 localhost:8000
```

访问 http://localhost:5173 即可使用。

**关闭**：后端/前端各自 `Ctrl+C`；容器侧 `docker stop audit-postgres audit-redis`（独立容器）或 `docker-compose stop`（compose 容器，保留数据卷），`docker-compose down -v` 清空数据库。

### 构建与测试

```bash
# 后端
cd backend
pytest                                       # 全部测试
cd backend && pytest tests/test_auth.py     # 单文件
cd backend && pytest tests/test_auth.py::test_func   # 单用例
cd backend && pytest -x --tb=short          # 首败即停

# 前端
cd frontend
npm run test                                # Vitest 一次性
cd frontend && npm run test:watch           # 监听模式
cd frontend && npm run build                # vue-tsc 类型检查 + Vite 构建
cd frontend && npm run preview              # 预览生产构建
```

### 数据库

```bash
cd backend
alembic upgrade head                        # 应用迁移
cd backend && alembic revision --autogenerate -m "描述"   # 新建迁移
cd backend && python -m app.seed            # 导入开发种子数据
```

### 常用地址

| 服务 | 地址 |
|------|------|
| 后端 API | http://localhost:8000 |
| API 文档（Swagger） | http://localhost:8000/docs |
| API 文档（ReDoc） | http://localhost:8000/redoc |
| 前端开发服务器 | http://localhost:5173 |
| 开发数据库 | postgresql://audit:auditpwd123@localhost:5432/auditdb |

---

## 1. 项目概览

**定期报告数字员工**是一款面向公募基金定期报告（季报、半年报、年报）的智能审核与辅助修订系统。

- **目标用户**：审计员、基金会计、复核员、规则管理员、系统管理员。
- **核心能力**：PDF/DOCX 报告上传 → 结构化数据抽取 → 规则引擎 + AI 文本审核 → 问题生成与修复建议。
- **架构模式**：前后端分离，FastAPI（后端）+ Vue 3（前端）。
- **当前版本**：后端 API `v1.1.0`（`backend/app/main.py`），前端 `package.json` 版本为 `0.0.0`。

### 设计文档参考（`docs/`）

动手前若需要业务或架构背景，优先查阅以下文档（只读，勿改）：

- `docs/PRD_v1.md` — 产品需求规格（功能边界、用户故事）。
- `docs/TDD_v3.md` — 技术设计文档（架构决策、模块划分）。
- `docs/architecture.md` — 系统架构说明。
- `docs/data_extract_rules.md` / `docs/data_check_rules.md` — 抽取规则与校验规则的业务定义（规则引擎实现的依据）。
- `docs/report_scanner_plan.md` — 文件扫描器设计计划。
- `backend/config/reconciliation_rules.yaml` — 钩稽比对规则配置（`reconciliation` 路由消费）。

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
| 测试 | Vitest + jsdom + @vue/test-utils | `^4.1.6` |
| 包管理 | npm + `package-lock.json` | 无 ESLint / Prettier / Dockerfile |

---

## 3. 关键配置清单

| 路径 | 说明 |
|------|------|
| `backend/requirements.txt` | Python 依赖（最低版本约束） |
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
| `docker-compose.prod.yml` | 生产编排：4 workers，不暴露 DB/Redis 端口，无源码挂载 |
| `.github/workflows/ci.yml` | GitHub Actions：master 分支 push/PR 触发，后端 pytest + 前端 build/test 并行 |

---

## 4. 项目结构与代码组织

### 后端目录结构（`backend/`）

```
backend/
├── requirements.txt
├── pytest.ini
├── alembic.ini
├── .env.example
├── Dockerfile
├── alembic/                # 数据库迁移脚本（目前 10 个版本）
├── app/
│   ├── main.py             # FastAPI 入口：生命周期、CORS、路由注册
│   ├── seed.py             # 开发种子数据
│   ├── core/               # 基础设施
│   │   ├── config.py       # pydantic-settings 配置
│   │   ├── database.py     # SQLAlchemy engine / Base / get_db
│   │   ├── security.py     # JWT / 密码哈希 / get_current_user
│   │   ├── rbac.py         # 角色层级与 require_role
│   │   ├── rate_limiter.py # Redis 滑动窗口限流
│   │   ├── redis_client.py # Redis 连接
│   │   ├── file_safety.py  # 上传路径安全校验
│   │   ├── uploads_auth.py # /uploads/* JWT 鉴权中间件
│   │   ├── audit_middleware.py # 审计日志写入
│   │   └── llm_client.py   # OpenAI 兼容 LLM 客户端
│   ├── models/
│   │   └── models.py       # 全部 ORM 模型（约 18 张表）
│   ├── schemas/            # Pydantic DTO（按领域拆分）
│   ├── routers/            # 17 个 API 路由模块，统一挂在 /api 下
│   ├── services/           # 业务逻辑层
│   │   ├── audit_pipeline.py     # 审核流水线主入口
│   │   ├── extraction_pipeline.py # 抽取流水线主入口
│   │   ├── extraction_dispatcher.py # 数值+文本双通道调度
│   │   ├── extraction_persistence.py # 5 张 extracted_* 表落库
│   │   ├── data_resolver.py      # SQL→StandardizedReportData
│   │   ├── rules_engine.py       # 规则引擎薄调度层
│   │   ├── rules/          # 规则实现子包
│   │   │   ├── registry.py       # @register_rule 装饰器
│   │   │   ├── legacy_engine.py  # 历史规则大单体（新规则勿加此）
│   │   │   ├── dsl_rules.py      # DSL 动态规则
│   │   │   ├── basic.py          # 基础规则
│   │   │   ├── conditions.py     # 条件规则
│   │   │   ├── fund_type_rules.py # 基金类型规则
│   │   │   ├── supplemental.py   # 补充规则
│   │   │   └── utils.py         # 规则工具函数
│   │   ├── db_validator.py       # 数据库级校验通道
│   │   ├── text_auditor.py       # AI 文本审核通道
│   │   ├── result_aggregator.py  # 三通道差异合并
│   │   ├── export.py             # Excel/报告导出
│   │   ├── docx_parser.py        # DOCX 基础解析
│   │   ├── docx_preprocessor.py  # DOCX 预处理（5 阶段）
│   │   ├── docx_html_converter.py # DOCX→HTML 高保真转换
│   │   ├── docx_numbering.py     # Word 编号样式计算
│   │   ├── dsl_engine.py         # DSL 规则执行引擎
│   │   ├── rule_models.py        # 规则数据模型
│   │   ├── pipeline_metrics.py   # 流水线性能指标
│   │   ├── report_template.py    # 报告模板
│   │   ├── robot_service.py      # 审文对话服务
│   │   ├── audit_logger.py       # 审计日志服务
│   │   └── prompts/        # LLM Prompt 模板
│   └── utils/
│       └── filename_parser.py
└── tests/                  # 后端测试（SQLite in-memory）
    ├── conftest.py
    ├── test_*.py
    ├── rules/
    └── fund_extraction/
```

### 前端目录结构（`frontend/src/`）

```
frontend/src/
├── main.ts                 # Vue 应用启动
├── App.vue                 # 全局布局：侧边栏 + 顶部栏 + router-view
├── router/index.ts         # 路由定义 + 导航守卫
├── stores/
│   ├── app.ts              # 全局状态（用户、导航、机器人聊天开关）
│   └── audit.ts            # 审核工作台状态
├── api/
│   ├── client.ts           # Axios 实例 + JWT 注入 + 401 刷新队列
│   ├── robot.ts            # SSE 流式对话（原生 fetch）
│   ├── auth.ts / report.ts / issue.ts / rule.ts / ...
│   ├── admin.ts / analytics.ts / audit_task.ts / doc.ts
│   ├── extraction_profile.ts / fund.ts / scan_task.ts
│   ├── scanner.ts / search.ts
│   └── __tests__/client.spec.ts
├── views/
│   ├── LoginView.vue
│   ├── DashboardView.vue
│   ├── ReportsView.vue
│   ├── AuditWorkbenchView.vue
│   ├── IssuesView.vue
│   ├── RulesView.vue
│   ├── AdminView.vue
│   ├── AnalyticsView.vue
│   ├── DocsView.vue
│   ├── RobotDiaryView.vue
│   └── audit-workbench/    # 工作台子组件与 composable
├── components/
│   ├── RobotFab.vue
│   ├── RobotChatPanel.vue
│   ├── ToastNotify.vue
│   ├── EChartWidget.vue
│   └── modals/
├── styles/
│   ├── variables.css       # CSS 变量（颜色、布局、阴影）
│   ├── base.css            # 全局 reset / 字体 / 滚动条
│   └── components.css      # 原子/通用组件类
└── utils/
    ├── sanitize.ts         # DOMPurify 双配置
    └── __tests__/sanitize.spec.ts
```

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
- `/api/health`

> **注意**：路由前缀存在两种模式——大部分路由使用 `prefix="/api"`（路由内部定义子路径如 `/auth/login`、`/reports/`），但部分路由直接使用嵌套前缀如 `prefix="/api/search"`、`prefix="/api/scan-tasks"` 等。新增路由时请参考 `main.py` 中已有同领域路由的 prefix 写法保持一致。

---

## 5. 启动流程

### 本地开发（推荐）

前置依赖：Node.js ≥ 18、Python ≥ 3.12、PostgreSQL 16、Redis 7、LLM API Key。

本地开发的完整启动步骤见本文档顶部 **Quick Reference > 启动服务（本地开发）**（权威版本），此处不再重复。要点：优先复用已有独立容器 `audit-postgres`/`audit-redis`；`.env` 已存在则直接读取，禁止覆盖。

### Docker 开发启动

```bash
export POSTGRES_USER=audit
export POSTGRES_PASSWORD=<strong-password>
export JWT_SECRET=<strong-secret>
export LLM_API_KEY=sk-xxx

docker-compose up -d
# 前端仍需单独运行：cd frontend && npm install && npm run dev
```

### 生产部署

```bash
export POSTGRES_USER=...
export POSTGRES_PASSWORD=...
export JWT_SECRET=...
export LLM_API_KEY=...

docker-compose -f docker-compose.prod.yml up -d
```

生产版与开发版的关键差异：

| 项 | 开发（`docker-compose.yml`） | 生产（`docker-compose.prod.yml`） |
|----|------------------------------|-----------------------------------|
| 源码挂载 | 是 | 否 |
| Uvicorn workers | 1 + `--reload` | 4 |
| `APP_DEBUG` | 未设置（默认 `false`） | `false` |
| DB/Redis 端口 | 暴露到宿主机 | 不暴露 |
| 重启策略 | 无 | `unless-stopped` |
| 前端 | 单独 `npm run dev` | 需单独构建 `frontend/dist` 静态文件 |

> **注意**：仓库没有 `frontend/Dockerfile`，前端未纳入任何 Compose 编排，生产需自行部署 `frontend/dist`。

---

## 6. 构建、测试与 Lint

### 后端

- **安装依赖**：`pip install -r requirements.txt`
- **运行测试**：`pytest`
- **迁移**：`alembic upgrade head` / `alembic revision --autogenerate -m "desc"`
- **种子数据**：`python -m app.seed`
- **Lint/格式化**：项目未配置 ruff、black、flake8 等工具，也无相关脚本。

### 前端

npm scripts（来自 `frontend/package.json`）：

| 命令 | 作用 |
|------|------|
| `npm run dev` | Vite 开发服务器（端口 5173） |
| `npm run build` | `vue-tsc -b && vite build`（类型检查 + 生产构建） |
| `npm run preview` | 预览生产构建 |
| `npm run test` | Vitest 一次性运行 |
| `npm run test:watch` | Vitest 监听模式 |

- **Lint/格式化**：项目未配置 ESLint、Prettier 等工具。
- **类型检查**：通过 `vue-tsc -b` 在构建时强制执行。

### CI/CD

`.github/workflows/ci.yml`：

- 触发条件：`master` 分支的 `push` 与 `pull_request`
- `backend` job：Python 3.12，`pip install -r requirements.txt`，运行 `pytest --tb=short -q`
- `frontend` job：Node 18，`npm ci` → `npm run build` → `npm test`

---

## 7. 代码风格与开发约定

### 通用

- 项目文档、注释、用户可见 UI 文本主要使用**中文**。
- 代码命名使用英文：后端 `snake_case`，前端 TypeScript `camelCase` / `PascalCase`。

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
- **SSE 流式接口**：机器人对话使用原生 `fetch` + `ReadableStream`（不使用 Axios），事件类型：`session`、`thinking`、`chunk`、`done`。
- **HTML 消毒**：
  - `sanitizeReportHtml()`：报告内容，白名单含富文本标签（table/img 等）。
  - `sanitizeChatHtml()`：聊天内容，仅基础标签（b/i/br 等）。

### 关键跨文件模式

#### 新增后端 API 端点流程

1. `backend/app/models/models.py` — 添加 ORM 模型（UUID 主键、timezone 时间戳）。
2. `backend/app/schemas/<domain>.py` — 添加 Pydantic DTO（Create/Update/Response）。
3. `backend/app/services/<domain>.py` — 实现业务逻辑。
4. `backend/app/routers/<domain>.py` — 注册路由，使用 `Depends(get_db)` / `Depends(get_current_user)` / `Depends(require_role(...))`。
5. `backend/app/main.py` — `app.include_router(xxx.router, prefix="/api")`。
6. 涉及 DB schema 变更时，新建 Alembic 迁移：`alembic revision --autogenerate -m "描述"`。
7. 前端 `frontend/src/api/<domain>.ts` — 添加类型与 `mapXxx()` snake→camel 转换。

#### 前端 API 层 snake_case → camelCase 转换

不要在 Vue 组件中直接消费后端 `snake_case` 字段。每个 `api/*.ts` 必须配套 `mapXxx()`，例如 `mapReport()`、`mapIssue()`、`mapRule()`。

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

测试文件清单：

- `backend/tests/test_analytics.py`
- `backend/tests/test_audit_pipeline_units.py`
- `backend/tests/test_auth.py`
- `backend/tests/test_docx_html_converter.py`
- `backend/tests/test_docx_preprocessor.py`
- `backend/tests/test_e2e_pipeline.py`
- `backend/tests/test_extraction_pipeline.py`
- `backend/tests/test_file_safety.py`
- `backend/tests/test_filename_parser.py`
- `backend/tests/test_h1_h2_fix.py`
- `backend/tests/test_issue_status_machine.py`
- `backend/tests/test_issues.py`
- `backend/tests/test_reports.py`
- `backend/tests/test_robot.py`
- `backend/tests/rules/test_cross_period.py`
- `backend/tests/rules/test_general.py`
- `backend/tests/fund_extraction/` 下 10 个模块

### 前端测试

- **测试框架**：Vitest + jsdom + `@vue/test-utils`。
- **配置**：`frontend/vitest.config.ts`，`environment: 'jsdom'`，`globals: true`。
- **现有测试文件 3 个**：
  - `frontend/src/api/__tests__/client.spec.ts`
  - `frontend/src/stores/__tests__/app.spec.ts`
  - `frontend/src/utils/__tests__/sanitize.spec.ts`
- **当前没有组件级测试**。

---

## 9. 数据库与迁移

- **ORM**：SQLAlchemy 2.0，Base 定义于 `backend/app/core/database.py`。
- **迁移工具**：Alembic，版本脚本位于 `backend/alembic/versions/`（目前 10 个版本）。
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
- **开发种子数据**：`python -m app.seed` 会创建 2 个用户、5 个基金产品、2 份报告、3 条规则、3 个问题、3 条 DSL 规则。

### 核心数据表（约 18 张）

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
| `UPLOAD_DIR` | 上传文件存储目录 | `/tmp/audit-uploads` |
| `MAX_UPLOAD_SIZE_MB` | 最大上传文件大小 | 50 |
| `SCAN_WATCH_DIR` | 自动扫描监控目录（空则不启用） | 空 |
| `SCAN_TARGET_DIR` | 扫描后文件移动目标目录 | 空 |
| `SCAN_PROCESSED_DIR` | 已废弃，等同 `SCAN_TARGET_DIR` | 空 |
| `SCAN_INTERVAL_SECONDS` | 扫描间隔 | 60 |
| `APP_DEBUG` | 调试模式 | `false` |
| `CORS_ORIGINS` | 允许的跨域来源 | `["http://localhost:5173", "http://localhost:5174"]` |

> **重要注意**：`backend/.env.example` 与 `README.md` 中仍使用 `DEBUG=true`，但 `backend/app/core/config.py` 实际读取的字段是 `APP_DEBUG`。开发时应使用 `APP_DEBUG=true`，否则配置项不会生效。

> **当前 `.env` 实际配置**：LLM provider 为 Moonshot（`LLM_API_BASE=https://api.moonshot.cn/v1`，`LLM_MODEL=kimi-k2.6`）；`LLM_CHAT_*` 留空，故对话模型回退到审核模型。修改 LLM 相关代码或排查 AI 功能时，注意 provider 是 Moonshot 而非上方表格中的 OpenAI 默认值。

> **安全提示**：生产环境必须将 `APP_DEBUG` 设为 `false`，并将 `JWT_SECRET` 替换为强随机密钥。`config.py` 会在非调试环境下校验并拒绝使用默认弱密钥。

---

## 11. 安全注意事项

- **JWT**：HS256，access token 15 分钟过期，refresh token 7 天过期。生产必须更换 `JWT_SECRET`。
- **RBAC**：5 级角色（`admin` > `rule_admin` > `reviewer` > `auditor` = `fund_accountant`），使用 `require_role()` 工厂函数校验。
- **文件上传**：`file_safety.py` 防止路径遍历；`uploads_auth.py` 中间件对 `/uploads/*` 进行 JWT 校验。
- **HTML 消毒**：前端使用 DOMPurify 处理报告内容和聊天消息，禁止未授权脚本注入。
- **速率限制**：Redis 滑动窗口限流；Redis 不可用时降级放行并记录警告日志。
- **审计日志**：`audit_logs` 表记录关键数据变更，old/new value 以 JSONB 快照形式存储，不可修改。

---

## 12. 核心架构说明

### 双流水线

1. **抽取流水线**（`extraction_pipeline.py`）
   - 文件上传 → PDF/DOCX 解析 → 5 阶段预处理 → `extraction_dispatcher`（数值+文本双通道）→ LLM 结构化抽取 → `extraction_persistence`（5 张 `extracted_*` 表落库）→ 链式触发审核流水线。
   - **DOCX 解析双路径**：
     - 新路径：`docx_preprocessor.py`（5 阶段预处理）→ `docx_html_converter.py`（DOCX→HTML 高保真转换，直接遍历 Word XML 保留段落样式/内联格式/表格/合并单元格/图片）→ `docx_numbering.py`（编号样式计算）。
     - 旧路径：纯文本 → Markdown → HTML 二次转换（已弃用，仍保留于 `extraction.py` / `parser.py` / `preprocessor.py` 旧文件中）。
   - PDF 仍使用 `pdfplumber` 提取文本后走 Markdown→HTML 路径。

2. **审核流水线**（`audit_pipeline.py`）
   - 抽取完成后触发 → `data_resolver` 从 SQL 表构建 `StandardizedReportData` → 三通道并行审核：
     - **RulesEngine**（`rules_engine.py` + `rules/`）：DSL 规则 + 装饰器注册规则 + 遗留引擎
     - **DBValidator**（`db_validator.py`）：数据库级校验
     - **TextAuditor**（`text_auditor.py`）：AI 文本审核
   - → `result_aggregator` 差异合并 → LLM 批量复核（`_LLM_REVIEW_CONCURRENCY=5` 并发，`_LLM_REVIEW_TIMEOUT_SEC=300s` 超时）→ 生成 `audit_issue`。
   - `pipeline_metrics.py` 收集流水线各阶段性能指标。

### 规则引擎

- `rules/registry.py` 提供 `@register_rule(category, codes)` 装饰器，规则函数签名为 `(RuleContext) -> list[IssueCandidate]`。
- `rules_engine.py` 是薄调度层：先跑 DSL 规则，再跑装饰器注册规则。
- `rules/legacy_engine.py` 保留大量历史规则函数，新规则应优先使用装饰器注册。

### 双 LLM 策略

- **审核模型**（`get_audit_client`）：高精度、低温度，用于抽取和审核，要求 JSON 输出稳定、数值准确。
- **对话模型**（`get_chat_client`）：低延迟、流式输出，用于机器人聊天；未单独配置时自动回退到审核模型。

### 文件扫描器

- 若 `SCAN_WATCH_DIR` 非空，启动时自动运行文件系统扫描循环。
- 文件名解析优先使用严格格式 `{基金代码}_{报告类型}_{其余信息}.pdf/.docx`；不匹配时进入关键词模糊匹配。
- 模糊匹配仅要求文件名中出现 `年度报告`、`半年度报告/中期报告/半年报`、`季度报告/季报` 等报告类型关键词即可命中。
- 扫描处理不再强制校验文件名中的基金代码：若基金代码缺失/无效，会尝试按基金名称子串匹配数据库；仍无法匹配时使用 `UNKNOWN` 占位基金，确保文件可以继续入库并触发抽取/审核流水线。

### DOCX 预处理与转换（新增）

- `docx_preprocessor.py`：5 阶段预处理管道（标题规范化→列表修复→表格修复→格式清理→HTML 生成）。
- `docx_html_converter.py`：`DocxHtmlConverter` 类直接遍历 Word XML（lxml），生成高保真 HTML，保留段落样式、run 级内联格式、表格结构、合并单元格和图片，替代旧的"纯文本→Markdown→HTML"二次转换，大幅减少原文内容丢失。
- `docx_numbering.py`：解析 Word 编号样式定义（`abstractNum` / `num`），计算 `w:ilvl` 层级下的显示编号，供 `docx_html_converter.py` 注入有序列表序号。
- 三个模块协同工作：`docx_preprocessor` 负责"修"（修复 Word 生成的畸形 XML），`docx_html_converter` 负责"转"（XML→HTML），`docx_numbering` 负责"算"（编号计算）。

### 钩稽比对

- `routers/reconciliation.py` 提供跨报告数据交叉比对端点，校验同一基金不同期间数据的一致性。
- 配置清单见 `backend/config/reconciliation_rules.yaml`。

### 独立抽取 CLI

- `backend/fund_extraction/` 是可独立运行的批量抽取工具。
- 入口：`python -m fund_extraction.cli --input-dir <dir> --output-dir <dir>`。
- 支持规则通道 + LLM 通道双路抽取，结果合并并输出 Excel / SQLite。
- 详见 `backend/fund_extraction/README.md`。

---

## 13. 已知问题与技术债

> 以下条目基于本次代码库扫描，仅包含已确认的内容。

| # | 问题 | 位置 | 说明 |
|---|------|------|------|
| 1 | `.env.example` 与 `README.md` 使用 `DEBUG` 字段名 | `backend/.env.example:36`、`README.md:133` | `config.py` 实际读取的是 `APP_DEBUG`，直接使用 `DEBUG=true` 不会生效 |
| 2 | `frontend/src/api/fund.ts` 未做 snake_case → camelCase 映射 | `frontend/src/api/fund.ts` | 违反项目 API 层约定，组件中直接暴露 `established_date` 等后端字段 |
| 3 | 自动化测试覆盖不足 | 全局 | 核心服务（audit_pipeline、extraction_pipeline、legacy_engine、db_validator、text_auditor 等）直接测试有限；前端无组件级测试 |
| 4 | `legacy_engine.py` 仍为大单体 | `services/rules/legacy_engine.py` | 历史规则集中在一个文件，维护成本高，新规则应使用装饰器注册 |
| 5 | 没有前端 Dockerfile / 生产编排 | `docker-compose*.yml` | 前端未容器化，生产需单独构建并部署 `frontend/dist` |
| 6 | 没有统一的 Lint / 格式化配置 | 根目录 / `backend` / `frontend` | 无 ruff/black/ESLint/Prettier，代码风格靠人工约束 |
| 7 | 后端依赖无锁定文件 | `backend/requirements.txt` | 仅最低版本约束，无 `poetry.lock` / `requirements-lock.txt` |
| 8 | 前端版本号未对齐 | `frontend/package.json:4` | 版本为 `0.0.0`，与后端 API `v1.1.0` 未联动 |

### 已解决的历史条目（不再列入）

- Issue 状态机已增加 `validate_status_transition` 校验（`routers/issues.py:108`）。
- `rate_limiter.py` 已在 Redis 不可用时降级放行并记录警告日志。
- `file_safety.py` 已支持 `uploads/docs/` 子目录并通过 `relative_to(UPLOAD_ROOT)` 校验。

---

## 15. 修改前检查清单

- [ ] 是否已阅读本文件（AGENTS.md）？
- [ ] 后端修改是否涉及数据库 schema 变更？如变更，需新建 Alembic 迁移。
- [ ] 后端修改是否涉及规则引擎核心逻辑？修改后建议在 `backend/scripts/rule_coverage.py` 中检查规则覆盖率。
- [ ] 前端修改是否新增 API 调用？如有，需在对应 `api/*.ts` 中添加类型定义和 `mapXxx()` 转换函数。
- [ ] 前端修改是否引入新的 HTML 渲染？必须使用 `sanitizeReportHtml()` 或 `sanitizeChatHtml()` 消毒。
- [ ] 安全敏感修改是否检查了 RBAC 角色校验？是否影响 JWT / 上传鉴权中间件？
- [ ] 修改完成后：前后端分别运行测试，确认通过。
