# 知识图谱 · 外部集成与基础设施

[← 返回总览](README.md) | 相关：[架构](architecture.md) · [数据模型](data-model.md)

## 集成关系图

```mermaid
graph LR
    APP["FastAPI 应用"] --> KIMI["Kimi LLM API<br/>api.kimi.com/coding/v1<br/>(OpenAI 兼容)"]
    APP --> PG[("PostgreSQL 16<br/>容器: audit-postgres")]
    APP --> REDIS[("Redis 7<br/>容器: audit-redis")]
    APP --> FS[/"本地文件系统<br/>UPLOAD_DIR=/tmp/audit-uploads"/]
    APP --> DOCX["python-docx<br/>+ 自研预处理链"]
    APP --> PDF["pdfplumber"]
    APP --> XLSX["openpyxl / xlrd / pandas<br/>规则 Excel 导入"]

    style KIMI fill:#fff3e0
```

## 1. LLM（Kimi API）

| 配置项 | 用途 | .env 变量 |
|---|---|---|
| 审核模型 | 提取/复核，精度优先（JSON 稳定、数值准确） | `LLM_API_KEY` / `LLM_API_BASE` / `LLM_MODEL=k3` |
| 对话模型 | 审文对话，低延迟流式 | `LLM_CHAT_API_KEY` / `LLM_CHAT_API_BASE` / `LLM_CHAT_MODEL=kimi-for-coding`（留空回退审核配置） |

客户端：`app/core/llm_client.py` — `LLMClient` + 模块级单例 `get_audit_client()` / `get_chat_client()`。

特性图谱：

```mermaid
graph TB
    LC["LLMClient"] --> RETRY["重试: 429/5xx 指数退避<br/>max_retries=3"]
    LC --> TEMP["temperature 自动降级<br/>Kimi 模型仅允许 temperature=1<br/>收到 invalid temperature 自动改 1 重试"]
    LC --> CB["circuit_breaker 熔断<br/>熔断时直接拒绝(circuit_open)"]
    LC --> MET["Prometheus 指标<br/>llm_calls_total"]
    LC --> STREAM["chat_stream: SSE 逐 chunk"]
    LC --> JSON["chat_json: 输出 JSON 提取/修复"]
```

消费方：`text_auditor`（C 通道）、`robot_service`（对话）、`extraction` / `extraction_dispatcher`（结构化提取）。

## 2. Redis 用途矩阵

| 场景 | 机制 | 代码位置 |
|---|---|---|
| 审核任务进度 | 键 `audit:task:{task_id}`，TTL 86400s，多 worker 共享 | `core/redis_client.py`, `routers/tasks.py` |
| 登录限流 | 滑动窗口 | `core/rate_limiter.py` |
| 规则缓存同步 | pub/sub `rules.reload {revision}`；不可用降级轮询 `ruleset_revision` 表 | `services/worker_sync_service.py` |

## 3. 文件存储

- **纯本地文件系统**，无 S3/MinIO/OSS。
- `UPLOAD_DIR=/tmp/audit-uploads`（`core/config.py`）。
- 数据库存逻辑路径 `/uploads/{stored_name}`，由 `core/file_safety.py` 安全解析（防路径穿越）。
- 生产部署注意：`/tmp` 非持久，多副本/容器重建会丢文件（潜在风险点）。

## 4. 文档解析库

| 格式 | 库 | 位置 | 备注 |
|---|---|---|---|
| DOCX | python-docx + 自研 `docx_preprocessor.py` / `docx_html_converter.py` / `docx_numbering.py` | `app/services/` | 修（修复格式）/转（HTML）/算（编号计算）三段 |
| PDF | pdfplumber | `app/services/parser.py` | 注释提及 Azure Document Intelligence，主路径未用 |
| Excel | openpyxl / xlrd / pandas | 规则迁移脚本、Excel 导入 | 规则权威源 `docs/rule_engine/*.xlsx` |

## 5. 异步与后台任务

无 Celery/RQ。机制清单：

| 机制 | 用途 |
|---|---|
| FastAPI `BackgroundTasks` | 报告上传后的异步审核（`routers/reports.py`） |
| `asyncio.create_task` + `asyncio.to_thread` | 同步 DB/CPU 操作卸载 |
| `services/scanner.py` 后台循环 | 目录扫描 → 新文件建任务 → `extraction_pipeline` → 链式触发审核 |
| `services/worker_sync_service.py` | 多 uvicorn worker 规则缓存同步协议（Redis pub/sub + DB 心跳） |
| `page_config` 清理后台任务 | 草稿/状态定期清理 |

## 6. 部署拓扑

```mermaid
graph TB
    subgraph 开发["本地开发"]
        DEV_UI["Vite :5173<br/>代理 /api → :8000"]
        DEV_API["uvicorn --reload :8000"]
    end
    subgraph 生产["生产 (docker-compose.prod.yml)"]
        PROD_API["uvicorn --workers 4<br/>TLS 终结见 docs/deploy-tls.md"]
    end
    DEV_API & PROD_API --> PG[("audit-postgres :5432")]
    DEV_API & PROD_API --> RD[("audit-redis :6379<br/>生产启用密码")]
```

- Compose 仅定义 `api`、`postgres`、`redis` 三个服务，无独立 worker 容器。
- 生产加固：Redis 密码、TLS 终结、pip-audit CI（见近期提交）。
- 观测：`/api/metrics`（Prometheus）、`/api/health`（worker_id / ruleset_revision / UFA 规则来源与计数 / extract pipeline 状态——首选排查端点）。

## 7. 关键环境变量（backend/.env）

| 变量 | 说明 |
|---|---|
| `DATABASE_URL` | `postgresql://audit:***@localhost:5432/auditdb` |
| `LLM_API_KEY` / `LLM_API_BASE` / `LLM_MODEL` | 审核模型 |
| `LLM_CHAT_API_KEY` / `LLM_CHAT_API_BASE` / `LLM_CHAT_MODEL` | 对话模型（可空→回退） |
| `JWT_SECRET` | 必须非默认值 |
| `UPLOAD_DIR` / 扫描目录配置 | 文件与扫描 |
| UFA 相关 | 见 `app/core/config.py` |

> 注意：`.env` 修改后需重启 uvicorn（`--reload` 不监听 .env）。
