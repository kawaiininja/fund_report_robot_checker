# AGENTS.md — 定期报告数字员工

> 本文档面向 AI 编程助手。如果你刚接触本项目，请通读全文后再动手改代码。

---

## Quick Reference

### Start services
```bash
docker start audit-postgres audit-redis
cd backend && uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload
cd frontend && npm run dev
```

### Test
```bash
cd backend && pytest                                    # all backend tests
cd backend && pytest tests/test_auth.py -k test_login   # filter by name
cd backend && pytest -x --tb=short                      # stop on first failure
cd backend && pytest tests/test_auth.py::test_func      # single test case
cd frontend && npm run test                              # all frontend tests
cd frontend && npm run test:watch                        # watch mode
```

### Database
```bash
cd backend && alembic upgrade head                       # apply migrations
cd backend && alembic revision --autogenerate -m "desc"  # create migration
cd backend && python -m app.seed                         # seed dev data
```

### Build
```bash
cd frontend && npm run build   # TypeScript check + Vite build
cd frontend && npm run preview # preview production build
```

### Endpoints
API: http://localhost:8000 | Docs: http://localhost:8000/docs | Frontend: http://localhost:5173
DB: postgresql://audit:auditpwd123@localhost:5432/auditdb

---

## 1. 项目概览

**定期报告数字员工**是一款面向公募基金定期报告（季报、半年报、年报）的智能审核与辅助修订系统。

- **目标用户**：审计员、基金会计、复核员、规则管理员、系统管理员
- **核心能力**：PDF/DOCX 报告上传 → 结构化数据抽取 → 规则引擎 + AI 文本审核 → 问题生成与修复建议
- **架构模式**：前后端分离，FastAPI（后端）+ Vue 3（前端）
- **当前版本**：API v1.1.0，前端 Build 20260511

---

## 2. 技术栈

### 后端
| 层级 | 技术 | 版本要求 |
|------|------|----------|
| 语言 | Python | ≥ 3.12 |
| Web 框架 | FastAPI | ≥ 0.115.0 |
| ASGI 服务器 | Uvicorn | ≥ 0.34.0 |
| ORM | SQLAlchemy | ≥ 2.0.0 |
| 迁移工具 | Alembic | ≥ 1.14.0 |
| 数据库 | PostgreSQL | 16 |
| 缓存 / 任务进度 | Redis | 7 |
| 配置管理 | Pydantic Settings | ≥ 2.0.0 |
| 认证 | python-jose + passlib（bcrypt） | — |
| HTTP 客户端 | httpx | ≥ 0.27.0 |
| PDF 解析 | pdfplumber | ≥ 0.11.0 |
| Word 解析 | python-docx | ≥ 1.1.0 |
| Excel 导出 | openpyxl | ≥ 3.1.0 |
| 文件监控 | watchdog | ≥ 4.0.0 |
| 测试 | pytest + pytest-asyncio | ≥ 8.0.0 / ≥ 0.24.0 |

### 前端
| 层级 | 技术 | 版本要求 |
|------|------|----------|
| 语言 | TypeScript | ~6.0.2 |
| 框架 | Vue 3（Composition API） | ^3.5.32 |
| 构建工具 | Vite | ^8.0.10 |
| 路由 | Vue Router | ^4.6.4 |
| 状态管理 | Pinia（Setup Store 风格） | ^3.0.4 |
| HTTP 客户端 | Axios | ^1.16.0 |
| 图表 | ECharts 6 | ^6.0.0 |
| HTML 消毒 | DOMPurify | ^3.4.2 |
| 测试 | Vitest + jsdom + @vue/test-utils | ^4.1.6 |
| 包管理器 | npm | — |

---

## 3. 项目目录结构

```
数字员工/
├── backend/                     # FastAPI 后端
│   ├── app/
│   │   ├── main.py              # FastAPI 入口：生命周期、CORS、17 个路由注册
│   │   ├── core/                # 基础设施层
│   │   │   ├── config.py        # Pydantic Settings，读取 .env
│   │   │   ├── database.py      # SQLAlchemy engine + SessionLocal + get_db()
│   │   │   ├── security.py      # JWT 签发/校验、密码哈希
│   │   │   ├── rbac.py          # 角色层级与权限校验
│   │   │   ├── llm_client.py    # 双模型 LLM 客户端（审核 + 对话）
│   │   │   ├── redis_client.py  # Redis 连接封装
│   │   │   ├── rate_limiter.py  # 滑动窗口限流（Lua 脚本）
│   │   │   ├── file_safety.py   # 上传路径安全检查
│   │   │   ├── uploads_auth.py  # /uploads/* 的 JWT 鉴权中间件
│   │   │   └── audit_middleware.py # 审计日志中间件
│   │   ├── models/
│   │   │   └── models.py        # 18 张 SQLAlchemy ORM 表
│   │   ├── schemas/             # Pydantic 请求/响应 DTO
│   │   ├── routers/             # 20 个 API 路由模块
│   │   ├── services/            # 业务逻辑层
│   │   │   ├── extraction_pipeline.py  # 抽取流水线
│   │   │   ├── audit_pipeline.py       # 审核流水线
│   │   │   ├── rules_engine.py         # 规则引擎（核心，~1742 行）
│   │   │   ├── rules/           # 规则子包（registry、legacy_engine、dsl_engine 等）
│   │   │   ├── prompts/         # LLM Prompt 模板
│   │   │   ├── scanner.py       # 文件系统扫描器
│   │   │   └── ...
│   │   ├── utils/
│   │   │   └── filename_parser.py
│   │   └── seed.py              # 开发环境初始数据种子
│   ├── alembic/                 # 数据库迁移
│   │   ├── env.py               # 动态读取 DATABASE_URL
│   │   └── versions/            # 9 个迁移脚本
│   ├── tests/                   # 后端测试
│   │   ├── conftest.py          # 256 行：SQLite in-memory、依赖 override、fixture
│   │   ├── test_auth.py
│   │   ├── test_reports.py
│   │   ├── test_issues.py
│   │   ├── test_robot.py
│   │   ├── test_analytics.py
│   │   ├── test_e2e_pipeline.py
│   │   ├── test_filename_parser.py
│   │   ├── test_h1_h2_fix.py
│   │   ├── rules/               # 规则引擎测试
│   │   └── fund_extraction/     # 11 个抽取模块测试
│   ├── fund_extraction/         # 独立 CLI 工具：批量基金数据抽取
│   │   ├── cli.py               # 入口：规则 + LLM 双通道
│   │   ├── extractors/          # 7 个领域抽取器
│   │   ├── exporters/           # Excel / SQLite 导出
│   │   └── ...
│   ├── config/
│   │   └── reconciliation_rules.yaml  # 钩稽比对规则元数据
│   ├── scripts/
│   │   └── rule_coverage.py     # 规则覆盖率检查脚本
│   ├── requirements.txt         # 18 个依赖
│   ├── pytest.ini               # 测试配置
│   ├── alembic.ini              # Alembic 配置
│   ├── Dockerfile               # python:3.12-slim
│   └── .env / .env.example      # 环境变量
│
├── frontend/                    # Vue 3 前端
│   ├── src/
│   │   ├── main.ts              # 应用入口
│   │   ├── App.vue              # 根布局：侧边栏 + 头部 + 路由视图 + 机器人聊天
│   │   ├── router/index.ts      # 12 条路由，懒加载，JWT + 角色守卫
│   │   ├── stores/              # Pinia Store（Setup 风格）
│   │   │   ├── app.ts           # 全局状态：用户、导航、机器人开关
│   │   │   └── audit.ts         # 审核工作流状态
│   │   ├── api/                 # 按领域拆分的 API 模块
│   │   │   ├── client.ts        # Axios 实例：JWT 注入、401 刷新队列
│   │   │   ├── auth.ts
│   │   │   ├── report.ts
│   │   │   ├── robot.ts         # SSE 流式对话（使用原生 fetch）
│   │   │   └── ...
│   │   ├── views/               # 12 个页面级 Vue 组件
│   │   │   ├── LoginView.vue
│   │   │   ├── DashboardView.vue
│   │   │   ├── AuditWorkbenchView.vue   # 审核工作台（~1760 行，核心页面）
│   │   │   └── ...
│   │   ├── components/          # 复用组件
│   │   │   ├── RobotChatPanel.vue
│   │   │   ├── RobotFab.vue
│   │   │   └── modals/          # 弹窗组件
│   │   ├── utils/
│   │   │   └── sanitize.ts      # DOMPurify 封装（报告 / 聊天两套配置）
│   │   └── styles/              # 无 CSS 预处理器，纯 CSS 变量系统
│   │       ├── variables.css
│   │       ├── base.css
│   │       └── components.css
│   ├── package.json
│   ├── vite.config.ts           # @/ → src/ 别名，/api 代理到 localhost:8000
│   ├── vitest.config.ts
│   └── tsconfig*.json
│
├── docs/                        # 项目文档
│   ├── architecture.md          # 完整技术架构文档
│   ├── 项目设计与开发方案.md    # 主设计文档 V3（含技术债清单）
│   ├── 项目需求终稿.md          # 最终需求文档
│   ├── data_check_rules.md      # 钩稽比对规则说明
│   ├── data_extract_rules.md    # 数据抽取规则说明
│   └── report_scanner_plan.md   # 扫描器开发计划
│
├── docker-compose.yml           # 开发环境（含 --reload、源码挂载）
├── docker-compose.prod.yml      # 生产环境（4 workers、不暴露 DB/Redis 端口）
├── .github/workflows/ci.yml     # GitHub Actions CI
└── AGENTS.md                    # 本文件
```

---

## 4. 启动与开发命令

### 前置依赖
- Node.js ≥ 18
- Python ≥ 3.12
- PostgreSQL 16（可通过 Docker 启动）
- Redis 7（可通过 Docker 启动）
- LLM API Key（OpenAI 兼容接口）

### 方式一：本地开发

**启动数据库**
```bash
# 已有容器时
docker start audit-postgres audit-redis

# 无容器时
docker-compose up -d postgres redis
```

**启动后端**
```bash
cd backend
pip install -r requirements.txt
cp .env.example .env
# 编辑 .env，必须填入 LLM_API_KEY

# 首次运行需初始化数据库
alembic upgrade head
python -m app.seed

# 开发服务器（端口 8000，热重载）
uvicorn app.main:app --reload --port 8000
```

**启动前端**
```bash
cd frontend
npm install
npm run dev    # 端口 5173，/api 自动代理到 localhost:8000
```

访问 http://localhost:5173 即可使用。

### 方式二：Docker 一键启动（仅后端 + 数据库）
```bash
export LLM_API_KEY=your-key-here
export POSTGRES_USER=audit
export POSTGRES_PASSWORD=your-db-password
export JWT_SECRET=your-jwt-secret

docker-compose up -d

# 前端仍需单独启动
cd frontend && npm install && npm run dev
```

### 关闭应用
```bash
# 停止后端/前端：在各自终端按 Ctrl+C
# 停止数据库/Redis 容器
docker-compose stop          # 保留数据卷
docker-compose down -v       # 删除数据卷（清空数据库）
```

---

## 5. 测试命令

### 后端测试
```bash
cd backend
pytest                        # 运行全部测试
pytest tests/test_auth.py    # 运行单个文件
pytest tests/test_auth.py::test_func  # 运行单个用例
pytest -x --tb=short          # 首个失败即停止，短格式回溯
pytest -k "test_login"        # 按函数名过滤
pytest -v                     # 详细输出
```

- 测试数据库使用 **SQLite in-memory**（`StaticPool` 共享连接），通过 `conftest.py` 自动创建/清理表。
- 关键 fixture：`client`（已认证）、`reviewer_client`（复核员角色）、`unauthenticated_client`。
- FastAPI 依赖 `get_db` 和 `get_current_user` 在 fixture 中被 override。

### 前端测试
```bash
cd frontend
npm run test        # 一次性运行（Vitest）
npm run test:watch  # 监听模式
npx vitest run --reporter=verbose  # 详细输出
```

- 测试环境：`jsdom`
- 现有测试覆盖：Pinia Store、Axios 拦截器、DOMPurify 消毒函数

### CI
- 文件：`.github/workflows/ci.yml`
- 触发条件：`master` 分支的 push / pull_request
- 两个并行 job：
  1. **backend**：Python 3.12，安装依赖后执行 `pytest --tb=short -q`
  2. **frontend**：Node 18，执行 `npm ci` → `npm run build` → `npm test`

---

## 6. 代码风格与约定

### 后端
- **分层架构**：Router → Schema → Service → Model，依赖严格单向。
- **依赖注入**：所有需要 DB 会话或当前用户的接口使用 FastAPI `Depends(get_db)` / `Depends(get_current_user)`。
- **路由前缀**：所有 API 路由统一挂在 `/api` 下（`main.py` 中注册）。
- **Pydantic DTO**：请求/响应模型放在 `schemas/` 下，文件名按领域划分。
- **异步优先**：数据库操作使用 `async` SQLAlchemy（视具体路由而定，部分仍使用同步 session）。
- **模型规范**：
  - 主键使用 UUID（`String(36)` 或 `Uuid`）。
  - 时间戳使用 `DateTime(timezone=True)`。
  - 大字段（`raw_text`、`content_html`）与元数据分离。
  - JSON 结构化数据使用 PostgreSQL JSONB（开发/测试时通过 `conftest.py` patch 为 SQLite JSON）。

### 前端
- **Vue 3 Composition API**：所有组件使用 `<script setup lang="ts">`。
- **Pinia Setup Store**：`defineStore('name', () => { ... })`，不用 Options API 风格。
- **路径别名**：`@/` 映射到 `src/`。
- **无 UI 组件库**：全部手写 CSS，使用 CSS 变量系统（`styles/variables.css`）。
- **API 层规范**：每个领域一个文件（`api/auth.ts`、`api/report.ts` 等），内部包含 `mapXxx()` 函数将后端 `snake_case` 转为前端 `camelCase`。
- **SSE 流式接口**：机器人对话使用原生 `fetch` + `ReadableStream`（不用 Axios），事件类型：`session`、`thinking`、`chunk`、`done`。
- **HTML 消毒**：报告内容使用 `sanitizeReportHtml()`（富标签白名单），聊天内容使用 `sanitizeChatHtml()`（基础标签白名单）。

### 通用
- 项目文档和注释主要使用**中文**。
- 用户可见的 UI 文本全部使用中文。
- 代码中的命名：后端使用英文（`snake_case`），前端 TypeScript 使用英文（`camelCase` / `PascalCase`）。

---

## 6.5 关键跨文件模式

### 新增 API 端点流程
1. `models/models.py` — 添加 ORM 模型（UUID 主键、timezone 时间戳）
2. `schemas/<domain>.py` — Pydantic DTO（Create/Update/Response 三件套）
3. `services/<domain>.py` — 业务逻辑
4. `routers/<domain>.py` — 路由，`Depends(get_db)` + `Depends(get_current_user)`
5. `main.py` — `app.include_router(xxx.router, prefix="/api")` 注册
6. 前端 `src/api/<domain>.ts` — 添加类型 + `mapXxx()` snake→camel 转换
7. 若涉及 DB schema 变更 → `alembic revision --autogenerate`

### 前端 API 层 snake_case → camelCase 转换
后端返回 `snake_case`，前端每个 `api/*.ts` 文件包含 `mapXxx()` 函数做转换。新增 API 调用时必须配套写 `mapXxx()`，不要在 Vue 组件中直接使用 `snake_case` 字段。

### 测试依赖覆盖模式
`conftest.py` 用 SQLite in-memory（`StaticPool` 共享连接）替代 PostgreSQL，并通过 `app.dependency_overrides` 替换 `get_db` 和 `get_current_user`。写新测试时直接使用 `client` / `reviewer_client` fixture，无需手动配置 DB。

### Vite 代理与上传鉴权交互
前端 `vite.config.ts` 将 `/api` 代理到 `localhost:8000`。但 `/uploads/*` 路径不走 API 代理，而是被 `AuthorizedUploadsMiddleware` 拦截做 JWT 校验。前端访问上传文件时需在请求头携带 `Authorization: Bearer <token>`。

### HTML 消毒双配置
- `sanitizeReportHtml()` — 报告内容，白名单含富文本标签（table/img 等）
- `sanitizeChatHtml()` — 聊天内容，仅基础标签（b/i/br 等）
新增 HTML 渲染场景时务必选择正确的消毒函数。

---

## 7. 数据库与迁移

- **ORM**：SQLAlchemy 2.0 风格，使用 `Mapped` 和 `mapped_column`。
- **Base**：`DeclarativeBase`，定义于 `backend/app/core/database.py`。
- **迁移工具**：Alembic。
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
- **严禁**：已应用的迁移脚本不可修改。如发现问题，应新建迁移脚本修复。
- **迁移脚本位置**：`backend/alembic/versions/`，目前共有 9 个版本。
- **开发种子数据**：`python -m app.seed` 会创建 2 个用户、5 个基金产品、2 份报告、3 条规则、3 个问题、3 条 DSL 规则。

### 核心数据表（18 张）
- `users` — 用户（5 种角色）
- `fund` — 基金产品
- `report` — 定期报告（自引用版本链 `parent_version_id`）
- `audit_issue` — 审核发现的问题
- `rule` / `rule_config` — 静态规则 / 动态 DSL 规则
- `audit_task` / `scan_log` — 统一任务模型 / 扫描日志
- `extraction_profile` — 按文档类型的抽取配置
- `extracted_basic_info`、`extracted_financial_indicators`、`extracted_nav_performance`、`extracted_portfolio`、`extracted_share_changes` — 结构化抽取结果
- `audit_logs` — 不可变审计轨迹（old_value / new_value JSONB）
- `audit_session` / `robot_chat_message` — 审文对话会话
- `document` / `system_config` / `template` — 文档管理 / 系统配置 / 模板

---

## 8. 关键环境变量

后端通过 `backend/.env` 配置（`pydantic-settings` 读取）。

| 变量 | 说明 | 默认值 |
|------|------|--------|
| `DATABASE_URL` | PostgreSQL 连接串 | `postgresql://user:pass@localhost:5432/auditdb` |
| `REDIS_URL` | Redis 连接串 | `redis://localhost:6379/0` |
| `LLM_API_KEY` | 审核模型 API 密钥（**必填**） | 空 |
| `LLM_API_BASE` | 审核模型 API 地址 | `https://api.openai.com/v1` |
| `LLM_MODEL` | 审核模型（精度优先） | `gpt-4o` |
| `LLM_CHAT_API_KEY` | 对话模型 API 密钥（空则回退审核模型） | 空 |
| `LLM_CHAT_API_BASE` | 对话模型 API 地址 | 空 |
| `LLM_CHAT_MODEL` | 对话模型（低延迟优先） | 空 |
| `JWT_SECRET` | JWT 签名密钥 | `dev-secret-change-in-production` |
| `UPLOAD_DIR` | 上传文件存储目录 | `/tmp/audit-uploads` |
| `MAX_UPLOAD_SIZE_MB` | 最大上传文件大小 | 50 |
| `SCAN_WATCH_DIR` | 自动扫描监控目录（空则不启用） | 空 |
| `SCAN_INTERVAL_SECONDS` | 扫描间隔 | 60 |
| `APP_DEBUG` | 调试模式 | `false` |
| `CORS_ORIGINS` | 允许的跨域来源 | `["http://localhost:5173", ...]` |

> **安全提示**：生产环境必须将 `APP_DEBUG` 设为 `false`，并将 `JWT_SECRET` 替换为强随机密钥。`config.py` 会在生产环境下校验并拒绝使用默认弱密钥。

> **开发环境实际连接串**：`postgresql://audit:auditpwd123@localhost:5432/auditdb`

---

## 9. 部署

### 开发环境（docker-compose.yml）
- 后端挂载本地源码，启用 `--reload`
- PostgreSQL 和 Redis 暴露端口到宿主机（5432 / 6379）
- 需手动启动前端 `npm run dev`

### 生产环境（docker-compose.prod.yml）
```bash
docker-compose -f docker-compose.prod.yml up -d
```
- 后端 4 个 Uvicorn worker，无热重载
- 不挂载源码卷
- PostgreSQL 和 Redis **不暴露端口到宿主机**
- 所有服务设置 `restart: unless-stopped`
- **必须设置环境变量**：`POSTGRES_USER`、`POSTGRES_PASSWORD`、`JWT_SECRET`、`LLM_API_KEY`

### Dockerfile
- `backend/Dockerfile`：基于 `python:3.12-slim`
- 暴露端口 8000
- 默认 CMD 带 `--reload`，生产通过 `docker-compose.prod.yml` 的 `command` 覆盖

---

## 10. 安全注意事项

- **JWT**：使用 HS256，access token 15 分钟过期，refresh token 7 天过期。密钥必须在生产环境更换。
- **RBAC**：5 级角色（`admin` > `rule_admin` > `reviewer` > `auditor` = `fund_accountant`），使用 `require_role()` 工厂函数校验。
- **文件上传**：`file_safety.py` 防止路径遍历；`uploads_auth.py` 中间件对 `/uploads/*` 进行 JWT 校验。
- **HTML 消毒**：前端使用 DOMPurify 处理报告内容和聊天消息，禁止未授权脚本注入。
- **速率限制**：Redis 滑动窗口限流，Redis 不可用时优雅降级。
- **审计日志**：`audit_logs` 表记录关键数据变更，old/new value 以 JSONB 快照形式存储，不可修改。

---

## 11. 核心架构说明

### 双流水线
1. **抽取流水线**（`extraction_pipeline.py`）：文件上传 → PDF/DOCX 解析 → 5 阶段预处理 → LLM 结构化抽取 → 按类型分发到 5 张 `extracted_*` 表
2. **审核流水线**（`audit_pipeline.py`）：抽取完成后触发 → 三通道并行审核：
   - **RulesEngine**（`rules_engine.py` + `rules/`）：DSL 规则 + 装饰器注册规则（15 类）+ 遗留引擎
   - **DBValidator**（`db_validator.py`）：数据库级校验
   - **TextAuditor**（`text_auditor.py`）：AI 文本审核
   → 结果聚合 → LLM 批量复核（5 并发信号量）→ 生成 `audit_issue`

### 双 LLM 策略
- **审核模型**（`get_audit_client`）：高精度、低温度（temp≈0.1），用于抽取和审核，要求 JSON 输出稳定、数值准确
- **对话模型**（`get_chat_client`）：低延迟、流式输出，用于机器人聊天。若未单独配置，自动回退到审核模型

### 文件扫描器
- 若 `SCAN_WATCH_DIR` 非空，启动时自动运行文件系统扫描循环
- 使用 `watchdog` + `DocumentClassifier` 按文件名解析基金代码和报告类型
- 命中文件可自动触发解析或移动到目标目录

### 独立抽取 CLI
- `backend/fund_extraction/` 是一个可独立运行的批量抽取工具
- 入口：`python -m fund_extraction.cli <input_dir>`
- 支持规则通道 + LLM 通道双路抽取，结果合并并输出 Excel / SQLite

---

## 12. 已知问题与技术债

> 以下条目均经代码库扫描验证（2026-05），仅包含确凿存在的问题。已解决的历史条目已移除。

| # | 问题 | 严重程度 | 位置 | 说明 |
|---|------|----------|------|------|
| 1 | `safe_resolve_upload_path` 安全校验空操作 | 🔴 严重 | `core/file_safety.py:47` | 绝对路径分支的 `abs_candidate.relative_to(abs_candidate)` 永远成功，等于无校验。任何本地已存在的文件均可被读取，构成任意文件读取漏洞 |
| 2 | `docs.py` 子目录存储与路径解析不兼容 | 🔴 严重 | `routers/docs.py:120` vs `file_safety.py:53` | docs 路由将文件存入 `UPLOAD_ROOT/docs/`，但 `safe_resolve_upload_path` 仅取 `Path.name` 丢弃子目录，导致文档下载 404 |
| 3 | Redis 不可用时限流完全失效 | 🔴 严重 | `core/rate_limiter.py:44-48` | `hit()` 在 Redis 连接失败时直接 `return`（静默放行），登录暴力破解防护完全消失。且降级无日志输出，运维无法察觉 |
| 4 | 自动化测试覆盖严重不足 | 🔴 严重 | 全局 | 核心服务（audit_pipeline/extraction_pipeline/legacy_engine/db_validator/text_auditor 等共 ~5632 行）零直接测试。前端 19 个测试仅覆盖 3 个工具模块，0 个组件测试 |
| 5 | Issue 状态机缺乏转换校验 | 🟠 高 | `routers/issues.py:75-77` | 仅有目标状态白名单校验（6 选 1），无 from→to 转换合法性校验。任何 Issue 可从任意状态跳到任意状态，`已消除` 状态也不在白名单中无法恢复 |
| 6 | `legacy_engine.py` 仍是 God Object | 🟠 高 | `services/rules/legacy_engine.py` | 1520 行，30+ 规则函数横跨 7 种规则类别，内部有与 `utils.py` 重复的工具函数（`_parse_num`/`_approx_eq` 等），末尾用循环批量注册而非装饰器 |
| 7 | `AuditWorkbenchView.vue` 过大 | 🟠 高 | `views/AuditWorkbenchView.vue` | 实际 1813 行（style 871 行占 48%），含硬编码 Mock 数据 ~100 行、重复样式定义（`.robot-confidence` 和 `.row-tolerance td` 各出现 2-3 次） |
| 8 | `rate_limiter.py` 异常捕获不全 | 🟠 高 | `core/rate_limiter.py:44` | `except RuntimeError` 无法捕获 `redis.exceptions.ConnectionError`（Redis 连接中断时），会导致请求 500 而非降级放行 |
| 9 | Pipeline 中同步 DB 操作仍在事件循环 | 🟡 中 | `services/audit_pipeline.py` | `run_audit_pipeline` 虽已改为 async + `asyncio.to_thread()`，但 DB 操作（SQLAlchemy 同步 ORM 的 `db.query`/`db.commit`）仍在事件循环中执行，高并发下可能成为瓶颈 |
| 10 | `.env` 使用已废弃的 `SCAN_PROCESSED_DIR` | 🟡 中 | `backend/.env:31` | `.env` 配置了废弃字段 `SCAN_PROCESSED_DIR` 而非 `SCAN_TARGET_DIR`，依赖 `config.py` 的隐式回退兼容逻辑 |

### 已解决的历史条目（不再列入）

| 原条目 | 解决情况 |
|--------|----------|
| 流水线同步阻塞事件循环 | ✅ `run_audit_pipeline` 已改为 `async def`，CPU 密集操作用 `asyncio.to_thread()` 包裹，`_run_audit_pipeline` 已从 `reports.py` 移除（`test_h1_h2_fix.py` 有验证） |
| `rules_engine.py` ~1742 行 God Object | ✅ 已重构为 80 行薄调度层 + `rules/` 子包。God Object 问题转移至 `legacy_engine.py`（见 #6） |
| 上传路径配置不一致（`file_safety.py` vs `config.py`） | ✅ `UPLOAD_DIR` 定义已统一（`file_safety.py` 从 `config.py` 读取），但存在更严重的子目录兼容问题（见 #2） |

---

## 13. 常用服务地址

| 服务 | 地址 |
|------|------|
| 后端 API | http://localhost:8000 |
| API 文档（Swagger） | http://localhost:8000/docs |
| API 文档（ReDoc） | http://localhost:8000/redoc |
| 前端开发服务器 | http://localhost:5173 |
| 数据库 | postgresql://audit:auditpwd123@localhost:5432/auditdb |

---

## 14. 修改前检查清单

- [ ] 是否已阅读 `CODEBUDDY.md` 和本文件？
- [ ] 后端修改：是否涉及数据库 schema 变更？如变更，需新建 Alembic 迁移。
- [ ] 后端修改：是否涉及规则引擎核心逻辑？修改后建议在 `backend/scripts/rule_coverage.py` 中检查规则覆盖率。
- [ ] 前端修改：是否新增 API 调用？如有，需在对应 `api/*.ts` 中添加类型定义和 `mapXxx()` 转换函数。
- [ ] 前端修改：是否引入新的 HTML 渲染？必须使用 `sanitizeReportHtml()` 或 `sanitizeChatHtml()` 消毒。
- [ ] 安全敏感修改：是否检查了 RBAC 角色校验？是否影响 JWT / 上传鉴权中间件？
- [ ] 修改完成后：前后端分别运行测试，确认通过。
