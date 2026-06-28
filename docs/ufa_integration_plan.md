# UFA 数据提取与勾稽校验引擎整合方案

本方案旨在将独立的数据提取工具（`fund-extractor`）深度融合进“数字员工”项目中。我们将该高保真解析、UFA 四段式标准化数据仓库及 Excel 驱动的 AST 公式稽核引擎，重构为数字员工的 **“通道 U” (UFA 勾稽校验通道)**，并在 PostgreSQL 中实现明细层存储和跨期追溯，实现完全的代码级整合和业务闭环。

---

## User Review Required

> [!IMPORTANT]
> **1. 数据库持久化平移：**
> 为解决容器部署时的持久化丢失和分布式节点下的“数据孤岛”问题，我们将原 SQLite 方案彻底平移至 PostgreSQL。这需要在主库新增 4 张明细底稿表。我们已加入索引和清理机制防膨胀，但这仍会触发一次 Alembic 迁移。
>
> **2. 启动期 Excel 规则解析（Fail-Fast）：**
> 所有勾稽和命名规则将在应用启动时进行一次性解压、加载和 AST 预编译。若配置的 Excel 中存在语法错误（如括号未闭合），服务将拒绝启动。此改动旨在部署时即时拦截配置风险。
>
> **3. UI 高亮回溯联动：**
> 我们将在 Word 解析 HTML 阶段注入物理表格索引（如 `data-node-id="table_{index}"`），使用户在前端点击问题项时能精准跳转定位。

---

## Open Questions

> [!IMPORTANT]
> 1. **容差值 (Tolerance) 设定**：在 `ReconciliationEngine` 中公式比对的默认容差值为 `0.01`（或规则定义的精度）。是否需要在数字员工的后台配置页面提供一个系统全局容差设置（比如允许设为 `0.1` 或 `1.0`）？
> 2. **新基金历史过滤**：对于新成立不足一年的基金，如果触发了跨期规则（例如需要对比 `去年年报_`），当前引擎逻辑是检测到新成立日期晚于对比期间即自动跳过，以防止产生误报。是否需要保留该自动豁免逻辑？

---

## Proposed Changes

### 1. 数据库模型定义与迁移 [NEW]

在数字员工后端 PostgreSQL 中新增四张表，用于记录 UFA 明细值及勾稽历史，实现分布式部署下的数据一致性。

#### [MODIFY] [models.py](file:///Users/amonmiao/Documents/virtual_env/数据治理/数字员工/backend/app/models/models.py)
- 新增以下模型定义（使用 SQLAlchemy 2.0 风格）：
  1. `UFAExtractionRun`：对应每次提取的元数据（基金代码、报告类型、会计期间、状态、物理文件路径）。
  2. `UFAFieldValue`：对应每个提取出的指标坐标与数值（ufa_address, raw_value, numeric_value, source_table_index, source_row, source_col）。
  3. `UFAReconciliationRun`：对应每次勾稽比对的概要（比对范围、运行状态、规则总数、通过数、失败数、跳过数）。
  4. `UFAReconciliationResult`：对应具体的公式运行比对明细（公式名、左值、右值、差值、状态、失败原因）。
- 为高频跨期查询字段建立索引：
  - `idx_ufa_field_val_run_addr` -> `(run_id, ufa_address)`
  - `idx_ufa_extract_run_query` -> `(fund_code, report_type, period)`
- 运行 `alembic revision --autogenerate -m "add_ufa_tables"` 生成 PostgreSQL 迁移脚本并升级。

---

### 2. 源码模块平移与重构 [NEW]

将 `数据提取/fund-extractor/src/fund_extractor` 源码平移并重构，使其不再依赖本地 SQLite，而是使用 FastAPI 的 PostgreSQL 数据库连接池。

#### [NEW] [fund_extraction/](file:///Users/amonmiao/Documents/virtual_env/数据治理/数字员工/backend/app/services/fund_extraction/)
- 将 `fund-extractor` 的核心目录拷贝至 `backend/app/services/fund_extraction`，保持结构整洁：
  - `adapters/docx_raw.py` (高精度网格化适配器)
  - `parser/` (章节及表头识别)
  - `naming/` (关键词表格匹配)
  - `extraction/` (要素提取坐标引擎)
  - `ufa/` (UFA 地址 and store)
  - `cleaning/` (Decimal 清洗器)
  - `reconciliation/` (公式解析器与 AST 计算器)
- **重构数据层（PostgreSQL 改造）**：
  - 创建 `app/services/fund_extraction/output/postgres_sink.py`，替代原 `SQLiteSink`，接受 SQLAlchemy `Session` 作为参数，执行批量 SQL 写入。
  - 创建 `app/services/fund_extraction/reconciliation/postgres_data_loader.py`，替代原 `SQLiteReconciliationDataLoader`，使用 SQLAlchemy 读取 PostgreSQL 中的 UFA 历史数据进行跨期或当期比对。
  - 重构 `ReconciliationEngine` 的初始化参数，传入 `PostgreSQLDataLoader` 和 `PostgreSqlSink`。

---

### 3. 全局单例与 Startup 加载设计 [NEW]

在应用启动时一次性加载和预编译规则 Excel，防止高并发请求时的磁盘 I/O 堵塞并实现 Fail-Fast。

#### [NEW] [config_manager.py](file:///Users/amonmiao/Documents/virtual_env/数据治理/数字员工/backend/app/services/fund_extraction/config_manager.py)
- 创建全局单例 `UFARulesManager`，用于管理静态 Excel 配置。
- `load_rules_at_startup(rules_dir: Path)`：
  1. 读取并缓存在内存中：`勾稽规则表.xlsx`、`表格提取规则表.xlsx`、`基金信息表.xlsx`。
  2. 遍历所有勾稽公式，在启动期使用 `FormulaParser` 进行 AST 解析。
  3. 若捕获到 `FormulaParseError` 异常，记录详细错误行号并抛出 SystemExit 拒绝应用启动。
- 提供 `reload_rules_in_memory()` 接口，在运行时由 API 触发，重新热加载 Excel。

---

### 4. HTML 表格高亮定位打通 [MODIFY]

确保校验异常可以在前端的原生 HTML 视图中被精准高亮和点击跳转。

#### [MODIFY] [docx_html_converter.py](file:///Users/amonmiao/Documents/virtual_env/数据治理/数字员工/backend/app/services/docx_html_converter.py)
- 修改 Word 转化为 HTML 表格的渲染逻辑：
- 在输出 `<table>` 标签时，自动注入当前表格的物理索引，输出为：
  `<table class="doc-table" data-node-id="table_{table_index}">`
  （这里的 `table_index` 严格与 `DocxRawAdapter` 解析的物理索引保持一致）。

---

### 5. 流水线核心逻辑集成 [MODIFY]

将 UFA 提取校验作为 Channel U 并行并入数值审核子任务。

#### [MODIFY] [audit_pipeline.py](file:///Users/amonmiao/Documents/virtual_env/数据治理/数字员工/backend/app/services/audit_pipeline.py)
- 在 `_run_numeric_subtask` 中，对 `.docx` 格式文档，并行触发 Channel U（UFA 稽核核对）：
  1. 使用适配器转换元数据（如 `annual` -> `"年报"`，保留季度标记 `2025Q1` 等）。
  2. 检查主库 `rule` 表中该 UFA 对应规则的状态，若 `enabled == False` 则过滤跳过。
  3. 调用 `ExtractPipeline` 和 `ReconciliationEngine` 运行数值提取和公式对齐（读取 PostgreSQL 数据）。
  4. 将比对失败项（`failed` / `evaluation_failed`）以及因表格缺失导致严重 skipped 的规则，组装为数字员工标准的 `IssueCandidate`。
  5. 翻译 `severity` 为标准的 `danger`/`warning`/`info`，计算 `highlight_pos = {"type": "table", "nodeId": f"table_{table_index}"}` 从而打通定位。
  6. 格式化 `description`：提供 Rule Name/Remark + 左值及其实际名称 + 右值及其实际名称 + 差值与超限说明。

---

### 6. 控制台热加载 API 与前端 UI 交互 [MODIFY]

#### [MODIFY] [rules.py](file:///Users/amonmiao/Documents/virtual_env/数据治理/数字员工/backend/app/routers/rules.py)
- 暴露后台热重载规则接口：`POST /api/rules/ufa-reload`。
- 采用角色鉴权：`Depends(require_role(3))`（即限 rule_admin 和 admin 触发）。
- 执行 `UFARulesManager.reload_rules_in_memory()`，若报错则返回 `400 Bad Request` 并附带公式语法异常日志。

#### [MODIFY] [RulesView.vue](file:///Users/amonmiao/Documents/virtual_env/数据治理/数字员工/frontend/src/views/RulesView.vue)
- 在规则配置管理页面新增“同步 Excel 规则”按钮。
- 点击按钮调用 `POST /api/rules/ufa-reload` API，加载成功展示 Toast 提示，失败展示具体的报错公式信息弹窗。

---

## Verification Plan

### Automated Tests
1. **单元测试平移验证**：
   - 运行单元测试（包括 AST 解析器、评估器 and 数据适配层）：
     `pytest app/services/fund_extraction/tests/`
   - 验证 `PostgresDataLoader` 能正确地为当前和历史期间组装 `UFAStore`。
2. **流水线端到端测试**：
   - 使用包含故意录入错误（例如资产负债表左右不平、3.1 主要就会计数据计算偏差）的样例 Word 文档触发审核：
     `python3 run_e2e_test.py`
   - 验证 PostgreSQL 中新增 of `UFAExtractionRun` 等表包含对应的数值明细。
   - 验证 `audit_issue` 表中生成了正确的 Channel U `AuditIssue` 条目。

### Manual Verification
1. **前端高亮锚点校验**：
   - 在前端点击一条 UFA 公式不平的问题（例如资产负债表勾稽失败），验证左侧原文字段是否能自动跳转并高亮对应的表格。
2. **规则 Excel 动态重载测试**：
   - 修改 Excel 规则库文件，故意写入一条错误的计算式，点击前端页面“同步 Excel 规则”按钮，验证是否能够 Fail-Fast 阻断并在前端报错。
   - 修正公式后重新同步，验证系统是否能够重新加载恢复。
