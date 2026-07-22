# 知识图谱 · 业务流程

[← 返回总览](README.md) | 相关：[后端模块](backend-modules.md) · [数据模型](data-model.md) · [前端](frontend.md)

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
    SESS --> CHAN{"7. 四通道并行审核<br/>audit_pipeline.py"}
    CHAN --> REVIEW["8. LLM 批量复核<br/>_batch_llm_review"]
    REVIEW --> AGG["9. 问题归并落库<br/>result_aggregator.persist_pipeline_issues"]
    AGG --> STATUS["10. 报告状态 → 待复核"]
    STATUS --> HUMAN(["人工复核<br/>POST /api/reports/{id}/submit-review"])
    HUMAN --> DONE(["报告状态 → 已完成"])

    style CHAN fill:#ffe0b2
```

**自动扫描路径**（旁路入口）：
`scanner.py`（发现新文件）→ `extraction_pipeline.py`（解析→提取→入库）→ 链式触发 `run_audit_pipeline`。

## 2. A / B / U / C 四审核通道

```mermaid
graph LR
    PIPE["audit_pipeline<br/>asyncio.gather 并行"] --> A["<b>A · 规则引擎</b><br/>rules_engine.py<br/>确定性数值/文档内一致性<br/>DSL + @register_rule 装饰器规则"]
    PIPE --> B["<b>B · DB 验证</b><br/>db_validator.py<br/>LLM 提取值 vs DB 标准化数据<br/>跨期/阈值/完整性"]
    PIPE --> U["<b>U · UFA 底稿勾稽</b><br/>channel_u_service.py（仅 DOCX）<br/>统一字段地址提取<br/>当期/跨期公式 AST 勾稽"]
    PIPE --> C["<b>C · LLM 文字审核</b><br/>text_auditor.py<br/>按章节: 语义/合规/风险<br/>格式/一致性"]
    A & B & U & C --> MERGE["_batch_llm_review<br/>批量复核"]
    MERGE --> OUT["result_aggregator<br/>→ audit_issue"]
```

| 通道 | 审核对象 | 实现 | 结果形态 |
|---|---|---|---|
| A | 数值计算与文档内一致性 | `services/rules_engine.py` → `rule_execution_dispatcher`（dsl/ufa_ast/regex） | 结构化问题 |
| B | 提取数据与 DB 基准比对 | `services/db_validator.py` | 差异问题 |
| U | 底稿字段勾稽（当期+跨期） | `services/channel_u_service.py` + `src/fund_extractor/` | 勾稽差异 |
| C | 文字表述 | `services/text_auditor.py` → LLM | 语义问题 |

## 3. 状态机

### 报告（Report.status）

```mermaid
stateDiagram-v2
    [*] --> 待审核
    待审核 --> 审核中: 触发 audit
    审核中 --> 待复核: pipeline 完成
    待复核 --> 已完成: submit-review
    待复核 --> 审核中: 重新审核
```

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
