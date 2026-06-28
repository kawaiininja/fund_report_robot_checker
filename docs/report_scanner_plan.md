# 定期报告自动扫描·分类提取·校验网页应用 · 完整开发计划

> 版本：v2.0 · 日期：2026-05-16 · 主理人：齐活林（交付总监）  
> PRD：许清楚（产品经理） · 架构设计：高见远（架构师）

---

## 一、产品需求文档（PRD）

### 1.1 产品目标

构建一套面向基金运营人员的自动化报告处理平台——自动扫描指定文件夹中新增的 PDF / Word 基金报告，完成内容提取、分类入库与钩稽规则校验，并以可视化界面呈现校验结果，替代人工逐份核对，降低差错率与重复劳动。

---

### 1.2 用户故事

| # | 角色 | 期望 | 业务价值 |
|---|------|------|----------|
| US-01 | 运营专员 | 系统自动检测新报告文件入库，无需手动触发 | 解放重复劳动 |
| US-02 | 运营专员 | 系统能识别 PDF 和 Word 格式并自动提取内容 | 不同来源统一处理 |
| US-03 | 数据分析师 | 系统按基金类型将数字数据写入对应数据库表 | 后续分析直接查询结构化数据 |
| US-04 | 运营专员 | 在校验结果页面查看钩稽规则的通过/失败明细 | 快速定位数据异常 |
| US-05 | 合规审计人员 | 将校验结果导出为 Excel 或 PDF | 满足归档与上报格式要求 |

---

### 1.3 需求池

#### P0 · 核心功能（MVP 必须交付）

| ID | 功能 | 描述 |
|----|------|------|
| P0-01 | 文件夹轮询扫描 | 后台服务定时轮询指定文件夹，检测新增文件（PDF / Word），去重防重 |
| P0-02 | 格式识别路由 | 根据文件扩展名自动路由至对应解析工具（PDF / Docx 解析器） |
| P0-03 | 基金代码解析 | 从文件名中提取基金代码，查询配置表确定基金类型 |
| P0-04 | 分类内容提取 | 按基金类型分类调用数字提取与文字提取工具 |
| P0-05 | 数据入库 | 将提取数字数据按基金类型写入 SQL 数据库对应表 |
| P0-06 | 钩稽规则校验 | 执行预设钩稽规则脚本，对入库数据进行自动核验 |
| P0-07 | 校验结果展示 | 提供校验结果展示页面（通过/失败/异常明细） |

#### P1 · 重要功能

| ID | 功能 | 描述 |
|----|------|------|
| P1-01 | 结果导出 | 支持将校验结果导出为 Excel 和 PDF |
| P1-02 | 队列可视化 | 处理队列页面实时展示文件处理状态 |
| P1-03 | 配置管理 | 配置管理页面（基金代码映射 + 钩稽规则） |
| P1-04 | 错误告警 | 文件处理失败时生成错误日志并在界面告警 |

#### P2 · 扩展功能

| ID | 功能 | 描述 |
|----|------|------|
| P2-01 | 手动上传 | 支持手动上传文件触发解析 |
| P2-02 | 历史搜索 | 历史处理记录的搜索与筛选 |
| P2-03 | 消息通知 | 邮件/消息通知（校验失败时推送告警） |

---

### 1.4 核心数据流

```
📁 Watch目录 → 文件落地（.pdf / .docx）
    │
    ▼
[轮询服务 watchdog] ──识别格式──► PDF 解析器 / Word 解析器
    │
    ▼
[文件名解析] ──基金代码──► 查配置表 ──► 确定基金类型
    │
    ▼
[内容提取]
  ├─ 数字提取工具 ──► 结构化数字字段
  └─ 文字提取工具 ──► 文本摘要字段
    │
    ▼
[数据入库] ──按基金类型──► 对应 SQL 表
    │
    ▼
[钩稽校验引擎] ──► 逐条规则核对 ──► 校验结果记录
    │
    ▼
[Web 展示界面] ──► 查阅 / 导出 Excel / PDF
```

---

### 1.5 UI 页面描述

| 页面 | 功能描述 |
|------|----------|
| **Dashboard** | 统计卡片（今日扫描/成功/失败/待处理）+ 近7日趋势折线图 + 快捷入口 |
| **Queue** | 文件处理状态表格（文件名/基金代码/类型/格式/状态/操作），支持筛选 |
| **Validation Results** | 左侧筛选面板 + 右侧校验明细表 + 底部导出按钮 |
| **Settings** | Tab1 基金代码映射 / Tab2 钩稽规则管理 / Tab3 扫描路径配置 |

---

### 1.6 待确认问题

| # | 问题 | 影响范围 | 建议默认假设 |
|---|------|----------|-------------|
| Q-01 | 基金报告文件名的具体格式规则？ | FilenameParser 正则设计 | 假设 `{基金代码}_{报告类型}_{日期}.pdf` |
| Q-02 | 钩稽规则的具体业务逻辑有哪些？ | rules/ 规则实现 | 先实现示例规则，后续业务侧补充 |
| Q-03 | 基金类型有哪些？动态表字段各是什么？ | dynamic_tables 模型定义 | 先支持 equity/bond/money_market |
| Q-04 | 扫描文件夹是否需要支持多个？ | ScannerService 设计 | 先支持单目录，预留多目录扩展 |
| Q-05 | 部署环境：本地内网还是云端？ | 数据库选型+文件访问方式 | SQLite开发/PG生产，Docker部署 |
| Q-06 | 导出 Excel 是否需要特定模板/样式？ | 导出实现 | 先基础格式，后续迭代样式 |
| Q-07 | 是否需要认证/权限系统？ | API 鉴权中间件 | v1.0 不含认证，预留中间件位置 |

---

## 二、系统架构设计

### 2.1 核心技术挑战与应对

| 挑战 | 说明 | 应对方案 |
|------|------|----------|
| 文件监控可靠性 | 轮询需避免遗漏和重复处理 | watchdog 事件监听 + 数据库已处理文件去重 |
| PDF 表格提取 | 基金报告含复杂嵌套表格 | pdfplumber（简单表格）+ camelot-py（复杂线条表格）双引擎 |
| 文件名解析容错 | 基金文件名格式多样 | 正则 + 配置化模板，支持多模式匹配 |
| 钩稽规则灵活性 | 不同基金类型规则差异大 | 自研函数注册式规则引擎，热加载 |
| 数据分表存储 | 按基金类型分表，动态建表 | SQLAlchemy 动态模型 + 运行时表创建 |
| 大文件处理性能 | 报告可达数百页 | 流式提取 + 异步任务队列（BackgroundTasks） |

---

### 2.2 框架选型

#### 后端（Python FastAPI）

| 模块 | 框架/库 | 版本 | 职责 |
|------|---------|------|------|
| Web 框架 | FastAPI | ^0.115.0 | REST API、依赖注入、OpenAPI 文档 |
| 文件监控 | watchdog | ^6.0.0 | 文件系统事件监听 |
| PDF 解析 | pdfplumber | ^0.11.0 | PDF 文本与简单表格提取 |
| PDF 表格 | camelot-py[cv] | ^0.11.0 | 复杂线条表格提取 |
| Word 解析 | python-docx | ^1.1.0 | .docx 内容提取 |
| ORM | SQLAlchemy | ^2.0.0 | 数据库模型与操作 |
| 数据库 | SQLite（开发）/ PostgreSQL（生产） | - | 结构化数据持久化 |
| 规则引擎 | 自研（函数注册式） | - | 钩稽规则定义、注册、执行 |
| Excel 导出 | openpyxl | ^3.1.0 | 校验结果导出 |
| PDF 导出 | weasyprint | ^62.0 | 校验结果导出 |
| 任务队列 | asyncio + BackgroundTasks | 内置 | 异步文件处理 |
| 配置管理 | pydantic-settings | ^2.0.0 | 环境变量与配置文件 |

#### 前端（Vite + React + MUI + Tailwind CSS）

| 模块 | 框架/库 | 版本 | 职责 |
|------|---------|------|------|
| 构建工具 | Vite | ^6.0.0 | 开发服务器与生产构建 |
| UI 框架 | React | ^18.2.0 | 组件化 UI |
| 组件库 | @mui/material | ^6.0.0 | 预制 UI 组件 |
| CSS 工具 | Tailwind CSS | ^3.4.0 | 原子化 CSS |
| 图表 | recharts | ^2.12.0 | Dashboard 图表 |
| HTTP | axios | ^1.7.0 | API 请求 |
| 路由 | react-router-dom | ^6.23.0 | 前端路由 |
| 状态管理 | zustand | ^4.5.0 | 轻量全局状态 |
| 日期 | dayjs | ^1.11.0 | 日期格式化 |

---

### 2.3 分层架构图

```
┌─────────────────────────────────────────────────────────┐
│                     Frontend (SPA)                       │
│  Vite + React + MUI + Tailwind + Zustand + React Router  │
└──────────────────────────┬──────────────────────────────┘
                           │ HTTP / REST API
                           ▼
┌─────────────────────────────────────────────────────────┐
│                  Backend (FastAPI)                        │
│  ┌──────────┐ ┌──────────┐ ┌──────────┐ ┌────────────┐ │
│  │ API Layer│ │ Scanner  │ │ Parser   │ │ Rule Engine│ │
│  │ (Routers)│ │ Service  │ │ Service  │ │            │ │
│  └────┬─────┘ └────┬─────┘ └────┬─────┘ └─────┬──────┘ │
│       │            │            │              │         │
│  ┌────▼────────────▼────────────▼──────────────▼──────┐ │
│  │              Data Access Layer (SQLAlchemy)          │ │
│  └────────────────────────┬───────────────────────────┘ │
│  ┌────────────────────────▼───────────────────────────┐ │
│  │         Export Service (openpyxl + weasyprint)       │ │
│  └────────────────────────────────────────────────────┘ │
└──────────────────────────┬──────────────────────────────┘
                           ▼
              ┌────────────────────────┐
              │  SQLite / PostgreSQL   │
              └────────────────────────┘
```

**设计模式**：
- 后端：**分层架构**（API → Service → DAO），依赖注入管理服务生命周期
- 前端：**容器/展示组件分离**，Zustand 全局状态，自定义 Hook 封装数据获取
- 规则引擎：**策略模式 + 函数注册**，每条规则为独立函数

---

### 2.4 类图

```mermaid
classDiagram
    direction TB

    class ScannerService {
        +watch_dir: str
        +is_running: bool
        +observer: Observer
        +start() None
        +stop() None
        +_on_file_created(event) None
        +_is_already_processed(file_path) bool
        +_enqueue_scan(file_path) None
    }

    class ParserService {
        +parse(file_path, fund_type) ParseResult
        +_route_by_extension(file_ext) BaseExtractor
        +_extract_fund_code(file_name) str
    }

    class BaseExtractor {
        <<abstract>>
        +extract(file_path) ExtractedData
        +extract_tables(file_path) list~dict~
        +extract_text(file_path) str
    }

    class PdfExtractor {
        +pdfplumber_extract(file_path) list~dict~
        +camelot_extract(file_path) list~dict~
    }

    class DocxExtractor

    class DataService {
        +save_fund_data(scan_id, fund_type, data) int
        +_get_or_create_table(fund_type) type
    }

    class RuleEngine {
        +rules: dict
        +register(rule_id, fund_type, func) None
        +run(fund_type, data) list~ValidationResult~
    }

    class ExportService {
        +export_excel(results, scan_id) str
        +export_pdf(results, scan_id) str
    }

    ScannerService --> ParserService : uses
    ScannerService --> FilenameParser : uses
    ParserService --> BaseExtractor : routes to
    ParserService --> DataService : sends data
    BaseExtractor <|-- PdfExtractor
    BaseExtractor <|-- DocxExtractor
    DataService --> RuleEngine : triggers
    RuleEngine --> ValidationResult : produces
    ExportService --> ValidationResult : reads
    ScanRecord "1" --> "*" ValidationResult : has
    FundConfig "1" --> "*" ScanRecord : classifies
```

---

### 2.5 时序图

```mermaid
sequenceDiagram
    actor FS as 文件系统
    participant SS as ScannerService
    participant FP as FilenameParser
    participant PS as ParserService
    participant PE as PdfExtractor
    participant DE as DocxExtractor
    participant DS as DataService
    participant RE as RuleEngine
    participant DB as Database
    participant API as FastAPI
    actor UI as 前端页面

    Note over FS,DB: 阶段一：文件检测与解析
    FS->>SS: 新文件落地 (watchdog 事件)
    SS->>DB: 检查文件是否已处理
    alt 文件未处理
        SS->>DB: 创建 scan_record (status=pending)
        SS->>FP: 解析文件名 → 提取基金代码
        FP-->>SS: fund_code
        SS->>DB: 查询 fund_config → fund_type
        SS->>DB: 更新 scan_record (status=processing)
        SS->>PS: parse(file_path, fund_type)
        alt .pdf
            PS->>PE: extract(file_path)
            PE-->>PS: ExtractedData
        else .docx
            PS->>DE: extract(file_path)
            DE-->>PS: ExtractedData
        end
        PS-->>SS: ParseResult
    end

    Note over SS,DB: 阶段二：数据入库与校验
    SS->>DS: save_fund_data(scan_id, fund_type, data)
    DS->>DB: 查找/创建动态表 + INSERT
    DS-->>SS: data_record_id
    SS->>RE: run(fund_type, data)
    loop 每条钩稽规则
        RE->>RE: 执行规则函数(data)
        RE->>DB: INSERT validation_result
    end
    RE-->>SS: list~ValidationResult~

    Note over API,UI: 阶段三：结果展示与导出
    UI->>API: GET /api/queue
    API-->>UI: 处理队列数据
    UI->>API: GET /api/validation
    API-->>UI: 校验结果明细
    UI->>API: GET /api/validation/export?format=xlsx
    API-->>UI: .xlsx 文件下载
```

---

## 三、数据库设计

### 3.1 scan_records — 扫描记录表

```sql
CREATE TABLE scan_records (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    file_name     VARCHAR(255) NOT NULL,
    file_path     VARCHAR(512) NOT NULL,
    file_ext      VARCHAR(10)  NOT NULL,           -- pdf/docx
    fund_code     VARCHAR(20),
    fund_type     VARCHAR(50),
    status        VARCHAR(20)  NOT NULL DEFAULT 'pending',  -- pending/processing/parsed/validated/failed
    error_message TEXT,
    file_size     BIGINT,
    created_at    TIMESTAMP    NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at    TIMESTAMP    NOT NULL DEFAULT CURRENT_TIMESTAMP
);
```

### 3.2 fund_configs — 基金配置表

```sql
CREATE TABLE fund_configs (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    fund_code     VARCHAR(20)  NOT NULL UNIQUE,
    fund_name     VARCHAR(255) NOT NULL,
    fund_type     VARCHAR(50)  NOT NULL,           -- equity/bond/money_market/mixed
    target_table  VARCHAR(100) NOT NULL,           -- 对应数据表名
    is_active     BOOLEAN      NOT NULL DEFAULT 1,
    created_at    TIMESTAMP    NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at    TIMESTAMP    NOT NULL DEFAULT CURRENT_TIMESTAMP
);
```

### 3.3 validation_results — 校验结果表

```sql
CREATE TABLE validation_results (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    scan_record_id INTEGER NOT NULL REFERENCES scan_records(id),
    rule_id       VARCHAR(100) NOT NULL,
    rule_name     VARCHAR(255) NOT NULL,
    rule_category VARCHAR(50),
    status        VARCHAR(20)  NOT NULL,           -- passed/failed/error
    expected_value TEXT,
    actual_value   TEXT,
    detail        TEXT,
    created_at    TIMESTAMP    NOT NULL DEFAULT CURRENT_TIMESTAMP
);
```

### 3.4 scan_settings — 扫描配置表

```sql
CREATE TABLE scan_settings (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    key           VARCHAR(100) NOT NULL UNIQUE,
    value         TEXT         NOT NULL,
    description   VARCHAR(512),
    updated_at    TIMESTAMP    NOT NULL DEFAULT CURRENT_TIMESTAMP
);
```

### 3.5 fund_data_equity — 股票型基金数据表（示例动态表）

```sql
CREATE TABLE fund_data_equity (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    scan_record_id INTEGER NOT NULL REFERENCES scan_records(id),
    fund_code     VARCHAR(20)  NOT NULL,
    report_date   DATE,
    net_asset_value DECIMAL(18,4),
    total_net_assets DECIMAL(18,2),
    stock_position  DECIMAL(8,4),
    bond_position   DECIMAL(8,4),
    cash_position   DECIMAL(8,4),
    total_shares    DECIMAL(18,2),
    created_at    TIMESTAMP    NOT NULL DEFAULT CURRENT_TIMESTAMP
);
```

---

## 四、API 接口设计

| 路径 | 方法 | 入参 | 出参 | 说明 |
|------|------|------|------|------|
| `/api/scan/start` | POST | `{scan_dir?: string}` | `{code, data: {task_id}, message}` | 启动扫描 |
| `/api/scan/stop` | POST | - | `{code, data: null, message}` | 停止扫描 |
| `/api/scan/status` | GET | - | `{code, data: {is_running, scan_dir, last_scan_time}}` | 扫描状态 |
| `/api/queue` | GET | `?status=&page=&page_size=` | `{code, data: {items, total, page}}` | 处理队列 |
| `/api/queue/{id}` | GET | - | `{code, data: ScanRecord}` | 记录详情 |
| `/api/queue/{id}/retry` | POST | - | `{code, data: ScanRecord}` | 重试失败记录 |
| `/api/validation` | GET | `?scan_record_id=&status=&fund_code=&page=&page_size=` | `{code, data: {items, total, page}}` | 校验结果 |
| `/api/validation/summary` | GET | `?fund_code=&date_from=&date_to=` | `{code, data: {total, passed, failed, by_rule}}` | 校验汇总 |
| `/api/validation/export` | GET | `?scan_record_id=&format=xlsx\|pdf` | `File (binary)` | 导出 |
| `/api/config/funds` | GET | - | `{code, data: [FundConfig]}` | 基金配置列表 |
| `/api/config/funds` | POST | `FundConfigCreate` | `{code, data: FundConfig}` | 新增配置 |
| `/api/config/funds/{id}` | PUT | `FundConfigUpdate` | `{code, data: FundConfig}` | 更新配置 |
| `/api/config/funds/{id}` | DELETE | - | `{code, data: null}` | 删除配置 |
| `/api/config/scan-path` | GET/PUT | - / `{path: string}` | `{code, data: {path}}` | 扫描路径 |
| `/api/config/rules` | GET | - | `{code, data: [RuleInfo]}` | 规则列表 |
| `/api/upload` | POST | `multipart/form-data: file` | `{code, data: ScanRecord}` | 手动上传(P2) |

**API 响应约定**：
- 统一格式 `{code: int, data: any, message: string}`
- code=0 成功，code>0 业务错误，code<0 系统错误
- 分页格式 `{items: [], total: int, page: int, page_size: int}`

---

## 五、文件结构

```
fund_report_scanner/
├── backend/
│   ├── app/
│   │   ├── __init__.py                    # 应用包初始化
│   │   ├── main.py                        # FastAPI 应用入口
│   │   ├── config.py                      # Pydantic Settings 配置
│   │   ├── database.py                    # SQLAlchemy 引擎与 Session
│   │   │
│   │   ├── models/
│   │   │   ├── __init__.py
│   │   │   ├── scan_record.py             # 扫描记录模型
│   │   │   ├── fund_config.py             # 基金配置模型
│   │   │   ├── validation_result.py       # 校验结果模型
│   │   │   └── dynamic_tables.py          # 动态分表模型
│   │   │
│   │   ├── schemas/
│   │   │   ├── __init__.py
│   │   │   ├── scan.py                    # 扫描 Pydantic 模型
│   │   │   ├── validation.py              # 校验 Pydantic 模型
│   │   │   ├── config.py                  # 配置 Pydantic 模型
│   │   │   └── common.py                  # 通用响应模型
│   │   │
│   │   ├── services/
│   │   │   ├── __init__.py
│   │   │   ├── scanner.py                 # 文件扫描服务 (watchdog)
│   │   │   ├── parser.py                  # 文件解析服务 (格式路由)
│   │   │   ├── pdf_extractor.py           # PDF 提取器
│   │   │   ├── docx_extractor.py          # Word 提取器
│   │   │   ├── rule_engine.py             # 钩稽规则引擎
│   │   │   ├── data_service.py            # 数据入库服务
│   │   │   ├── export_service.py          # 导出服务
│   │   │   └── notification.py            # 通知服务 (P2 预留)
│   │   │
│   │   ├── rules/
│   │   │   ├── __init__.py
│   │   │   ├── base.py                    # 规则基类与注册装饰器
│   │   │   ├── equity_rules.py            # 股票型钩稽规则
│   │   │   ├── bond_rules.py              # 债券型规则
│   │   │   └── money_market_rules.py      # 货币型规则
│   │   │
│   │   ├── api/
│   │   │   ├── __init__.py
│   │   │   ├── deps.py                    # 依赖注入
│   │   │   ├── scan.py                    # 扫描 API
│   │   │   ├── validation.py              # 校验 API
│   │   │   ├── config_api.py             # 配置管理 API
│   │   │   └── queue.py                   # 处理队列 API
│   │   │
│   │   └── utils/
│   │       ├── __init__.py
│   │       ├── filename_parser.py         # 文件名解析
│   │       └── logger.py                  # 日志配置 (structlog)
│   │
│   ├── alembic/                           # 数据库迁移
│   ├── alembic.ini
│   ├── requirements.txt
│   └── Dockerfile
│
├── frontend/
│   ├── package.json
│   ├── vite.config.ts
│   ├── tailwind.config.ts
│   ├── tsconfig.json
│   ├── index.html
│   └── src/
│       ├── main.tsx
│       ├── App.tsx
│       ├── api/                           # Axios API 封装
│       │   ├── client.ts
│       │   ├── scan.ts
│       │   ├── validation.ts
│       │   ├── config.ts
│       │   └── queue.ts
│       ├── stores/                        # Zustand 状态管理
│       │   ├── scanStore.ts
│       │   ├── validationStore.ts
│       │   ├── configStore.ts
│       │   └── queueStore.ts
│       ├── hooks/
│       │   ├── usePolling.ts
│       │   └── useNotification.ts
│       ├── pages/
│       │   ├── Dashboard.tsx
│       │   ├── Queue.tsx
│       │   ├── ValidationResults.tsx
│       │   └── Settings.tsx
│       ├── components/
│       │   ├── layout/ (AppLayout, Sidebar)
│       │   ├── dashboard/ (StatsCards, TrendChart)
│       │   ├── queue/ (QueueTable)
│       │   ├── validation/ (ResultTable, ExportButton)
│       │   ├── settings/ (FundConfigForm, RuleConfigForm, ScanPathForm)
│       │   └── common/ (ErrorAlert, LoadingSpinner, EmptyState)
│       ├── types/                          # TypeScript 类型
│       └── utils/ (format, constants)
│
├── docs/
│   ├── system_design.md                    # 架构设计文档
│   ├── class-diagram.mermaid               # 类图
│   └── sequence-diagram.mermaid            # 时序图
│
├── docker-compose.yml
└── README.md
```

---

## 六、任务分解与依赖关系

### 任务依赖图

```
T01 [基础设施与数据层]
 ├──► T02 [后端核心服务: 扫描+解析+规则引擎]
 │         │
 │         ├──► T04 [导出功能与错误告警]
 │         │         │
 └──► T03 [前端页面与组件] ──► T04
                                │
                                └──► T05 [集成测试与端到端联调]
```

> ⚡ T02 和 T03 可**并行开发**，互不阻塞

### 任务详情

| 任务ID | 任务名称 | 依赖 | 工时 | 负责人 |
|--------|----------|------|------|--------|
| T01 | 项目基础设施与数据层 | 无 | 2天 | 寇豆码 |
| T02 | 后端核心服务（扫描+解析+规则引擎） | T01 | 3天 | 寇豆码 |
| T03 | 前端页面与组件 | T01 | 3天 | 寇豆码 |
| T04 | 导出功能与错误告警 | T02, T03 | 2天 | 寇豆码 |
| T05 | 集成测试与端到端联调 | T04 | 2天 | 严过关 |

**总预估工时**：12天（含并行，实际约10天）

#### T01：项目基础设施与数据层

**包含文件**：
- 后端：`main.py`, `config.py`, `database.py`, `models/*`, `schemas/*`, `alembic/*`, `requirements.txt`, `Dockerfile`
- 前端：`package.json`, `vite.config.ts`, `tailwind.config.ts`, `tsconfig.json`, `index.html`, `src/main.tsx`, `src/App.tsx`, `src/types/*`, `src/utils/*`

**工作内容**：
1. 初始化 FastAPI 项目，配置 CORS、异常处理、structlog 日志
2. 定义 SQLAlchemy 模型（scan_records, fund_configs, validation_results, scan_settings, 动态分表）
3. 编写 Pydantic Schema（请求/响应模型，统一返回格式）
4. 配置 Alembic 数据库迁移
5. 初始化 Vite + React + MUI + Tailwind 项目
6. 配置 TypeScript 类型定义
7. 编写 axios 封装与 API 通用类型

#### T02：后端核心服务

**包含文件**：
- `services/scanner.py`, `services/parser.py`, `services/pdf_extractor.py`, `services/docx_extractor.py`, `services/rule_engine.py`, `services/data_service.py`, `utils/filename_parser.py`, `utils/logger.py`, `rules/*`, `api/*`

**工作内容**：
1. 实现 ScannerService：watchdog 文件监听、去重检查、异步入队
2. 实现 FilenameParser：正则匹配基金代码
3. 实现 ParserService + PdfExtractor + DocxExtractor：格式路由、文本/表格提取
4. 实现 DataService：按基金类型分表写入、动态建表
5. 实现 RuleEngine：函数注册装饰器、规则执行、结果收集
6. 编写三种基金类型的钩稽规则（equity/bond/money_market）
7. 实现全部 API 路由
8. 依赖注入配置

#### T03：前端页面与组件

**包含文件**：
- `stores/*`, `hooks/*`, `pages/*`, `components/*`, `api/*`

**工作内容**：
1. 实现 Zustand 状态管理（4个 Store）
2. 实现全局布局（侧边栏 + 顶栏）
3. 实现 Dashboard 页面（统计卡片 + recharts 趋势图）
4. 实现 Queue 页面（处理状态表格 + 筛选 + 轮询刷新）
5. 实现 ValidationResults 页面（校验明细表 + 筛选 + 导出按钮）
6. 实现 Settings 页面（三个配置 Tab）
7. 实现通用组件（ErrorAlert, LoadingSpinner, EmptyState）
8. 配置前端路由

#### T04：导出功能与错误告警

**包含文件**：
- `services/export_service.py`, `services/notification.py`, 前端导出/告警组件完善

**工作内容**：
1. 实现 ExportService：openpyxl 生成 Excel + weasyprint 生成 PDF
2. 实现校验结果导出 API
3. 完善前端 ExportButton（格式选择、下载触发）
4. 实现 NotificationService（预留接口，当前写日志）
5. 完善错误告警：后端记录日志，前端实时展示

#### T05：集成测试与端到端联调

**包含文件**：
- `tests/*`, `docker-compose.yml`

**工作内容**：
1. 后端单元测试（Service 层 + Rule 引擎）
2. API 集成测试
3. 端到端联调：放入示例 PDF/Word → 验证完整流程
4. 前后端联调与 Bug 修复
5. Docker Compose 编排
6. 性能调优（大文件、轮询间隔）

---

## 七、跨文件约定

### 7.1 代码风格

- Python：PEP 8，Black 格式化，行宽 120
- TypeScript：ESLint + Prettier，2 空格，单引号
- 命名：Python snake_case；React PascalCase；hooks camelCase

### 7.2 数据库迁移

- 使用 Alembic 管理，禁止手动改库
- 动态分表（fund_data_*）由应用层 runtime 创建，不纳入 Alembic
- 开发 SQLite / 生产 PostgreSQL

### 7.3 错误处理

- Service 层抛自定义异常 → API 层 exception_handler 统一捕获
- 前端 axios 拦截器统一处理，Snackbar/Snack 弹提示

### 7.4 配置约定

- 后端：`.env` + pydantic-settings
  - `DATABASE_URL`, `SCAN_DIR`, `SCAN_INTERVAL=30`, `LOG_LEVEL=INFO`
- 前端：vite.config.ts 代理 `/api` → `http://localhost:8000`
- 不在代码中硬编码环境相关配置

### 7.5 状态流转

```
pending → processing → parsed → validated
                    ↘ failed（任何阶段均可失败）
```

### 7.6 规则注册约定

```python
@rule_engine.register(rule_id="equity_001", fund_type="equity", name="净值一致性校验")
def check_nav_consistency(data: dict) -> RuleResult:
    # 接收 dict，返回 RuleResult(status, expected, actual, detail)
    # 不抛异常，异常由引擎捕获标记为 error
    ...
```

---

## 八、依赖包清单

### 后端 requirements.txt

```
# Web 框架
fastapi==0.115.0
uvicorn[standard]==0.30.0
python-multipart==0.0.9

# 数据库
sqlalchemy==2.0.35
alembic==1.14.0
psycopg2-binary==2.9.9
aiosqlite==0.20.0

# 文件监控
watchdog==6.0.0

# PDF 解析
pdfplumber==0.11.4
camelot-py[cv]==0.11.0
ghostscript==0.7

# Word 解析
python-docx==1.1.2

# 配置管理
pydantic-settings==2.5.0
python-dotenv==1.0.1

# 导出
openpyxl==3.1.5
weasyprint==62.3

# 工具
structlog==24.4.0
httpx==0.27.0

# 开发
pytest==8.3.0
pytest-asyncio==0.24.0
```

### 前端核心依赖

```json
{
  "dependencies": {
    "react": "^18.2.0",
    "react-dom": "^18.2.0",
    "react-router-dom": "^6.23.0",
    "@mui/material": "^6.0.0",
    "@mui/icons-material": "^6.0.0",
    "@emotion/react": "^11.11.0",
    "@emotion/styled": "^11.11.0",
    "axios": "^1.7.0",
    "zustand": "^4.5.0",
    "recharts": "^2.12.0",
    "dayjs": "^1.11.0"
  },
  "devDependencies": {
    "typescript": "^5.5.0",
    "vite": "^6.0.0",
    "@vitejs/plugin-react": "^4.3.0",
    "tailwindcss": "^3.4.0",
    "postcss": "^8.4.0",
    "autoprefixer": "^10.4.0"
  }
}
```

---

## 九、风险与缓解策略

| 风险 | 可能性 | 影响 | 缓解措施 |
|------|--------|------|----------|
| PDF 格式多样，表格提取失败 | 高 | 高 | 双引擎兜底 + 人工复核标记 |
| 基金代码命名不统一 | 中 | 高 | 手动修正界面 + 模糊匹配 |
| 钩稽规则业务复杂度超预期 | 中 | 中 | 先实现框架，规则按迭代添加 |
| weasyprint 依赖系统库（cairo/pango） | 中 | 低 | Docker 预装；受限环境降级为仅 Excel |
| 大批量文件并发性能瓶颈 | 低 | 中 | 限流队列 + 异步处理 |

---

## 十、交付里程碑

```
第1-2天  → T01 完成：项目骨架可启动，数据库可迁移
第5天    → T02 完成：后端核心服务可用（扫描+解析+校验全链路）
第5天    → T03 完成：前端四个页面可交互
第7天    → T04 完成：导出功能 + 错误告警
第10天   → T05 完成：测试通过，Docker 部署就绪
```

---

*文档 v2.0 · PRD by 许清楚 · 架构 by 高见远 · 整合 by 齐活林*
