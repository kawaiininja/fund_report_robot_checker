# 规则统一治理实施方案（策略 A：统一存储，单一真相源）

> 基于 `AGENTS.md` 规则体系现状扫描与头脑风暴确认，将项目四类规则（分类 / 抽取 / 比对 / 一致性校验）从"代码 + DB + Excel 三处孤立"收敛为"DB 单一真相源 + Excel 作为导入源 + 统一执行调度"。
>
> 版本：v1.0  日期：2026-06-28  作者：数字员工项目组

---

## 0. 背景与基线

### 0.1 现状（四套孤立系统）

| # | 规则系统 | 存储位置 | 规模 | 前端可见 | 可编辑 | 执行引擎 |
|---|---------|---------|------|---------|--------|---------|
| 1 | Python `@register_rule` | 代码 `services/rules/` | ~45 条 / 15 类 | 仅启停 | 否 | `rules_engine.py` |
| 2 | DB `Rule` 表 | PostgreSQL | 种子 3 条 | ✅ 列表/编辑 | 是（基础字段） | DSL 引擎 |
| 3 | DB `RuleConfig` 表 | PostgreSQL | 种子 3 条 | ❌ 未接入 | 是（DSL+阈值） | `dsl_engine.py` |
| 4 | UFA Excel 勾稽+提取 | Excel → 内存快照 | 当期+跨期+提取表 | 仅"同步"按钮 | 否 | UFA AST 引擎 |

### 0.2 核心痛点

- **前端 `RulesView.vue` 仅查 `Rule` 表**，UFA 规则不可见，分类计数按比例伪造，测试弹窗仅做客户端正则，无版本管理。
- `legacy_engine.py` 1520 行未拆分，工具函数与 `utils.py` 重复。
- 钩稽规则在 Excel 中维护，无版本、无审计、无回滚，热重载仅刷新内存快照。
- 四套执行入口（`rules_engine` / `dsl_engine` / `db_validator` / `ufa.reconciliation.engine`）无统一调度契约。

### 0.3 策略 A 决策

> **统一存储，单一真相源**：四类规则全部落库到统一 DB 表族（Excel 保留为导入源），前端页面成为唯一规则管理入口，执行引擎通过统一接口调度，实现"配置 → 版本 → 执行 → 验证"闭环。

---

## 1. 总体目标与阶段性里程碑

### 1.1 总体目标

| 维度 | 目标 | 验收标准 |
|------|------|---------|
| 存储统一 | 四类规则收敛到统一 DB 表族，Excel 降级为导入源 | 页面可查询/编辑全部规则；Excel 同步后 DB 与内存一致 |
| 分类挂载 | 前端 6 大一级分类及其子节点准确挂载对应规则，计数真实 | 各节点计数与 DB 实际条数一致（非估算） |
| 版本管理 | 每次规则变更产生版本快照，可回滚 | 历史版本可查看、可一键回滚、含变更人/时间/差异 |
| 执行闭环 | 页面配置的规则经统一调度接口执行，结果可验证 | 单规则测试用真实执行引擎；批量执行产出可追溯 |
| 风险可控 | 迁移期间线上审核不中断 | 灰度切换 + 回滚预案 + 数据一致性校验 |

### 1.2 阶段性里程碑（5 阶段）

```
阶段一(基座)  →  阶段二(抽取+分类)  →  阶段三(勾稽落库)  →  阶段四(执行闭环)  →  阶段五(收尾)
   W1-W2            W3-W5                W6-W9              W10-W12            W13-W14
```

#### 阶段一：统一规则基座（W1-W2）

**目标**：建立统一 DB 表族 + 分类注册表 + 统一查询 API，前端页面接入真实聚合数据。

**交付物**：
1. 新建 Alembic 迁移，引入统一规则表族（见 §2.1）。
2. `services/rule_registry_service.py`：统一规则注册表，聚合四套来源为统一视图。
3. 改造 `routers/rules.py` 的 `list_rules` 支持按分类树节点过滤，返回真实计数。
4. 前端 `RulesView.vue` 分类计数改为服务端返回，移除"按比例估算"逻辑。
5. 单元测试：分类挂载准确性、计数一致性。

**里程碑验收**：页面 6 大一级分类及其子节点显示真实规则数；`Rule` / `RuleConfig` / UFA 三来源规则均可查询。

#### 阶段二：抽取规则与分类规则落库（W3-W5）

**目标**：将 UFA 提取规则（`表格提取规则表.xlsx`）与基金/报告分类规则结构化落库。

**交付物**：
1. `services/rule_migration/extraction_rule_importer.py`：从 Excel 导入 `ExtractRule` 到 `extraction_rule` 表，含校验与去重。
2. `services/rule_migration/classification_rule_importer.py`：将 `filename_parser.py` 与 `fund_registry` 中的分类逻辑提取为可配置规则，落库到 `classification_rule` 表。
3. 前端"字段抽取规则"节点下展示提取规则（表格名/列结构/分割列），支持编辑。
4. 前端"报告分类规则"节点下展示分类规则（关键词组合 → 标准表名/基金类型），阶段二仅支持可见、可测试、灰度预览；生产分类启用需经黄金文件名集回归通过。
5. 数据迁移脚本 + 回滚脚本 + 一致性校验脚本。

**里程碑验收**：Excel 提取规则与 DB 落库数据一致（脚本校验）；分类规则可在页面查看/测试，灰度命中结果与现有分类逻辑一致。

#### 阶段三：勾稽规则落库与版本管理（W6-W9）

**目标**：UFA 当期/跨期勾稽规则从 Excel 迁移到 DB，引入版本管理。

**交付物**：
1. `reconciliation_rule` 表 + 统一 `rule_version` 版本表（见 §2.3 / §2.4）。
2. `services/rule_migration/reconciliation_rule_importer.py`：Excel → DB 一次性迁移 + 增量同步。
3. 改造 `UFARulesManager`：启动时优先从 DB 加载，Excel 作为 fallback/导入源；热重载改为重载 DB。
4. `services/rule_version_service.py`：版本快照、差异对比、一键回滚。
5. 前端"一致性校验规则"节点下展示当期/跨期勾稽规则，含公式、适用范围、版本历史。
6. 版本回滚 API + 审计日志记录。

**里程碑验收**：勾稽规则在 DB 中可编辑；版本切换后执行结果与历史一致；AST 预编译错误可页面查看。

#### 阶段四：执行调度统一与验证闭环（W10-W12）

**目标**：统一执行调度接口，单规则测试接真实引擎，批量执行可追溯。

**交付物**：
1. `services/rule_execution_dispatcher.py`：统一调度入口，按规则类型路由到对应引擎（Python/DSL/UFA-AST）。
2. `routers/rules.py` 新增 `POST /rules/{id}/test`：单规则测试，支持传入样例数据，返回执行结果。
3. `routers/rules.py` 新增 `POST /rules/{id}/dry-run`：对指定报告 dry-run，返回命中情况。
4. 前端测试弹窗改造：调用后端真实执行引擎，替换客户端正则模拟。
5. 执行结果与 `audit_issue` 关联，规则版本号写入 issue，支持按版本追溯。

**里程碑验收**：页面任意规则可真实测试；dry-run 结果与正式审核一致；issue 可追溯到规则版本。

#### 阶段五：收尾与清理（W13-W14）

**目标**：清理遗留代码，补全文档，全量回归。

**交付物**：
1. 拆分 `legacy_engine.py`：将历史规则迁移到 `@register_rule` 装饰器注册，删除重复工具函数。
2. 更新 `AGENTS.md`：规则体系章节重写，新增"规则统一治理"章节。
3. 更新 `docs/字段映射与勾稽校验对应方案.md`：补充 DB 落库后的地址映射。
4. 全量回归测试 + 性能基准对比。
5. 灰度切换：按基金类型逐步启用 DB 规则源，监控命中率。

**里程碑验收**：`legacy_engine.py` 缩减至 < 200 行或删除；全量测试通过；线上审核命中率无回归。

---

## 2. 数据结构定义与存储模型

### 2.1 统一规则表族 ER 概览

```
┌───────────────────┐     ┌──────────────────────┐     ┌─────────────────────────┐
│  rule_category    │     │  unified_rule        │     │  rule_version            │
│ (分类树节点)       │←───│  (统一规则主表)       │───→│  (版本快照)              │
└───────────────────┘     └──────────────────────┘     └─────────────────────────┘
        │                          │                            │
        │                          ▼                            │
        │               ┌──────────────────────┐                │
        │               │  规则类型子表(1:1)    │                │
        │               │  classification_rule │                │
        │               │  extraction_rule     │                │
        │               │  comparison_rule     │                │
        │               │  reconciliation_rule │                │
        │               └──────────────────────┘                │
        ▼                                                        ▼
┌───────────────────┐                               ┌─────────────────────────┐
│ rule_test_case    │                               │ rule_execution_log      │
│ (测试用例)         │                               │ (执行日志)              │
└───────────────────┘                               └─────────────────────────┘
```

### 2.2 `unified_rule`（统一规则主表）

所有规则的公共元数据，按 `rule_kind` 区分四类。

| 字段 | 类型 | 说明 |
|------|------|------|
| `id` | UUID PK | |
| `category_id` | UUID FK → `rule_category.id` | 所属分类树节点 |
| `rule_kind` | enum | `classification` / `extraction` / `comparison` / `reconciliation` |
| `code` | varchar(50) unique | 规则编号，如 `G-003`、`EXT-年报-资产负债表` |
| `name` | varchar(200) | |
| `description` | text | |
| `severity` | varchar(10) | `info` / `warning` / `danger` |
| `enabled` | bool | 是否参与执行；`false` 表示停用 |
| `status` | enum | `draft` / `active` / `deprecated` / `archived` |
| `source` | varchar(20) | `db` / `python` / `excel_import` / `manual` |
| `engine_type` | varchar(20) | `python_decorator` / `dsl` / `ufa_ast` / `regex` |
| `engine_ref` | varchar(200) | Python 规则的模块路径/DSL 表达式 ID/UFA 公式 |
| `priority` | int | 同类规则冲突或短路时的优先级 |
| `effective_from` / `effective_to` | date | 规则适用报告期范围，空表示不限制 |
| `applicable_fund_types` | JSONB | 适用基金类型白名单（空=全部） |
| `excluded_fund_types` | JSONB | 不适用基金类型 |
| `applicable_fund_codes` | JSONB | 适用基金代码白名单 |
| `excluded_fund_codes` | JSONB | 不适用基金代码 |
| `applicable_report_types` | JSONB | 适用报告类型（年报/中报/季报） |
| `skip_new_fund` | bool | 新基金是否跳过 |
| `source_fingerprint` | varchar(128) | Excel 行内容 hash / Python 函数签名 / DSL 内容 hash，用于漂移检测 |
| `current_version_id` | UUID FK → `rule_version.id` | 当前生效版本 |
| `created_at` / `updated_at` | timestamptz | |
| `created_by` / `updated_by` | UUID FK → users | |

### 2.3 四类规则子表（1:1 扩展）

#### `classification_rule`（分类规则）

| 字段 | 类型 | 说明 |
|------|------|------|
| `rule_id` | UUID FK → `unified_rule.id` PK | |
| `classify_target` | enum | `fund_type` / `report_type` |
| `keywords` | JSONB | 关键词组合（全部命中判定） |
| `output_value` | varchar(100) | 命中后输出的标准值（如"货币型"/"年报"） |
| `priority` | int | 多规则冲突时的优先级 |
| `production_enabled` | bool | 是否实际影响生产分类；阶段二默认 `false` |

#### `extraction_rule`（抽取规则）

| 字段 | 类型 | 说明 |
|------|------|------|
| `rule_id` | UUID FK PK | |
| `report_type` | varchar(20) | 年报/中报/季报 |
| `table_name` | varchar(100) | 标准表名 |
| `total_cols` | varchar(10) | 总列数，`X` 表示动态 |
| `item_col` | varchar(5) | 项目名称列（A/B/C） |
| `data_start_col` | varchar(5) | 数据起始列 |
| `item_start_row` | int | 项目起始行 |
| `column_names` | JSONB | 各数据列标准列名 |
| `split_col` | varchar(5) | 期间分割列 |
| `split_keyword` | varchar(50) | 分割关键词（如"上年度"） |
| `share_count` | int | 3.1 专用：份额列数 |

#### `comparison_rule`（数据比对规则）

| 字段 | 类型 | 说明 |
|------|------|------|
| `rule_id` | UUID FK PK | |
| `left_ufa` | text | 左操作数 UFA 地址 |
| `right_ufa` | text | 右操作数 UFA 地址 |
| `operator` | enum | `eq` / `ne` / `gt` / `lt` / `ge` / `le` / `approx` |
| `tolerance_abs` | numeric | 绝对容差 |
| `tolerance_pct` | numeric(5,4) | 相对容差 |
| `mapping_direction` | varchar(20) | 字段映射方向（如 `report→standard`） |

#### `reconciliation_rule`（一致性校验规则，含当期/跨期钩稽）

| 字段 | 类型 | 说明 |
|------|------|------|
| `rule_id` | UUID FK PK | |
| `recon_scope` | enum | `current`（当期）/ `cross`（跨期） |
| `formula` | text | 标准化勾稽公式 |
| `raw_formula` | text | 原始公式（Excel 原文） |
| `problem_type` | varchar(50) | 问题类型分类 |
| `rule_sheet` | varchar(50) | 来源 Sheet（当期勾稽/跨期勾稽） |
| `rule_no` | varchar(20) | Excel 原始序号 |
| `remark` | text | 备注 |

### 2.4 版本与执行表

#### `rule_version`（版本快照）

| 字段 | 类型 | 说明 |
|------|------|------|
| `id` | UUID PK | |
| `rule_id` | UUID FK → `unified_rule.id` | |
| `version_no` | int | 版本号（递增） |
| `snapshot` | JSONB | 规则完整快照（含子表） |
| `change_summary` | text | 变更摘要 |
| `changed_fields` | JSONB | 变更字段列表 |
| `created_at` | timestamptz | |
| `created_by` | UUID FK → users | |

#### `rule_execution_log`（执行日志）

| 字段 | 类型 | 说明 |
|------|------|------|
| `id` | UUID PK | |
| `rule_id` | UUID FK | |
| `rule_version_id` | UUID FK | 执行时生效的版本 |
| `report_id` | UUID FK | 关联报告 |
| `execution_mode` | enum | `test` / `dry_run` / `production` |
| `status` | enum | `pass` / `fail` / `error` / `skipped` |
| `duration_ms` | int | 执行耗时 |
| `worker_id` | varchar(100) | 多 worker 下定位执行节点 |
| `result_detail` | JSONB | 执行结果明细 |
| `executed_at` | timestamptz | |

#### `rule_test_case`（测试用例）

| 字段 | 类型 | 说明 |
|------|------|------|
| `id` | UUID PK | |
| `rule_id` | UUID FK | |
| `name` | varchar(200) | |
| `input_data` | JSONB | 输入样例 |
| `expected_status` | enum | `pass` / `fail` |
| `expected_detail` | JSONB | 预期结果 |
| `last_run_at` | timestamptz | 最近执行时间 |
| `last_run_passed` | bool | 最近执行是否通过 |

### 2.5 `rule_category`（分类树节点）

前端 6 大分类的持久化，支持动态扩展。

| 字段 | 类型 | 说明 |
|------|------|------|
| `id` | UUID PK | |
| `parent_id` | UUID FK self | 父节点（null=根） |
| `code` | varchar(50) unique | 节点编码，如 `一致性校验规则.跨期` |
| `name` | varchar(100) | 显示名称 |
| `icon` | varchar(10) | 图标 |
| `rule_kind` | enum | 该节点下规则的 `rule_kind`（约束） |
| `sort_order` | int | 排序 |

### 2.6 旧表兼容与历史数据迁移策略

策略 A 不是一次性删除旧表，而是采用"双读兼容、单写收敛、分阶段切换"。这样可以保证现有审核流水线不中断，也避免 `audit_issue.rule_id` 外键立即失效。

#### 2.6.1 兼容期字段调整

| 表 | 调整 | 说明 |
|----|------|------|
| `audit_issue` | 新增 `unified_rule_id` nullable FK → `unified_rule.id` | 新执行链路写入统一规则 ID |
| `audit_issue` | 新增 `rule_version_id` nullable FK → `rule_version.id` | 记录 issue 产生时的规则版本 |
| `audit_issue` | 保留旧 `rule_id` FK → `rule.id` | 兼容历史 issue 与旧页面查询，迁移完成前不删除 |
| `rule` | 保留只读兼容期 | 旧 `Rule` 表数据迁入 `unified_rule` 后，页面不再直接写旧表 |
| `rule_config` | 保留执行兼容期 | DSL 内容迁入 `unified_rule` + 子表/快照后，旧接口逐步下线 |

#### 2.6.2 迁移顺序

1. 阶段一新增统一表族与 `audit_issue` 新字段，不改变现有执行路径。
2. 将 `rule` / `rule_config` / Python 注册规则 / UFA Excel 规则导入 `unified_rule`，生成 `source_fingerprint`。
3. `GET /api/rules` 改为读统一聚合视图；旧 `Rule` / `RuleConfig` 接口保留但标记 deprecated。
4. 新产生的 issue 同时写 `unified_rule_id`、`rule_version_id`；旧 `rule_id` 仅在来源为旧 `Rule` 时回填。
5. 后台脚本按 `rule.code` / `rule_config.rule_code` / UFA `rule_sheet+rule_no` 回填历史 `audit_issue.unified_rule_id`，无法确定版本的历史 issue 标记为 `rule_version_id = null`。
6. 连续一个灰度周期无旧字段依赖后，再评估是否删除旧写接口；不在本方案 14 周内强制删除旧表。

#### 2.6.3 统一规则 ID 映射

| 旧来源 | 映射键 | `unified_rule.source` | `engine_type` |
|--------|--------|-----------------------|---------------|
| `Rule` | `Rule.code` | `db` | `regex` / `dsl`（按表达式类型判定） |
| `RuleConfig` | `RuleConfig.rule_code` | `db` | `dsl` |
| `@register_rule` | 装饰器 codes 或函数名 | `python` | `python_decorator` |
| UFA Excel 勾稽 | `rule_sheet + rule_no + formula_hash` | `excel_import` | `ufa_ast` |
| UFA 提取规则 | `report_type + table_name + column_hash` | `excel_import` | `regex` / `ufa_ast`（按后续执行器能力确定） |

### 2.7 规则发布状态机与审批口径

`enabled` 只表达是否参与执行，不能承担发布流程语义。统一规则引入 `status` 后，规则生命周期如下：

```
draft → active → deprecated → archived
  ↑        │          │
  └────────┴──────────┘（回滚生成新版本，不直接覆盖历史快照）
```

| 状态 | 可编辑 | 可执行 | 前端可见 | 说明 |
|------|--------|--------|----------|------|
| `draft` | 是 | 否（仅 test / dry-run） | 是 | 新建或导入后待验证 |
| `active` | 受限 | 是 | 是 | 生产生效版本 |
| `deprecated` | 否 | 否（历史追溯可读） | 是 | 被新规则替代 |
| `archived` | 否 | 否 | 默认隐藏 | 归档保留审计 |

发布要求：
1. 从 `draft` 发布到 `active` 必须通过语法校验、适用范围校验、至少 1 个测试用例。
2. UFA 勾稽规则发布前必须通过 AST 预编译；批量迁移阶段还必须通过黄金用例差异校验。
3. 分类规则生产启用前必须通过黄金文件名集回归；默认只进入 dry-run，不直接影响 `filename_parser`。
4. 回滚不修改历史 `rule_version.snapshot`，而是以目标快照生成新的递增版本，保证审计链不可变。

---

## 3. 潜在风险评估（按影响程度分级）

### 3.1 风险矩阵

| 编号 | 风险 | 影响 | 概率 | 等级 | 阶段 |
|------|------|------|------|------|------|
| R1 | 勾稽规则落库后，AST 预编译/执行结果与 Excel 源不一致 | 极高 | 中 | 🔴 P0 | 三 |
| R2 | 迁移期间双写（Excel + DB）导致规则漂移 | 高 | 高 | 🔴 P0 | 三 |
| R3 | Python `@register_rule` 规则与 DB 规则重复执行/冲突 | 高 | 中 | 🟠 P1 | 四 |
| R4 | `legacy_engine.py` 拆分时遗漏规则，线上审核漏报 | 高 | 中 | 🟠 P1 | 五 |
| R5 | 大量规则落库后 `list_rules` 查询性能下降 | 中 | 中 | 🟡 P2 | 一 |
| R6 | 版本回滚后内存快照未同步，执行用的是旧版本 | 中 | 中 | 🟡 P2 | 三 |
| R7 | 前端分类树硬编码与 DB `rule_category` 不一致 | 中 | 高 | 🟡 P2 | 一 |
| R8 | 迁移脚本对异常 Excel 格式容错不足，导入失败 | 中 | 中 | 🟡 P2 | 二/三 |
| R9 | UFA `fail_fast=true` 环境下，DB 加载失败导致启动崩溃 | 高 | 低 | 🟠 P1 | 三 |
| R10 | dry-run 执行占用生产 DB 连接，影响在线审核 | 中 | 低 | 🟡 P2 | 四 |
| R11 | 测试用例暴露敏感基金数据 | 中 | 低 | 🟡 P2 | 四 |
| R12 | 迁移期间并发修改规则，版本快照不一致 | 低 | 低 | 🟢 P3 | 三 |
| R13 | `audit_issue.rule_id` 与新 `unified_rule_id` 并存期间追溯口径混乱 | 高 | 中 | 🟠 P1 | 一/四 |
| R14 | 多 worker 环境中部分进程未刷新规则缓存，导致同一规则版本执行结果不一致 | 高 | 中 | 🟠 P1 | 三/四 |
| R15 | `rule_execution_log` 长期累积导致查询与写入变慢 | 中 | 中 | 🟡 P2 | 四/五 |

### 3.2 风险详情

#### 🔴 P0 级风险

**R1：勾稽执行结果不一致**
- 场景：Excel 公式含特殊语法（如跨表引用、条件表达式），DB 落库后 `FormulaParser` 解析行为变化，导致 pass/fail 翻转。
- 影响范围：全部勾稽规则（当期+跨期），直接导致审核结论错误。

**R2：双写规则漂移**
- 场景：阶段三过渡期，业务方仍修改 Excel，DB 同步滞后，执行引擎读 DB 但规则已过时。
- 影响范围：勾稽规则全部，审核结果不可信。

#### 🟠 P1 级风险

**R3：Python 规则与 DB 规则冲突**
- 场景：同一逻辑既存在于 `@register_rule` 装饰器规则，又在 DB 中新建了 DSL 版本，两套引擎都执行，产生重复 issue。

**R4：legacy_engine 拆分遗漏**
- 场景：1520 行代码中含隐式依赖（如全局变量、执行顺序），拆分后部分规则失效，线上漏报。

**R13：新旧 issue 规则引用口径混乱**
- 场景：兼容期内旧 issue 仅有 `rule_id`，新 issue 写入 `unified_rule_id` 与 `rule_version_id`，统计与追溯页面若未统一查询口径，会出现规则命中数不一致。

**R14：多 worker 缓存不一致**
- 场景：生产 4 worker 部署下，仅当前进程执行 `UFARulesManager.reload()`，其他进程仍持有旧 AST 缓存，导致同一时间不同请求使用不同规则版本。

#### 🟡 P2 级风险

**R5：查询性能**
- 场景：四类规则合计可能达数百条，带 JSONB 过滤的分页查询在 PostgreSQL 上可能慢于当前纯 `Rule` 表查询。

**R7：分类树不一致**
- 场景：前端 `ruleCategories` 硬编码数组与 DB `rule_category` 表不同步，导致规则挂载到错误节点。

**R15：执行日志膨胀**
- 场景：阶段四后 production / dry-run / test 都写入 `rule_execution_log`，若没有归档与索引策略，规则统计页面和写入路径会逐步变慢。

---

## 4. 风险预防与应对预案

### 4.1 P0 级应对

#### R1 预防与应对

**预防**：
1. 迁移前建立**黄金用例集**：选取 20+ 份历史报告（覆盖股票型/债券型/货币型/QDII/ETF），记录 Excel 源执行结果作为基线。
2. 落库后用同一用例集跑 DB 版本，生成**差异报告**（公式/状态/数值逐条对比）。
3. 差异为 0 方可进入下一阶段；差异 > 0 时逐条排查，修正 `FormulaParser` 或落库映射。

**应对**：
- 若上线后发现不一致：立即通过 `source` 字段切换回 Excel 源（`UFARulesManager` 保留 fallback 路径），DB 版本降级为只读镜像。
- 回滚开关：`settings.RULE_SOURCE = "excel" | "db"`（环境变量控制，默认 `db`，异常时切 `excel`）。

#### R2 预防与应对

**预防**：
1. 阶段三启动时**冻结 Excel 编辑**，通知业务方所有规则变更通过页面进行。
2. Excel 仅保留为"一次性导入源"，移除 `UFA_RULES_DIR` 热重载的自动触发，改为手动 `POST /rules/import-from-excel`。
3. 导入 API 做**幂等校验**：相同 `rule_no` + `formula` 哈希的规则不重复导入，仅更新元数据。

**应对**：
- 发现漂移：运行 `scripts/sync_excel_to_db.py --dry-run` 对比差异，确认后 `--apply` 同步。
- 审计日志记录每次同步的 rule_no、变更前后值。

### 4.2 P1 级应对

#### R3 预防与应对

**预防**：
1. 统一调度入口 `rule_execution_dispatcher.py` 按 `engine_type` 路由，**同一 `code` 的规则只走一个引擎**。
2. 迁移 Python 规则到 DB 时，原 `@register_rule` 装饰器规则标记 `source=python`，DB 新建规则用不同 `code` 或版本号区分。
3. `rules_engine.py` 调度前做**去重检查**：同 `code` 规则若 DB 已启用，跳过 Python 版本。

**应对**：
- 发现重复 issue：通过 `rule_execution_log` 定位重复执行的规则，在页面禁用其中一条，记录原因。

#### R4 预防与应对

**预防**：
1. 拆分前用 `scripts/rule_coverage.py` 生成当前规则覆盖率报告作为基线。
2. 拆分后对同一报告集重跑，对比 issue 数量与类型，覆盖率不降方可合并。
3. 拆分分批进行，每批 ≤ 5 条规则，单批合并后立即回归测试。

**应对**：
- 发现漏报：从 `legacy_engine.py` git 历史恢复对应规则，重新注册为 `@register_rule`。

#### R9 预防与应对

**预防**：
1. `UFARulesManager` 加载 DB 失败时，catch 异常并 fallback 到内置规则（`builtin_reconciliation_rules()`），仅记 warning。
2. 仅当 `UFA_RULES_FAIL_FAST=true` 且 DB 连接失败时才中止启动；公式解析错误不中止。
3. 启动健康检查端点 `/api/health` 增加 `rules_loaded` 字段。

**应对**：
- 启动失败：临时设 `UFA_RULES_FAIL_FAST=false`，排查 DB 连接或数据问题后重试。

#### R13 预防与应对

**预防**：
1. 阶段一新增 `audit_issue.unified_rule_id` / `rule_version_id` 后，统一所有新查询走兼容 resolver：优先 `unified_rule_id`，缺失时回退旧 `rule_id`。
2. 后台回填脚本按稳定映射键补齐历史 issue 的 `unified_rule_id`。
3. 前端规则详情页的命中统计明确区分"历史未版本化 issue"与"已版本化 issue"。

**应对**：
- 发现统计不一致：以 `audit_issue.id` 为唯一事实源，导出旧/新映射差异表，修复回填脚本后重新执行幂等回填。

#### R14 预防与应对

**预防**：
1. 规则发布/回滚后写入 `ruleset_revision`（全局递增版本号）并通过 Redis pub/sub 广播 reload 事件。
2. 每个 worker 内存快照记录 `ruleset_revision` 与 `loaded_version_ids`。
3. `/api/health` 返回当前 worker 的 `ruleset_revision`、`rules_loaded`、`rules_parse_errors`。
4. 无 Redis 时 fallback 为定时轮询 DB revision（默认 30s），避免永久不一致。

**应对**：
- 发布后若健康检查发现 worker revision 不一致，暂停规则发布入口，触发 `POST /rules/ufa-reload` 或进程滚动重启。

### 4.3 P2 级应对

#### R5 预防与应对

**预防**：
1. `unified_rule` 表对 `category_id`、`rule_kind`、`enabled`、`code` 建复合索引。
2. JSONB 字段（`applicable_fund_types` 等）使用 GIN 索引。
3. 分页查询强制 `LIMIT`，前端默认 50 条/页。

**应对**：
- 查询 > 500ms：检查执行计划，补索引；极端情况引入物化视图缓存分类计数。

#### R6 预防与应对

**预防**：
1. 版本回滚 API 在更新 `current_version_id` 后，同步调用 `UFARulesManager.reload()` 刷新内存快照。
2. 内存快照记录 `loaded_version_ids`，定期校验与 DB `current_version_id` 一致。

**应对**：
- 发现不一致：`POST /rules/ufa-reload` 强制刷新。

#### R7 预防与应对

**预防**：
1. 阶段一将前端 `ruleCategories` 硬编码迁移为从 `GET /api/rule-categories` 动态加载。
2. DB 初始化脚本 `seed.py` 写入 6 大分类树（与当前前端硬编码一致）。
3. 前端启动时拉取分类树，若接口失败则用本地 fallback（保底可用）。

**应对**：
- 不一致：以 DB 为准，前端刷新分类树。

#### R8 / R10 / R11 / R15 应对

- **R8**：导入 API 对每行做 schema 校验，错误行收集到 `parse_errors` 返回前端，不中断整体导入。
- **R10**：dry-run 使用只读副本连接（或独立 Session），设 30s 超时，不影响生产审核。
- **R11**：测试用例输入数据脱敏（基金代码用 `XXXXXX`，金额用 `0`），仅保留结构。
- **R15**：`rule_execution_log` 按月分区或定期归档；保留近 90 天明细，长期统计写入聚合表；索引覆盖 `rule_id + executed_at`、`report_id`、`execution_mode + status`。

### 4.4 P3 级应对

- **R12**：版本快照生成使用行级锁（`SELECT ... FOR UPDATE`），同一规则同时只有一个版本变更事务。

---

## 5. 资源配置与执行时间线

### 5.1 人力资源配置

| 角色 | 人数 | 职责 | 投入阶段 |
|------|------|------|---------|
| 后端架构师 | 1 | 统一表族设计、调度接口、版本管理 | 全程 |
| 后端开发 | 2 | 迁移脚本、规则导入器、引擎改造 | 阶段一-四 |
| 前端开发 | 1 | RulesView 改造、版本管理 UI、测试弹窗 | 阶段一-四 |
| 测试工程师 | 1 | 黄金用例集、回归测试、性能基准 | 阶段二-五 |
| 业务顾问 | 1（兼职） | 规则语义确认、Excel 冻结协调 | 阶段二-三 |

### 5.2 执行时间线（14 周）

```
Week  1  2  3  4  5  6  7  8  9  10 11 12 13 14
      ├──┤                                    阶段一：统一规则基座
         ├─────┤                              阶段二：抽取+分类落库
               ├───────┤                      阶段三：勾稽落库+版本管理
                        ├─────┤               阶段四：执行闭环
                              ├──┤            阶段五：收尾清理
                                  ├──────┤    全量回归+灰度
```

### 5.3 详细排期

| 阶段 | 周次 | 关键任务 | 交付物 | 依赖 |
|------|------|---------|--------|------|
| **一** | W1 | 统一表族 Alembic 迁移 + `rule_category` seed | 迁移脚本、seed 更新 | 无 |
| | W2 | 统一查询 API + 前端分类树动态化 | `rule_registry_service.py`、改造后 `RulesView.vue` | W1 |
| **二** | W3 | 提取规则导入器 + 分类规则提取 | 2 个 importer 脚本 | 阶段一 |
| | W4 | 前端抽取/分类规则编辑 UI | 2 个编辑弹窗组件 | W3 |
| | W5 | 一致性校验脚本 + 黄金用例集基线 | 校验报告、用例集 | W3-4 |
| **三** | W6 | `reconciliation_rule` 落库 + 版本表 | 迁移脚本、版本服务 | 阶段一 |
| | W7 | `UFARulesManager` 改造（DB 优先） | 改造后 manager + 测试 | W6 |
| | W8 | 差异校验（Excel vs DB 执行结果） | 差异报告，差异=0 | W7 |
| | W9 | 前端勾稽规则展示 + 版本管理 UI | 版本历史/回滚界面 | W8 |
| **四** | W10 | 统一调度接口 `rule_execution_dispatcher` | 调度服务 + 单测 | 阶段三 |
| | W11 | 单规则测试 API + dry-run API | 2 个端点 + 测试 | W10 |
| | W12 | 前端测试弹窗接真实引擎 + issue 版本关联 | 改造后弹窗 | W11 |
| **五** | W13 | `legacy_engine.py` 拆分 + 文档更新 | 精简后代码、AGENTS.md 更新 | 阶段四 |
| | W14 | 全量回归 + 灰度切换 + 性能基准 | 回归报告、灰度方案 | W13 |

### 5.4 灰度切换策略

| 批次 | 范围 | 时间窗口 | 回滚条件 |
|------|------|---------|---------|
| 0 | 规则列表只读聚合（不影响执行） | W13 | 查询错误或计数偏差 > 1% |
| 1 | dry-run：按 `rule_kind` 启用 DB 镜像执行 | W14 第 1-2 天 | dry-run 与正式审核偏差 > 5% |
| 2 | 货币型基金 production（规则最少） | W14 第 3-4 天 | 命中率偏差 > 5% |
| 3 | 债券型基金 production | W14 第 5-6 天 | 同上 |
| 4 | 股票型 / QDII / ETF / 全量 | W14 第 7 天起 | 同上 |

灰度开关支持三种粒度，优先使用最小影响面：
- 按 `rule_kind`：`classification` / `extraction` / `comparison` / `reconciliation`。
- 按 `source`：`python` / `db` / `excel_import` / `manual`。
- 按规则 `code` 白名单或黑名单。

灰度期间监控指标：
- 审核任务成功率（不低于基线）
- 平均 issue 数量/报告（偏差 < 5%）
- 规则执行耗时 P95（不高于基线 120%）
- `rule_execution_log` 中 `status=error` 比例（< 1%）

### 5.5 环境与工具

| 资源 | 用途 | 备注 |
|------|------|------|
| 开发环境 | 本地 Docker + uvicorn + Vite | 现有配置 |
| 黄金用例集仓库 | 20+ 份历史报告 + 预期结果 | 存 `backend/tests/fixtures/golden_reports/` |
| 迁移脚本目录 | `backend/scripts/rule_migration/` | 含 import/validate/rollback 三类 |
| 监控 | `rule_execution_log` 聚合查询 | 阶段四后接入 |

---

## 6. 规则解析与执行引擎交互接口

### 6.1 统一调度接口契约

```python
# services/rule_execution_dispatcher.py
class RuleExecutionDispatcher:
    """统一规则执行调度入口"""

    def execute(
        self,
        rule: UnifiedRule,
        context: RuleExecutionContext,
        mode: ExecutionMode = "production",
    ) -> RuleExecutionResult:
        """
        按 rule.engine_type 路由到对应引擎：
        - python_decorator → 加载 engine_ref 指定的模块，调用 rule_fn(ctx)
        - dsl              → 查 RuleConfig，调用 dsl_engine.evaluate_dsl()
        - ufa_ast          → 从 FormulaAstCache 查 AST，调 evaluator
        - regex            → 直接 re.match
        执行后写 rule_execution_log，关联 rule_version_id。
        """
```

### 6.2 执行 DTO 定义

统一调度必须显式定义输入输出，避免 dry-run、单规则测试、正式审核各自拼上下文。

```python
class RuleExecutionContext(BaseModel):
    report_id: str | None = None
    report_type: str | None = None
    fund_code: str | None = None
    fund_type: str | None = None
    period_end: date | None = None
    sections: dict[str, str] = Field(default_factory=dict)
    standardized_data: dict[str, Any] | None = None
    extracted_data: dict[str, Any] | None = None
    sample_input: dict[str, Any] | None = None
    disabled_rule_codes: set[str] = Field(default_factory=set)
    execution_mode: Literal["test", "dry_run", "production"] = "production"
    ruleset_revision: int | None = None


class RuleExecutionResult(BaseModel):
    rule_id: str
    rule_version_id: str | None
    rule_code: str
    status: Literal["pass", "fail", "error", "skipped"]
    issue_candidates: list[IssueCandidate] = Field(default_factory=list)
    matched_locations: list[dict[str, Any]] = Field(default_factory=list)
    error_code: str | None = None
    error_message: str | None = None
    duration_ms: int
    result_hash: str
```

关键约定：
1. `test` 模式允许仅传 `sample_input`；不得写入 `audit_issue`。
2. `dry_run` 模式可读取真实报告数据，但仅写 `rule_execution_log`，不得写入 `audit_issue`。
3. `production` 模式产出的每个 `IssueCandidate` 必须携带 `rule_code`，落库时补齐 `unified_rule_id` 与 `rule_version_id`。
4. `result_hash` 由规则版本、输入摘要、命中结果生成，用于对比 dry-run 与 production 是否一致。

### 6.3 多 worker 缓存刷新协议

UFA AST、分类规则、提取规则都会在进程内形成快照。生产多 worker 下，规则发布必须满足"DB 已提交 + 所有 worker 已感知"。

#### 6.3.1 全局修订号

新增轻量表 `ruleset_revision`：

| 字段 | 类型 | 说明 |
|------|------|------|
| `id` | int PK | 固定为 1 |
| `revision` | bigint | 每次发布/回滚/批量导入后递增 |
| `changed_at` | timestamptz | 最近变更时间 |
| `changed_by` | UUID FK → users | 最近变更人 |
| `change_reason` | text | 变更说明 |

#### 6.3.2 刷新流程

1. 规则发布事务提交 `unified_rule`、子表、`rule_version`。
2. 同一事务递增 `ruleset_revision.revision`。
3. 服务端发布 Redis 消息：`rules.reload {revision}`。
4. 每个 worker 收到消息后加载 DB 当前版本，重建 UFA AST / 分类规则 / 提取规则快照。
5. worker 更新本地 `loaded_revision`；健康检查暴露该值。
6. 发布 API 等待短暂确认窗口（默认 5s），若仍有 worker 未刷新，返回 `202 Accepted` 并标记"异步刷新中"。

#### 6.3.3 降级路径

- Redis 不可用：worker 每 30s 轮询 `ruleset_revision`。
- DB 加载失败：保留旧快照继续服务，健康检查返回 `rules_loaded=false` 与错误摘要。
- `UFA_RULES_FAIL_FAST=true` 仅影响启动；运行期 reload 失败不得清空旧快照。

### 6.4 API 端点清单

| 方法 | 路径 | 说明 |
|------|------|------|
| GET | `/api/rules` | 统一规则列表（支持分类树过滤、真实计数） |
| GET | `/api/rules/{id}` | 规则详情（含子表扩展字段） |
| POST | `/api/rules` | 新建规则 |
| PATCH | `/api/rules/{id}` | 编辑规则（自动生成版本快照） |
| PATCH | `/api/rules/{id}/toggle` | 启停规则 |
| POST | `/api/rules/{id}/test` | 单规则测试（传样例数据） |
| POST | `/api/rules/{id}/dry-run` | 对指定报告 dry-run |
| GET | `/api/rules/{id}/versions` | 版本历史列表 |
| POST | `/api/rules/{id}/versions/{vid}/rollback` | 回滚到指定版本 |
| GET | `/api/rule-categories` | 分类树（动态加载） |
| POST | `/api/rules/import-from-excel` | Excel 导入（幂等） |
| GET | `/api/rules/ufa/status` | UFA 加载状态（保留） |
| POST | `/api/rules/ufa-reload` | 热重载（改为重载 DB） |

路由实现注意：FastAPI 中静态路径必须注册在动态路径前；`/rules/ufa/status`、`/rules/ufa-reload`、`/rules/import-from-excel` 必须位于 `/rules/{id}` 之前，或统一改名为 `/api/ufa-rules/status` 一类不与规则详情冲突的路径。

### 6.5 前端页面分类挂载映射

| 前端分类节点 | `rule_kind` | 数据来源 |
|-------------|-------------|---------|
| 报告分类规则.基金类型识别 | `classification` | `classification_rule` (target=fund_type) |
| 报告分类规则.报告类型识别 | `classification` | `classification_rule` (target=report_type) |
| 字段抽取规则.表格数据 | `extraction` | `extraction_rule` (无 split_col) |
| 字段抽取规则.文本段落 | `extraction` | `extraction_rule` (有 split_col) |
| 数据比对规则.数值容差 | `comparison` | `comparison_rule` (operator=approx) |
| 数据比对规则.字段映射 | `comparison` | `comparison_rule` (mapping_direction 非空) |
| 一致性校验规则.文档内 | `reconciliation` | `reconciliation_rule` (scope=current, 文档内) |
| 一致性校验规则.跨文档 | `reconciliation` | `reconciliation_rule` (scope=current, 跨表) |
| 一致性校验规则.跨期 | `reconciliation` | `reconciliation_rule` (scope=cross) |
| 文字表述规则.* | 复用现有 `Rule` 表 | 按 category 字段过滤 |
| 特殊基金规则.* | 复用 `@register_rule` | `engine_type=python_decorator` |

---

## 7. 附录

### 7.1 迁移脚本清单

| 脚本 | 阶段 | 作用 |
|------|------|------|
| Alembic revision：`create_unified_rule_tables` | 一 | 创建统一表族与 `audit_issue` 兼容字段 |
| `scripts/rule_migration/002_seed_categories.py` | 一 | 初始化分类树 |
| `scripts/rule_migration/003_import_extraction_rules.py` | 二 | Excel 提取规则 → DB |
| `scripts/rule_migration/004_import_classification_rules.py` | 二 | 分类规则 → DB |
| `scripts/rule_migration/005_import_reconciliation_rules.py` | 三 | Excel 勾稽 → DB |
| `scripts/rule_migration/006_migrate_python_rules.py` | 五 | Python 规则元数据 → DB（仅元数据，执行仍走装饰器） |
| `scripts/rule_migration/007_backfill_issue_rule_refs.py` | 四 | 回填历史 `audit_issue.unified_rule_id` |
| `scripts/rule_migration/validate_consistency.py` | 各阶段 | 一致性校验 |
| `scripts/rule_migration/rollback.py` | 应急 | 回滚到指定阶段 |

### 7.2 成功标准检查清单

- [ ] 前端 6 大一级分类及其子节点计数与 DB 实际一致
- [ ] UFA 勾稽规则在页面可见、可编辑
- [ ] 版本回滚后执行结果与历史版本一致
- [ ] 单规则测试调用真实执行引擎
- [ ] dry-run 结果与正式审核一致
- [ ] issue 可追溯到规则版本号
- [ ] 新 issue 写入 `unified_rule_id` 与 `rule_version_id`；历史 issue 已完成可回填部分的幂等回填
- [ ] 多 worker 健康检查中的 `ruleset_revision` 一致
- [ ] `legacy_engine.py` < 200 行或删除
- [ ] 黄金用例集差异 = 0
- [ ] 全量回归测试通过
- [ ] 灰度切换命中率偏差 < 5%

### 7.3 参考文档

- `AGENTS.md` §12 核心架构说明（端到端数据流）
- `AGENTS.md` §10 关键环境变量（`UFA_RULES_DIR` / `UFA_RULES_FAIL_FAST`）
- `backend/app/services/ufa/rules_manager.py`（当前 UFA 加载机制）
- `backend/app/services/ufa/config/reconciliation_rules.py`（Excel 勾稽加载）
- `backend/app/services/ufa/config/extraction_rules.py`（Excel 提取规则加载）
- `backend/app/services/rules/registry.py`（Python 规则注册）
- `backend/app/models/models.py:165`（Rule 表）/ `:445`（RuleConfig 表）
- `frontend/src/views/RulesView.vue`（当前规则页面）

---

> 本方案基于 2026-06-28 代码库扫描，执行中如遇架构变更需同步更新。每阶段完成后更新本文档的里程碑状态。
