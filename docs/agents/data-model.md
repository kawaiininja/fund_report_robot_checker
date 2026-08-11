# 知识图谱 · 数据模型

[← 返回总览](README.md) | 相关：[完整知识图谱 §H](project-knowledge-graph.md#h-数据模型知识图) · [后端模块](backend-modules.md) · [业务流程](business-flows.md)

> 主模型文件：`backend/app/models/models.py`（全量 ORM，含统一规则 / UFA / text_audit / audit_skill 等表族）。  
> 迁移：`backend/alembic/versions/`（001–014 + 哈希前缀单线链）。

## ER 总图（核心业务族）

```mermaid
erDiagram
    users ||--o{ audit_issue : "handler 处理"
    users ||--o{ audit_task : "handler_id"
    users ||--o{ audit_session : "operator"
    users ||--o{ robot_chat_message : user_id
    users ||--o{ audit_logs : user_id
    fund ||--o{ report : fund_id
    fund ||--o{ document : fund_id
    report ||--o{ report : "parent_version_id 版本自引用"
    report ||--o{ audit_issue : report_id
    report ||--o{ audit_session : report_id
    report ||--o{ extracted_basic_info : report_id
    report ||--o{ extracted_financial_indicators : report_id
    report ||--o{ extracted_nav_performance : report_id
    report ||--o{ extracted_portfolio : report_id
    report ||--o{ extracted_share_changes : report_id
    report ||--o{ ufa_extraction_run : report_id
    report ||--o{ ufa_reconciliation_run : report_id
    audit_task ||--o{ audit_issue : audit_task_id
    ufa_extraction_run ||--o{ ufa_field_value : run_id
    ufa_extraction_run ||--o{ ufa_reconciliation_run : extract_run_id
    ufa_reconciliation_run ||--o{ ufa_reconciliation_result : run_id
```

## 统一规则治理族

```mermaid
erDiagram
    rule_category ||--o{ rule_category : "parent_id 树"
    rule_category ||--o{ unified_rule : category_id
    unified_rule ||--|| classification_rule : "rule_id (1:1)"
    unified_rule ||--o{ rule_version : rule_id
    unified_rule }o--o| rule_version : "current_version_id 当前版本"
    unified_rule ||--o{ rule_test_case : rule_id
    unified_rule ||--o{ rule_approval : rule_id
    rule_version ||--o{ rule_approval : target_version_id
    users ||--o{ rule_approval : "requested_by / approved_by"
    users ||--o{ ruleset_revision : changed_by
    report ||--o{ rule_execution_log : report_id
    audit_task ||--o{ rule_execution_log : task_id
    audit_issue ||--o{ rule_execution_log : issue_id
```

## 表族清单（实体节点）

### 用户与权限
| 表 | 关键字段 | 说明 |
|---|---|---|
| `users` | id PK, username, role, password_hash, allowed_fund_codes | 角色：admin/rule_admin/reviewer/auditor/fund_accountant |

### 基金与报告
| 表 | 关键字段 | 说明 |
|---|---|---|
| `fund` | id, code, name, type | 基金产品 |
| `report` | id, fund_id FK, file_url, report_type, period, status, raw_text, content_html, parsed_structure, parent_version_id | 状态机：待审核→审核中→待复核→已完成 |
| `document` | id, fund_id FK | 文档库 |
| `template` | — | 报告模板 |
| `fund_category_info` / `fund_table_info` | — | 基金类别/表格信息（UFA 配置） |

### 审核会话与问题
| 表 | 关键字段 | 说明 |
|---|---|---|
| `audit_session` | id, report_id FK, operator FK, status, started_at, completed_at | 每次审核一条 |
| `audit_issue` | id, report_id FK, rule_id FK(旧), unified_rule_id FK, rule_version_id FK, handler FK, audit_task_id FK, severity, section | 状态机见业务流程图谱 |
| `audit_task` | id, handler_id FK, status, task_type | 扫描/提取任务 |
| `scan_log` | id, file_path, file_hash(指纹), status, sub_stage, task_id, file_info_json | 批量扫描日志；状态见 [业务流程 §1.1](business-flows.md#11-批量处理流程文件夹扫描管线) |
| `audit_logs` | id, user_id FK, action, target_type | 操作审计 |
| `robot_chat_message` | id, user_id FK | 审文对话历史 |

### LLM 提取结果（均挂 report_id）
`extracted_basic_info` · `extracted_financial_indicators` · `extracted_nav_performance` · `extracted_portfolio` · `extracted_share_changes`

### UFA 数据稽核流水线
| 表 | 关系 | 说明 |
|---|---|---|
| `ufa_extraction_run` | → report | 一次底稿提取运行 |
| `ufa_field_value` | → ufa_extraction_run, → report | 字段级提取值 |
| `ufa_reconciliation_run` | → ufa_extraction_run, → report | 一次勾稽运行 |
| `ufa_reconciliation_result` | → ufa_reconciliation_run | 勾稽结果明细 |

### 规则体系
| 表 | 说明 |
|---|---|
| `unified_rule` | 统一规则主表（classification 仍在统一栈；extraction/reconciliation/comparison 已迁出为业务表） |
| `rule` / `rule_config` | 旧规则表（regex / DSL 表达式），rule 支持 parent_id 树 |
| `rule_category` | 分类树（parent_id 自引用） |
| `classification_rule` | 分类规则子表（rule_id 1:1 → unified_rule） |
| `rule_version` | 规则版本快照 |
| `rule_approval` | 审批状态机 |
| `rule_test_case` | 测试用例 |
| `ruleset_revision` | 单行全局修订号（多 worker 同步用） |
| `rule_worker_heartbeat` | worker 快照加载心跳 |
| `rule_execution_log` | 规则执行日志（rule/report/task/issue 关联） |

### 提取规则业务表（类 Excel 行式）
`ext_element_rule` · `ext_naming_rule` · `ext_rule_31` · `ext_account_rule`
（权威 Excel 源在 `docs/rule_engine/表格提取规则表.xlsx` 等，经迁移脚本入库）

### 勾稽规则业务表
`recon_current_rule`（当期）· `recon_cross_rule`（跨期）· `recon_audit_report_rule`（审计报告）· `recon_accounting_data_rule`（账务数据）· `recon_audit_detail`（权威标准化源）

### 页面配置与字典
`page_module_registry` · `module_view_state`(user_id) · `module_form_draft`(user_id) · `config_change_log`(user_id) · `dictionary` · `system_config`

### 通道 C 文字审核配置
`text_audit_rule` · `text_audit_prompt_segment` · `text_audit_config`

### 通道 L 技能与运行台账
`audit_skill` · `audit_skill_version` · `audit_skill_run`（按需运行由独立 worker SKIP LOCKED 认领）

### 非 ORM 记忆存储
文件系统：`docs/knowledge_base/memory/{pending,confirmed,archived}/`（`memory_service`，非表）

## Redis 键图谱

| 键/通道 | 用途 | 生产者 → 消费者 |
|---|---|---|
| `audit:task:{task_id}` (TTL 86400s) | 审核任务进度缓存（多 worker 共享） | `audit_pipeline` → `routers/tasks.py`（前端轮询） |
| 滑动窗口键 | 登录限流 | `core/rate_limiter.py` → auth |
| pub/sub `rules.reload {revision}` | 多 worker 规则缓存重载 | `worker_sync_service` → 各 uvicorn worker |
| （降级路径） | Redis 不可用时轮询 `ruleset_revision` 表 | `worker_sync_service` |

未使用：会话缓存、持久化队列。

## 迁移链主题（22 版，按时间）

`001_initial` → 关系/索引扩展 → section/issue 标题扩展 → `004_kimi_fusion` → `005` 拆分 raw_text/content_html → `006` rule_config → `007` extracted_* 表 → `008` fund 字段调整 → `009` scan_log 扩展 → fund_stage/日期 → `010` UFA 通道表 → `011` unified_rule 系列 → `012` engine_ref Text → `013` page_config 表 → `014` dictionary → standalone rule 表 → fund_type → recon 规则 applicable_report_types → `c3` recon_audit_report/accounting_data 表 → `d4` 删 unified shadow 子表 → ext_account_rule → `d33` user_fund_scope + robot_owner
