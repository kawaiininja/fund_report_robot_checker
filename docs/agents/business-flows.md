# 知识图谱 · 业务流程

[← 返回总览](README.md) | 相关：[能力大模块](capability-modules.md) · [后端模块](backend-modules.md) · [数据模型](data-model.md) · [前端](frontend.md)

## 1. 端到端审核主流程

```mermaid
flowchart TB
    START(["上传报告<br/>POST /api/reports/upload"]) --> PARSE["1. 文件类型检测与解析<br/>docx_parser.py / parser.py(pdfplumber)"]
    PARSE --> PRE["2. DOCX 预处理（修/转/算）<br/>docx_preprocessor.py<br/>docx_html_converter.py · docx_numbering.py"]
    PRE --> TPL["3. 模板匹配<br/>report_template.py"]
    TPL --> SAVE["4. 大字段落库<br/>Report.raw_text / content_html / parsed_structure"]
    SAVE --> EXTR["5. LLM 结构化数据提取<br/>extraction.py → extraction_dispatcher.py<br/>→ extraction_persistence.py"]
    EXTR --> WAIT(["人工/自动触发审核<br/>POST /api/reports/{id}/audit"])
    WAIT --> SESS["6. 创建 AuditSession<br/>异步 run_audit_pipeline"]
    SESS --> CHAN{"7. 多通道并行审核<br/>audit_pipeline.py<br/>U+B ∥ C（A 已退役）"}
    CHAN --> REVIEW["8. 可选通道 L 复核<br/>channel_l_runtime.run_filter_for_pipeline<br/>（audit_channel_l_enabled，缺省关）"]
    REVIEW --> AGG["9. 问题归并落库<br/>result_aggregator.persist_pipeline_issues"]
    AGG --> STATUS["10. 报告状态 → 待复核"]
    STATUS --> HUMAN(["人工复核<br/>POST /api/reports/{id}/submit-review"])
    HUMAN --> DONE(["报告状态 → 已完成"])

    style CHAN fill:#ffe0b2
```

**自动扫描路径**（旁路入口，详见 §1.1）：
`scanner.py`（发现新文件）→ `extraction_pipeline.py`（解析→提取→入库）→ 链式触发 `run_audit_pipeline(audit_only=True)`。

## 1.1 批量处理流程（文件夹扫描管线）

> Dashboard「批量处理流程监控」对应的自动流水线。**不是**人工多文件上传（`UploadModal`），而是监控目录轮询 → 分拣入库 → 提取 → 审核。

### 实体关系图

```mermaid
flowchart TB
  subgraph 入口["入口"]
    ENV["main.py lifespan<br/>SCAN_WATCH_DIR 非空 → 自动启"]
    UI["DashboardView<br/>任务启动 / 任务停止"]
    API["routers/scanner.py<br/>/scanner/start · stop · scan-now · configure · status · reset"]
    ENV --> LOOP
    UI --> API --> LOOP
  end

  subgraph 发现["发现层 services/scanner.py"]
    LOOP["start_scan_loop<br/>启动延迟 15s · 间隔 SCAN_INTERVAL_SECONDS"]
    SCAN["FolderScanner.scan<br/>指纹 md5(path:mtime:size)"]
    LOOP --> SCAN
    SCAN --> NEW["new_files[]"]
  end

  subgraph 单文件["单文件同步 _process_one_file_sync（to_thread）"]
    NEW --> CLS{"分类完整?<br/>report_type + period_end"}
    CLS -->|否| SKIP1["ScanLog=skipped<br/>不记指纹（可重试）"]
    CLS -->|是| FUND["_resolve_fund<br/>代码→名称最长子串→UNKNOWN"]
    FUND --> MOVE["move_to_target<br/>按基金类型分子文件夹 · 删源文件"]
    MOVE --> VER{"同 fund+type+period<br/>已有 Report?"}
    VER -->|审核中/待审核/待提取| SKIP2["ScanLog=skipped<br/>不记指纹"]
    VER -->|已完成等| REV["创建修订稿<br/>parent_version_id"]
    VER -->|无| NEWREP["创建初稿 Report"]
    REV & NEWREP --> ING["_ingest_file → UPLOAD_DIR<br/>Report.status=待提取<br/>ScanLog=sorted · 记指纹"]
  end

  subgraph 管线["异步管线"]
    ING --> EXT["run_extraction_pipeline<br/>Semaphore≤3"]
    EXT --> AUD["run_audit_pipeline<br/>audit_only=True"]
    AUD --> DONE["待复核 / 已完成"]
  end

  style LOOP fill:#e1f5ff
  style EXT fill:#fff3e0
  style AUD fill:#ffe0b2
```

### 阶段对照（看板 ↔ 实现）

看板进度来自 `pipeline_metrics.compute_batch_pipeline`（经 `GET /api/analytics/dashboard` → `pipeline`）。

| 看板阶段 | 实现位置 | 判定口径 |
|---|---|---|
| 文件读取 | `FolderScanner.move_to_target` | 磁盘：监控目录 vs 目标目录文件数 |
| 文件分拣 | `_process_one_file_sync` + 基金类型子文件夹 | 磁盘：目标目录一级子目录内文件数；DB：`ScanLog=sorted` |
| 信息提取 | `extraction_pipeline.run_extraction_pipeline` | `Report.status`：离开「待提取」计完成 |
| 审文审核 | `audit_pipeline.run_audit_pipeline(audit_only=True)` | `Report.status` ∈ 待复核/已完成/审核完成 |
| 结果复核 | 人工 `submit-review` | `Report.status` ∈ 已完成/审核完成 |

### 关键实体与文件

| 实体 | 路径 | 职责 |
|---|---|---|
| `FolderScanner` | `services/scanner.py` | 轮询、指纹去重、搬运、分拣 |
| `DocumentClassifier` | `utils/filename_parser.py` | 文件名 → fund_code / report_type / period_end |
| `_process_new_files` | `services/scanner.py` | 同步入库后 `create_task(extraction)` |
| `run_extraction_pipeline` | `services/extraction_pipeline.py` | 解析→HTML→LLM/规则提取→落库；并发 ≤3 |
| `run_audit_pipeline` | `services/audit_pipeline.py` | `audit_only=True` 跳过再提取，直接 U/B/C |
| `ScanLog` | `models` / 迁移 `009` | 指纹、status、sub_stage、task_id |
| `compute_batch_pipeline` | `services/pipeline_metrics.py` | 五阶段进度聚合 |
| Dashboard 控件 | `frontend/.../DashboardView.vue` | `startScanner` + `triggerScan` / `stopScanner` |

### 报告状态在批量路径上的流转

```
待提取 →（提取完成）→ 待审核 →（建 AuditSession）→ 审核中 →（pipeline 完成）→ 待复核 →（人工）→ 已完成
```

失败回滚：提取失败 → 回「待提取」；审核失败 → 回「待审核」（避免永久卡在「审核中」）。

### ScanLog 状态 / 子阶段

| status | 含义 |
|---|---|
| `skipped` | 分类不全或报告仍在处理中；**不**写指纹 |
| `sorted` | 已搬运分拣并创建 Report |
| `extracting` / `classifying` / `validating` | 管线进行中（由 `update_scan_log_stage` 推进） |
| `error` | 单文件处理异常；**写**指纹防死循环 |
| `completed` | 管线完成（与 task 关联） |

细粒度 `sub_stage` 示例：`init` / `doc_parse` / `llm_extraction` / `extraction_done` / `audit_init` …

### 并发与去重取舍

| 点 | 行为 | 原因 |
|---|---|---|
| 提取并发 | `asyncio.Semaphore(3)` | 控住解析 + LLM，避免扫多少开多少 |
| LLM 复核并发 | `channel_l_runtime` Semaphore=5、timeout=300s | 同单份审核路径（开关开启时） |
| 指纹 | 内存 `_processed_files` + 启动从 `scan_log.file_hash` 恢复 ≤5000 | 重启不整目录重跑 |
| skip 不记指纹 | 分类不全、报告「审核中/待审核/待提取」 | 允许后续重试 |
| error 记指纹 | 处理异常 | 避免坏文件死循环 |
| 同步步骤 | `asyncio.to_thread` | 扫盘/搬文件不堵事件循环；循环本身仍挂在主 loop |
| 基金兜底 | `UNKNOWN` 占位基金 | 缺代码也入库，宁进管线再人工处理 |
| 修订稿 | 同键已有终态报告 → `version=修订稿` | 支持同期末多版本 |

### API 面（admin）

| 方法 | 路径 | 作用 |
|---|---|---|
| POST | `/api/scanner/configure` | 配置 watch/target |
| POST | `/api/scanner/start` | 启动扫描循环（间隔 60s） |
| POST | `/api/scanner/stop` | 停止循环 |
| GET | `/api/scanner/status` | running / watch_dir / processed_count |
| POST | `/api/scanner/scan-now` | 立即扫一轮，异步 `_process_new_files` |
| POST | `/api/scanner/reset` | 清内存指纹 + 清空 `scan_log.file_hash` |

配置环境变量：`SCAN_WATCH_DIR`、`SCAN_TARGET_DIR`（或 `SCAN_PROCESSED_DIR` 兼容旧名）、`SCAN_INTERVAL_SECONDS`。

## 2. U / B / C / L 审核通道（A 已退役）

```mermaid
graph LR
    PIPE["audit_pipeline<br/>asyncio.gather 并行"] --> B["<b>B · DB 验证</b><br/>db_validator.py"]
    PIPE --> U["<b>U · UFA 底稿勾稽</b><br/>channel_u_service.py（仅 DOCX）"]
    PIPE --> C["<b>C · LLM 文字审核</b><br/>text_auditor.py"]
    B & U & C --> L{"L filter?<br/>audit_channel_l_enabled"}
    L -->|是| LF["channel_l_runtime"]
    L -->|否| OUT
    LF --> OUT["result_aggregator<br/>→ audit_issue"]
```

| 通道 | 审核对象 | 实现 | 结果形态 |
|---|---|---|---|
| ~~A~~ | ~~数值/文档内一致性~~ | ~~`rules_engine.run_rules`~~ | **已退役**（历史 `issue_source=rule` 保留） |
| B | 提取数据与 DB 基准比对 | `services/db_validator.py` | 差异问题 |
| U | 底稿字段勾稽（当期+跨期） | `services/channel_u_service.py` + `src/fund_extractor/` | 勾稽差异 |
| C | 文字表述 | `services/text_auditor.py` → LLM | 语义问题 |
| L | 技能化 LLM 复核/发现 | `channel_l_runtime`；按需由 `channel_l_worker` | 过滤 confirmed 或新增发现 |

开关：`audit_channel_u/b/c_enabled` 缺省开（仅 `"false"` 关）；`audit_channel_l_enabled` 缺省关（仅 `"true"` 开）；按需 L：`audit_channel_l_ondemand_enabled`。

## 3. 状态机

### 报告（Report.status）

```mermaid
stateDiagram-v2
    [*] --> 待提取: 扫描入库 / 上传后待提取
    待提取 --> 待审核: extraction_pipeline 完成
    待提取 --> 待提取: 提取失败回滚
    [*] --> 待审核: 上传后直接待审（无独立提取步时）
    待审核 --> 审核中: 触发 audit / 批量链式审核
    审核中 --> 待复核: pipeline 完成
    审核中 --> 待审核: 审核失败回滚
    待复核 --> 已完成: submit-review
    待复核 --> 审核中: 重新审核
```

批量路径必经「待提取」；手工触发审核可从「待审核」直接进入。详见 [§1.1 批量处理](#11-批量处理流程文件夹扫描管线)。

### 问题（AuditIssue.status）—— routers/issues.py `STATUS_TRANSITIONS`

```mermaid
stateDiagram-v2
    [*] --> 待处理
    待处理 --> 已确认
    待处理 --> 已驳回
    待处理 --> 已忽略
    已消除 --> 已确认
    已确认 --> 已修订
    已确认 --> 已忽略
    已确认 --> 已关闭
    已驳回 --> 已确认
    已忽略 --> 已确认
    已修订 --> 已关闭
    已修订 --> 已确认
```

状态变更入口：`PATCH /api/issues/{id}/status`（限 admin / reviewer）。

### 任务进度

审核任务进度写 Redis `audit:task:{task_id}`，前端经 `GET /api/tasks/{id}/progress` 轮询；`AuditTask` 表状态：待审核 / 审核中 / 已完成。

## 4. 审文对话（Robot）流程

```mermaid
sequenceDiagram
    participant U as 用户(前端 RobotChatPanel)
    participant R as routers/robot.py
    participant DA as core/data_access.py
    participant RS as services/robot_service.py
    participant AM as services/audit_metrics.py
    participant LLM as core/llm_client.py<br/>get_chat_client()
    participant DB as PostgreSQL

    U->>R: POST /api/robot/chat {message, report_id?}
    R->>DA: require_report_access（基金白名单校验）
    R->>RS: understand_query（语义理解）
    Note over RS: 返回 query_type 三路路由<br/>data_query / project_qa / general
    alt data_query（实时统计/指标类问题）
        R->>AM: compute_recent_audit_quality(db, workdays=3)
        Note over AM: 含今天往前 3 个工作日窗口<br/>审核量/严重度分布/自动通过率/<br/>人机一致率/危险问题处理率<br/>数字由代码确定性计算
        R->>LLM: chat_stream（DATA_BEGIN/END 注入指标 JSON）
    else project_qa（项目概念/流程类问题）
        R->>RS: build_kg_messages（知识图谱增强）
        R->>LLM: chat_stream（KNOWLEDGE_BEGIN/END）
    else general（非项目问题）
        R->>RS: build_chat_context
        R->>LLM: chat_stream（模型自身能力）
    end
    LLM-->>U: SSE: session → thinking → chunk* → done
    R->>DB: RobotChatMessage 持久化（用户+助手）
```

- 知识图谱未命中且判定为项目问题 → 固定超纲回复"这个问题有点超纲，我还在努力学习中..."；语义理解失败（query_type=None）→ KG 检索兜底，仍未命中回退通用回答。
- 数据通道窗口口径：`audit_metrics.recent_workday_window`（周一至周五为工作日，跳过周末）；窗口内零数据时据实回答"没有审核记录"，不走超纲话术。
- 前端 RobotChatPanel：助手消息按 markdown 渲染（marked + DOMPurify 消毒）；thinking 事件不在聊天区展示（仅保留流式协议）；流式期间可中止（AbortController 取消 SSE）；session_id 存 localStorage 刷新后恢复；头部 ✚ 开启新对话、🕐 打开历史会话抽屉切换会话。

辅助端点：`GET /api/robot/diary`（当日审核活动汇总）、`GET /api/robot/history/{session_id}`、`GET /api/robot/sessions`（当前用户会话列表，按最后活跃倒序最多 20 个，title 为首条用户消息截 40 字）。

## 5. RBAC 角色体系

```mermaid
graph BT
    FA["fund_accountant (1)<br/>上传报告 · 查看白名单基金数据"]
    AU["auditor (1)<br/>查看报告/问题 · 上传 · 提交复核"]
    RV["reviewer (2)<br/>触发审核 · 问题状态流转 · 删除报告 · 扫描触发"]
    RA["rule_admin (3)<br/>规则/提取规则/模板/页面配置/<br/>问题库/文档库管理"]
    AD["admin (4)<br/>全部权限 · 用户管理 · 系统配置 · 清空数据"]
    FA --> RV
    AU --> RV
    RV --> RA
    RA --> AD
```

- 实现：`core/rbac.py` 层级比较，`require_role` 取允许角色的最低等级。
- 数据范围：`core/data_access.py` — admin/rule_admin/reviewer 无限制；auditor/fund_accountant 仅见 `allowed_fund_codes` 白名单基金。

## 5.1 仪表盘：本披露窗口进度（工作日口径）

首页仪表盘 KPI"本披露窗口进度"的计算逻辑：

- **数据链路**：`DashboardView.vue` → `GET /api/analytics/dashboard` → `backend/app/routers/analytics.py` 的 `compute_disclosure_progress(now)`。
- **公式**：`进度 = min(100, round(已过工作日 / 窗口工作日 × 100))`，不在任何窗口内返回 0（前端显示"非披露窗口期"）。
- **披露窗口**（起始日落在周末时顺延到下个工作日；窗口结束日 = 起始日起第 N 个工作日）：

| 窗口 | 起始日 | 窗口长度 |
|---|---|---|
| 年报 | 1月1日 | 90 个工作日 |
| Q1 季报 | 4月1日 | 15 个工作日 |
| 半年报 | 7月1日 | 60 个工作日 |
| Q3 季报 | 10月1日 | 15 个工作日 |

- **辅助函数**（analytics.py）：`_is_workday`（周一至周五）、`_next_workday`（起始日顺延）、`_workdays_between`（已过工作日计数）、`_add_workdays`（窗口结束日推算）。
- **口径说明**：工作日仅按周一至周五判定，**未纳入法定节假日**；2026-07 由自然日口径（22/60/90 天）改为工作日口径（15/60/90 个工作日），季报与监管"季度终了后 15 个工作日"一致。
- 前端兜底：API 失败时显示默认值 65%（`DashboardView.vue` 的 `disclosureProgress` 初始值）。

## 6. 规则治理流程（策略 A）

```mermaid
flowchart LR
    EXCEL["docs/rule_engine/*.xlsx<br/>权威规则 Excel"] --> MIG["scripts/migrate_*<br/>规则入库脚本"]
    MIG --> TABLES[("ext_* / recon_*<br/>业务规则表")]
    UI["前端 RulesView /<br/>FormulaEditorView"] --> CRUD["规则表 CRUD 路由<br/>db_sheet_crud"]
    CRUD --> TABLES
    TABLES --> LOADER["ufa/db_config_loader.py<br/>启动加载 8 张表"]
    LOADER --> RM["ufa/rules_manager.py<br/>预编译 AST + 缓存"]
    RM --> DISP["rule_execution_dispatcher"]
    DISP --> EXEC["审核执行"]
    CRUD --> REV[("ruleset_revision 递增")]
    REV --> SYNC["worker_sync_service<br/>Redis pub/sub 通知全 worker"]
    SYNC --> RM

    UR["unified_rule 编辑"] --> VER["rule_version 快照"]
    VER --> APR["rule_approval 审批"]
    APR --> PUB["发布 → current_version_id"]
```

前端 Rules 页六 Tab、钩稽四 sheet、公式编辑器能力与「治理 UI ≠ 已退役通道 A」边界，见 **[文档库与规则引擎页面](docs-and-rules-pages.md)**。

## 7. PRD / TDD 要点（产品语境）

**PRD_v1.md**：
1. 覆盖公募基金季报/中报/年报的智能审核与辅助修订
2. 自动识别报告类型、基金信息、报告期，抽取字段/表格/财务指标/持仓/段落
3. 与估值、TA、持仓、行情、产品主数据、风控等多源权威数据交叉比对
4. 四类校验：文档内一致性、跨文档、跨期、文字表述合规性
5. 可追溯问题清单 + 规则库/表述库/知识库/历史问题库沉淀

**TDD_v3.md**：
1. 单体 FastAPI + Vue3/Vite/Pinia + PostgreSQL + Redis，SSE 推送进度
2. 双模型 LLM：审核模型（提取/复核）与对话模型（流式交互）分离
3. 规则引擎与 LLM 双主力：规则管"算得对不对"，LLM 管"读得懂不懂"
4. 文本预处理 5 阶段管道：去噪 → 合并跨行 → 章节切分 → 结构化输出
5. 关键风险：Pipeline 同步阻塞、测试覆盖、`rules_engine.py` 过大
