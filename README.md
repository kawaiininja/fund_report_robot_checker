# 定期报告数字员工

基金定期报告智能审核与辅助修订系统，采用前后端分离架构。

## 前置依赖

- **Node.js** ≥ 18
- **Python** ≥ 3.12
- **PostgreSQL** 16
- **Redis** 7
- **LLM API Key**（OpenAI 兼容接口，用于审文 AI 功能）

---

## 方式一：本地开发启动

### 1. 启动 PostgreSQL 与 Redis

```bash
# 优先复用已有独立容器（推荐，容器名见 docker ps -a）：
docker start audit-postgres audit-redis

# 或使用项目自带 Compose（注意：docker-compose.yml 用了 ${VAR:?} 必填语法，需先 export）：
export POSTGRES_USER=audit POSTGRES_PASSWORD=auditpwd123 JWT_SECRET=dev-secret-change-in-production
docker-compose up -d postgres redis
```

### 2. 启动后端

```bash
cd backend

# 安装依赖
pip install -r requirements-lock.txt

# 配置环境变量
# 注意：若 backend/.env 已存在，直接编辑使用，切勿用 cp 覆盖（见 AGENTS.md 常见陷阱）
[ -f .env ] || cp .env.example .env
# 编辑 .env，必须填入 LLM_API_KEY，其他项按需修改

# 初始化数据库（首次运行）
alembic upgrade head
python -m app.seed

# 启动开发服务器（端口 8000）
uvicorn app.main:app --reload --port 8000
```

### 3. 启动前端

```bash
cd frontend

# 安装依赖
npm install

# 启动开发服务器（端口 5173，自动代理 /api 到 localhost:8000）
npm run dev
```

访问 http://localhost:5173 即可使用。

> **注意**：`npm run dev` 和 `uvicorn` 是**长期运行的开发服务器**，不会自行退出。若需关闭终端后仍保持运行，建议使用 `tmux`、`screen` 或 `nohup`：
>
> ```bash
> # tmux（推荐）：可随时 attach 查看日志
> tmux new -s backend -d "cd backend && uvicorn app.main:app --reload --port 8000"
> tmux new -s frontend -d "cd frontend && npm run dev"
>
> # 或 nohup
> cd backend && nohup uvicorn app.main:app --reload --port 8000 > backend.log 2>&1 &
> cd frontend && nohup npm run dev > frontend.log 2>&1 &
> ```

### 4. 关闭应用

在各自终端按 `Ctrl + C` 停止后端和前端进程。

数据库和 Redis 容器通过 Docker 运行，关闭时执行：

```bash
docker-compose stop
```

下次启动时执行 `docker-compose start` 即可恢复容器。

---

## 方式二：Docker 一键启动

### 1. 启动

```bash
# 设置必填环境变量（docker-compose.yml 用了 ${VAR:?} 必填语法）
export POSTGRES_USER=audit POSTGRES_PASSWORD=auditpwd123 JWT_SECRET=dev-secret-change-in-production
export LLM_API_KEY=your-key-here

# 启动所有服务（后端 + PostgreSQL + Redis）
docker-compose up -d
```

启动后后端运行在 http://localhost:8000，需单独启动前端开发服务器：

```bash
cd frontend
npm install
npm run dev
```

### 2. 查看日志

```bash
docker-compose logs -f api       # 查看后端日志
docker-compose logs -f postgres   # 查看数据库日志
```

### 3. 关闭应用

```bash
docker-compose stop          # 停止容器（保留数据卷，下次可快速恢复）
docker-compose down          # 停止并移除容器（保留数据卷）
docker-compose down -v       # 停止容器并删除数据卷（清空数据库）
```

前端同样按 `Ctrl + C` 停止。

生产部署 TLS 终结与 Redis 密码配置见 [`docs/deploy-tls.md`](docs/deploy-tls.md)。

---

## 环境变量说明

后端环境变量通过 `backend/.env` 配置，关键项：

| 变量 | 说明 | 默认值 |
|------|------|--------|
| `DATABASE_URL` | PostgreSQL 连接串 | `postgresql://user:pass@localhost:5432/auditdb` |
| `REDIS_URL` | Redis 连接串 | `redis://localhost:6379/0` |
| `LLM_API_KEY` | 审核模型 API 密钥（**必填**） | 空 |
| `LLM_API_BASE` | 审核模型 API 地址 | `https://api.openai.com/v1` |
| `LLM_MODEL` | 审核模型名称（精度优先） | `gpt-4o` |
| `LLM_CHAT_API_KEY` | 对话模型 API 密钥（空则用审核模型） | 空 |
| `LLM_CHAT_API_BASE` | 对话模型 API 地址（空则用审核模型） | 空 |
| `LLM_CHAT_MODEL` | 对话模型名称（空则用审核模型） | 空 |
| `JWT_SECRET` | JWT 签名密钥 | `dev-secret-change-in-production` |
| `UPLOAD_DIR` | 上传文件存储目录（**禁止指向 /tmp 等系统临时目录**，会被 OS 清理导致源文件丢失） | `~/.audit-uploads` |
| `SCAN_WATCH_DIR` | 自动扫描监控目录（空则不启用） | 空 |
| `APP_DEBUG` | 调试模式 | `false` |

> 生产环境须将 `APP_DEBUG` 设为 `false`，并更换强随机 `JWT_SECRET`。
>
> 完整环境变量列表见 [AGENTS.md §10](AGENTS.md#10-关键环境变量)。（`RULE_SOURCE` 与 `UFA_RULES_DIR` 已从 Settings 移除，UFA 规则加载为 DB-only 模式。）
