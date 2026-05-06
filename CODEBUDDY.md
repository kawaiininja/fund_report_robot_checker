# CODEBUDDY.md This file provides guidance to CodeBuddy when working with code in this repository.

## 常用命令

### 前端（frontend/）
```bash
cd frontend
npm install          # 安装依赖
npm run dev          # 启动开发服务器（端口5173，自动代理/api到localhost:8000）
npm run build        # 生产构建（vue-tsc类型检查 + vite build，输出到dist/）
npm run preview      # 预览生产构建
```

### 后端（backend/）
```bash
cd backend
pip install -r requirements.txt    # 安装Python依赖
cp .env.example .env               # 复制环境变量模板，填入实际值（LLM_API_KEY必填）
uvicorn app.main:app --reload --port 8000   # 启动开发服务器（热重载）
alembic upgrade head               # 运行数据库迁移
alembic revision --autogenerate -m "描述"   # 生成迁移脚本
python -m app.seed                 # 数据库种子数据初始化
```

> **注意**: 项目当前无测试框架（前端无Vitest/Jest，后端无pytest），也无独立lint工具（无ESLint/Prettier/ruff/flake8），仅依赖TypeScript编译器的严格检查（`noUnusedLocals`、`noUnusedParameters`、`noFallthroughCasesInSwitch`）。

### Docker一键启动
```bash
docker-compose up -d              # 启动后端+PostgreSQL（需设置LLM_API_KEY环境变量）
docker-compose down               # 停止
```

### Spike技术验证
```bash
cd spike
python spike1_pdf_parsing.py      # Spike 1: PDF解析
python spike2_rule_baseline.py    # Spike 2: 规则基线
python spike2_llm_extraction.py   # Spike 2: LLM提取
python spike3_build_e2e_scenario.py  # Spike 3: 端到端语义校验
```

## 架构概览

本项目是"定期报告数字员工"——一个基金定期报告智能审核与辅助修订系统，采用前后端分离单体架构。前端UI已完成，后端已实现核心业务逻辑（规则引擎、PDF解析、文本预处理、LLM提取、审文对话），审核流程可端到端运行。

### 整体架构

```
用户浏览器 → Vue 3 SPA (端口5173)
                ↓ /api/* 代理
            FastAPI (端口8000)
                ↓ SQLAlchemy
            PostgreSQL 16
                ↓ OpenAI兼容API
            LLM API (72B+模型)
```

前端通过Vite开发代理将`/api`请求转发到后端。生产部署时需配置反向代理。

### 前端架构（Vue 3 + Vite + TypeScript + Pinia）

**技术栈**: Vue 3.5、Vue Router 4（懒加载）、Pinia 3、Axios、TypeScript 6（严格模式：`noUnusedLocals`、`noUnusedParameters`、`noFallthroughCasesInSwitch`）、Vite 8

**路径别名**: `@/` 映射到 `src/`（在`tsconfig.app.json`和`vite.config.ts`中同步配置）

**TypeScript配置**: 使用project references结构（`tsconfig.json` → `tsconfig.app.json` + `tsconfig.node.json`），`ignoreDeprecations: "6.0"`兼容TS 6。

**10个页面路由**（`src/router/index.ts`）:
- `/` DashboardView — 首页仪表盘
- `/login` LoginView — 登录页
- `/audit` AuditWorkbenchView — 审核工作台（核心页面，三栏布局：目录树280px+正文flex:1+审核面板380px）
- `/analytics` AnalyticsView — 统计报表
- `/rules` RulesView — 规则与知识库
- `/reports` ReportsView — 报告中心
- `/issues` IssuesView — 问题中心
- `/admin` AdminView — 系统管理
- `/docs` DocsView — 文档库
- `/:pathMatch(.*)*` NotFoundView — 404

**API层**（`src/api/`）: 每个模块一个文件，均含`USE_MOCK = true`开关。`client.ts`配置了axios实例（`baseURL: '/api'`、`timeout: 30000`）、JWT请求拦截器（从`localStorage`读取`access_token`注入`Authorization: Bearer`头）、401响应拦截器（自动用`refresh_token`调用`POST /api/auth/refresh`刷新并重试原请求，刷新失败则跳转`/login`）。切换Mock/真实API只需改此开关。

**状态管理**（`src/stores/`）:
- `app.ts` — 全局状态：当前用户、导航、审文面板开关
- `audit.ts` — 审核工作台状态：当前报告、文档树、问题列表、对话历史

**全局组件**: `RobotFab.vue`（审文悬浮召唤球）+ `RobotChatPanel.vue`（对话面板，含快捷提问）+ `ToastNotify.vue`（通知），挂载在`App.vue`中，全局可用。

**样式**: CSS变量系统（`variables.css`）+ 原子组件样式（`components.css`，12KB较大）+ 重置样式（`base.css`）。

**Mock数据**: `public/mock/`目录存放JSON文件，前端API层在`USE_MOCK=true`时直接读取。

### 后端架构（Python + FastAPI + SQLAlchemy）

**技术栈**: FastAPI、Uvicorn、SQLAlchemy 2、Alembic、psycopg2-binary、pydantic-settings、python-jose(JWT)、passlib(bcrypt)、httpx、pdfplumber

**配置**（`app/core/config.py`）: 通过`pydantic-settings`从环境变量/`.env`加载：`DATABASE_URL`、`JWT_SECRET`、`JWT_ALGORITHM`(HS256)、`ACCESS_TOKEN_EXPIRE_MINUTES`(15min)、`REFRESH_TOKEN_EXPIRE_DAYS`(7天)、`LLM_API_KEY`、`LLM_API_BASE`、`UPLOAD_DIR`、`MAX_UPLOAD_SIZE_MB`(50)、`DEBUG`（支持字符串解析：`"true"/"1"/"yes"/"debug"` → `True`）、`CORS_ORIGINS`。环境变量模板见`backend/.env.example`。

**分层结构**:
- `core/` — 配置、数据库引擎/会话依赖注入、JWT/密码安全工具、LLM客户端（`llm_client.py`，封装OpenAI兼容API，支持重试/JSON解析/流式响应/token估算）
- `models/` — 8个SQLAlchemy ORM模型（见下表）
- `schemas/` — Pydantic请求/响应模型：`auth.py`、`report.py`、`issue.py`、`rule.py`
- `routers/` — 8个路由模块（auth/reports/issues/rules/robot/analytics/tasks/admin），reports路由已完整实现上传→解析→审核全流程
- 健康检查端点：`GET /api/health` 返回 `{"status": "ok", "version": "1.0.0"}`
- `services/` — 核心业务逻辑（见下方详细说明）

**数据库模型**（`models/models.py`）:

| 模型 | 表名 | 关键字段 |
|------|------|---------|
| User | users | 5种角色(admin/reviewer/submitter/auditor/observer) |
| Fund | fund | 基金名称、代码 |
| Report | report | 版本链(version_of)、JSONB parsed_structure |
| AuditIssue | audit_issue | JSONB highlight_position、6种严重度 |
| Rule | rule | 分类树(category_path)、正则表达式pattern |
| AuditSession | audit_session | 关联报告+审核人 |
| RobotChatMessage | robot_chat_message | 对话历史、消息角色 |
| AuditLog | audit_logs | JSONB old_value/new_value |

**数据库迁移**: 使用Alembic，配置文件`alembic.ini`，脚本目录`alembic/`。种子数据通过`app/seed.py`初始化。

**CORS**: 开发环境允许localhost:5173和5174。

### 服务层架构（services/）

这是后端核心业务逻辑层，按审核流程的5个阶段组织：

1. **`parser.py`** — PDF解析：封装pdfplumber提取文本，输出原始文本供预处理
2. **`preprocessor.py`** — 文本预处理管道（5阶段）：
   - PDF提取 → 去空格/去噪声 → 合并跨行（5条启发式规则H1-H5，90-95%准确率） → 章节切分（正则，>98%准确率） → 结构化输出`Stage4Output`
   - 解决PDF文本的额外空格和跨行拆分问题（Spike关键发现）
3. **`extraction.py`** — LLM结构化数据提取：调用`core/llm_client.py`执行5个提取任务（分类/财务指标/前十大持仓/份额变动/净值表现），输出`FullExtractionResult`
4. **`rules_engine.py`** — 规则引擎（68KB，最大服务模块）：
   - 基于`钩稽规则.md`中的跨表/跨期/类型专属规则实现
   - 核心接口：`run_rules()`、`run_rules_by_category()`、`get_rule_summary()`
   - 数据结构：`RuleContext`（输入上下文）、`IssueCandidate`（检出问题）
   - 规则按基金类型和报告类型分类执行
5. **`robot_service.py`** — 审文对话：构建上下文（关联报告内容+问题列表），调用LLM生成审核建议
6. **`audit_logger.py`** — 审计日志：记录操作变更的old_value/new_value

**LLM Prompt模板**（`services/prompts/`）: 5个提取任务的Prompt文本文件，被`extraction.py`加载使用：
- `task1_classify.txt` — 报告分类（基金类型×报告类型）
- `task2_financial.txt` — 主要财务指标提取
- `task3_top10.txt` — 前十大持仓提取
- `task4_shares.txt` — 份额变动提取
- `task5_nav_performance.txt` — 净值表现提取

### 核心业务流程

1. **PDF上传** → `parser.py`提取文本 → `preprocessor.py`5阶段管道清洗和章节切分
2. **LLM结构化提取** → `extraction.py`执行5个提取任务，从文本中提取基金净值、持仓等结构化数据
3. **规则引擎校验** → `rules_engine.py`对提取数据执行钩稽规则（跨表平衡、跨期一致性、类型专属规则），输出`IssueCandidate`
4. **审核工作台** → 前端三栏布局展示报告内容、问题列表、高亮定位
5. **审文对话** → `robot_service.py`构建上下文，LLM流式生成审核建议（SSE）

### 钩稽规则体系（业务核心）

`钩稽规则.md`定义了完整的数据一致性校验规则体系，是`rules_engine.py`的业务需求来源：

- **通用规则（G-xxx）**: 资产负债表平衡、利润表逻辑、净资产变动表钩稽、份额变动、跨期连续性、§3与财务报表交叉验证
- **类型专属规则**: 主动权益(EQ-xxx)、债券型(BD-xxx)、ETF/指数(IDX-xxx)、货币型(MM-xxx)、QDII(QD-xxx)
- **报告类型差异**: 季报简式(QR-xxx，无完整财报)、年报/中报(AR-xxx，含审计)
- **跨周期连续性(CY-xxx)**: 年报→季报→年报的份额/净值连续验证
- **优先级**: P0（致命，如资产≠负债+净资产）→ P1（严重）→ P2（一般）→ P3（提示）

### Spike技术验证结论

3轮Spike已完成，结论为"GO(附条件)"：
- **Spike 1**: PDF文本提取可行（90%检出率），表格还原不可行——采用"PDF文本提取→LLM结构化提取"路径
- **Spike 2**: 规则引擎(正则)做数值校验（基线100%），LLM做语义提取（72B模型≥85%），两者互补
- **Spike 3**: LLM语义校验可行（81%检出率，误报率8%），需持续优化Prompt降低误报

### Docker部署

`docker-compose.yml`定义2个服务：`api`(FastAPI，端口8000)和`postgres`(PostgreSQL 16，端口5432，默认库`auditdb`/用户`user`/密码`pass`)。后端代码通过volume挂载实现热重载。数据持久化使用命名卷`pgdata`。环境变量`LLM_API_KEY`需在宿主机设置（默认为空）。

### 开发约定

- 前端API层统一使用`USE_MOCK`开关控制Mock/真实API，不要删除此开关
- 后端路由统一使用`/api`前缀，由`main.py`中`include_router`统一添加
- 数据库变更必须通过Alembic迁移，不要手动改表
- 配置项通过环境变量注入（`core/config.py`的Settings类），不要硬编码
- LLM调用统一通过`core/llm_client.py`，不要直接使用httpx调用LLM API
- `前端页面设计.html`是原始高保真原型（3511行单文件），仅供参考，不在构建流程中
- 修改钩稽规则时，同步更新`钩稽规则.md`和`services/rules_engine.py`
