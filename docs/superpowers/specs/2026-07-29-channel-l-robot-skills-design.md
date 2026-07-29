# 通道 L 按需复核 + 审文 Skill 编排 — 设计规格

- 日期：2026-07-29
- 状态：已批准
- 范围：通道 L 默认退出自动管线；经审文机器人按需触发；可版本化、可复用的 audit skills；共享 Channel L runtime + HTTP API 供管理端复用

## 1. 背景、问题、目标与非目标

### 1.1 背景

当前审核管线在数值（U/B）与文字（C）通道产出候选问题后，会进入 Stage 4「LLM 并发复核」，即通道 L：

| 位置 | 职责 |
|------|------|
| `backend/app/services/audit_pipeline.py` → `_batch_llm_review` | 并发 ≤5、总超时 300s；对非 UFA 候选调用 LLM 二次确认；`confirmed=False` 则跳过入库 |
| `backend/app/services/robot_service.py` → `call_llm_for_review` | 单条复核 prompt；返回 `{confirmed, reasoning, confidence}` |
| Admin「审核通道」Tab | `system_config.audit_channel_l_enabled` 总闸；与请求体 `llm_review` 组成双闸（见 `docs/superpowers/specs/2026-07-24-audit-channel-toggles-design.md`） |

通道 C（`text_auditor.run_text_audit`）是「发现式」文字审核，落库 `issue_source=ai_audit`。通道 L 今日是「过滤式」二次复核，不单独落库、不改 `issue_source`。

审文机器人（`/api/robot/chat` SSE：`session` / `thinking` / `chunk` / `done`）已能绑定报告、答疑与查数，但**不能**主动发起结构化复核或按技能包发现新问题。

### 1.2 问题

1. **自动 L 成本高、可解释性弱**：全量报告默认跑 L 会放大 LLM 调用与延迟；复核逻辑写死在管线内，无法按业务场景组合提示词与范围。
2. **缺少可治理的「审文技能」**：提示词、过滤/发现模式、作用范围散落在代码中，无法版本化、试跑、发布与回滚。
3. **机器人与管线割裂**：复核能力只挂在 `run_audit_pipeline`，对话侧无法按用户指令触发同一套 runtime。

### 1.3 目标

1. **自动通道 L 默认关闭**：管线默认跳过 L；仅当管理员打开 `audit_channel_l_enabled` **且** 请求 `llm_review=true` 时才自动跑（Approach B，沿用双闸）。
2. **按需通道 L**：审文机器人通过 tool 调用共享 Channel L runtime，对当前报告执行 skill（filter 或 discover）。
3. **Hybrid Skills**：DB 中可执行版本为真相源；Markdown 用于导入/导出与人类文档（Approach C）。
4. **模式声明**：每个 skill 声明 `mode: filter | discover`；机器人按用户指令选择 skill（Approach C）。
5. **RBAC**：`auditor+`（含 `fund_accountant`）可对有权报告触发已发布 skill；`rule_admin+` 可创建/迭代/发布（Approach C）。
6. **架构**：Approach 1 为主——机器人 tool 层 + 共享 runtime；同一套 `/api/channel-l/...` HTTP API 供 Admin/管理 UI 复用（「1 为主、API 给管理端复用」）。

### 1.4 非目标（本规格明确不做）

- 不复活通道 A（DSL / `@register_rule` / `run_rules` 进审核管线）。
- 不在本规格内重做通道 C 的章节遍历或 UFA 公式引擎。
- 不做多租户 skill 市场、跨环境自动同步、skill 的可视化无代码编排器。
- 不做 per-skill 独立 LLM provider 配置（统一走现有 `get_audit_client` / 熔断）。
- 不改变现有机器人 SSE 的 `session` / `thinking` / `chunk` / `done` 语义；仅**增量**事件。
- 不在本规格内交付完整前端管理页像素稿（API 与数据模型须足够让实现与后续 UI 对齐）。

---

## 2. 架构总览

```
┌─────────────────────────────────────────────────────────────────┐
│ 审核管线 run_audit_pipeline                                      │
│  U / B / C 照常                                                  │
│  Stage 4 L：默认跳过                                              │
│    effective = audit_channel_l_enabled AND llm_review            │
│    （L 缺省键视为 false；与 U/B/C 的 fail-open 不同）              │
└──────────────────────────────┬──────────────────────────────────┘
                               │ 仅当双闸全开时
                               ▼
┌─────────────────────────────────────────────────────────────────┐
│ Shared Channel L Runtime（新建服务模块，如 channel_l_runtime）     │
│  · 加载 published skill_version（或 run 指定 version）            │
│  · filter：对候选 issue 批量 call_llm_for_review 族 API           │
│  · discover：按 skill prompt/范围产出新 IssueCandidate            │
│  · 并发/超时/部分结果；UFA 在 filter 下 bypass                     │
│  · 写入 audit_skill_run +（discover）persist issues               │
└───────────────┬─────────────────────────────┬───────────────────┘
                │                             │
                ▼                             ▼
┌───────────────────────────┐   ┌─────────────────────────────────┐
│ Robot tool 层              │   │ HTTP API /api/channel-l/...      │
│  意图 → 选 skill → start   │   │  Admin / 规则管理 UI 直接调用     │
│  SSE 进度事件 + 自然语言总结│   │  同步契约：同一 runtime           │
└───────────────────────────┘   └─────────────────────────────────┘
                │
                ▼
┌─────────────────────────────────────────────────────────────────┐
│ Skill Store                                                      │
│  audit_skill / audit_skill_version / audit_skill_run             │
│  Markdown import/export ↔ version.payload                        │
└─────────────────────────────────────────────────────────────────┘
```

### 2.1 管线默认跳过 L

相对 2026-07-24 通道开关设计的**兼容性修正**（仅针对 L）：

| 通道 | key 缺失时 | 本规格 |
|------|------------|--------|
| U / B / C | fail-open → `true` | **不变** |
| L | 原 fail-open → `true` | **改为缺省 `false`（默认 OFF）** |

双闸公式不变：

```text
effective_llm_review = channel_flags["l"] AND request.llm_review
```

实现要求：

- `_read_channel_flags` 对 `audit_channel_l_enabled`：仅当值明确为 `"true"`（大小写不敏感、去空白）才开启；缺失、`"false"`、空串、其他值一律关闭（**fail-closed**）。
- U/B/C 仍保持「仅 `"false"` 关闭」的 fail-open。
- **读取异常**（DB 不可用等）：U/B/C 仍 fail-open → `true`；**L 仍 fail-closed → `false`**（与默认 OFF 一致），并打 warning。不得因异常把 L 打开。
- Admin UI：加载时对 L 与 U/B/C **分岔**——缺失/非 `"true"` 显示为未勾选；文案写明「通道 L 默认关闭；打开后仍需请求带 `llm_review=true` 才会在自动管线执行」。今日 `AdminView.vue` 对四通道一律 `!== 'false'` 视为开，**实现时必须改 L 分支**，否则 UI 会假显示「已开」。
- 请求体 `llm_review` 默认值（今日 `schemas/report.py` 为 `True`）**本规格不改**；有效执行仍由双闸决定。缺省 L 关时即便 `llm_review=true` 也不跑自动 L。
- 种子/迁移：若库中尚无该 key，可不插入（缺省即关）；若已存在 `"true"`，尊重现网配置，**不强制覆盖**。

机器人触发的按需 L **不依赖** `audit_channel_l_enabled`（该键只管自动管线）。按需 L 的总控见 §5.5（LLM 密钥、并发队列、RBAC）。

### 2.2 机器人 tool 层

在现有对话路由（语义理解 → KG / 数据查询 / 通用回答）之上增加 **tool 编排分支**：

1. 模型或规则路由判定用户意图为「对当前报告做复核 / 按某技能审一遍」。
2. 解析 skill（slug / 名称 / 用户点名的已发布技能）；未指定则按指令匹配 `mode` 与描述，必要时让用户确认。
3. 调用共享 runtime 的 `start_run(...)`，拿到 `run_id`。
4. 经 SSE 推送 `tool_call` → `channel_l_started` → `channel_l_progress`* → `channel_l_done`，再用 `chunk` 做自然语言总结，最后 `done`。

Tool 层**不得**复制 `_batch_llm_review` / discover 循环；只做参数组装、权限校验与事件转发。

### 2.3 共享 Channel L Runtime

单一实现入口（建议模块名 `app/services/channel_l_runtime.py`，本规格不强制文件名），被以下调用方共用：

| 调用方 | 入口形态 |
|--------|----------|
| 审文机器人 | 内部函数 / 同进程 await |
| HTTP `/api/channel-l/runs` | Router → Service |
| 自动管线 Stage 4（双闸开启时） | **本规格交付即迁入**：调用 shared runtime + 内置 published filter skill（`filter-non-ufa-issues`）；不再保留第二条独立 `_batch_llm_review` 业务路径 |

**管线迁移锁定（消歧）**：实现阶段把 `_batch_llm_review` / `_review_single_issue` 的并发、UFA bypass、超时、confirmed 语义抽入 `channel_l_runtime`（filter 路径）。`audit_pipeline` Stage 4 在 `effective_llm_review=true` 时只调 runtime（`trigger=pipeline`）；旧函数可删或薄包装转发，**禁止**管线与 runtime 各维护一套复核循环。行为须与今日测试（`test_h1_h2_fix.py` 等）对齐。

Runtime 职责边界：

- 输入：`report_id`、`skill_version_id`（或 published skill_id）、可选 `issue_ids` / section 范围、`triggered_by`（`robot`\|`api`\|`pipeline`）、`session_id`、进度回调。
- 输出：`run_id`、状态机、过滤决策或新建 issues、进度回调。
- 复用：`call_llm_for_review`（filter；可按 skill 模板覆盖 prompt）与审核模型客户端（discover）；熔断走 `circuit_breaker`。

### 2.4 Skill Store

见 §3。DB 可执行 payload 为真相源；Markdown 是交换格式，不是运行时读取路径。

---

## 3. Skill 数据模型与生命周期

### 3.1 表：`audit_skill`

逻辑主键 UUID；一行代表一个可治理技能（跨版本稳定身份）。

| 字段 | 类型 | 说明 |
|------|------|------|
| `id` | UUID PK | |
| `slug` | String(64) UNIQUE | 机器可读，如 `filter-non-ufa-issues` |
| `name` | String(128) | 展示名 |
| `description` | Text | 给人与路由用的说明 |
| `mode` | String(16) | `filter` \| `discover`（技能级固定；版本不得改 mode，改 mode 须新 skill） |
| `status` | String(16) | `draft` \| `published` \| `archived` |
| `published_version_id` | UUID nullable FK → `audit_skill_version.id` | 当前生产指针 |
| `created_by` / `updated_by` | UUID FK users | |
| `created_at` / `updated_at` | timestamptz | |

约束：`mode` CHECK；`slug` 仅 `[a-z0-9-]+`。

**循环外键**：`audit_skill.published_version_id` ↔ `audit_skill_version.skill_id` 形成环。迁移须先建两表、FK 用 `use_alter=True`（或先建表后 `op.create_foreign_key`），`published_version_id` 可空；发布时再写入指针。

### 3.2 表：`audit_skill_version`

| 字段 | 类型 | 说明 |
|------|------|------|
| `id` | UUID PK | |
| `skill_id` | UUID FK | |
| `version` | Int | 同一 skill 内单调递增，从 1 起 |
| `state` | String(16) | `draft` \| `try` \| `published` \| `superseded` \| `rolled_back` |
| `title` | String(128) | 版本标题 |
| `system_prompt` | Text | 可执行系统提示（真相源） |
| `user_prompt_template` | Text | 用户侧模板，支持占位符见下 |
| `config` | JSONB | 见 3.2.1 |
| `changelog` | Text nullable | |
| `created_by` | UUID | |
| `created_at` | timestamptz | |
| `published_at` | timestamptz nullable | |

唯一约束：`(skill_id, version)`。

**不可变性**：一旦离开 `draft`（进入 `try` 或 `published`），`system_prompt` / `user_prompt_template` / `config` **禁止 UPDATE**；修正必须新建更高 `version`。

#### 3.2.1 `config` JSONB 约定

```json
{
  "scope": {
    "issue_sources_include": ["ai_audit", "data_validator", "rule"],
    "issue_sources_exclude": [],
    "skip_ufa": true,
    "section_ids": null,
    "max_candidates": 200
  },
  "llm": {
    "temperature": 0.1,
    "max_tokens": 2000,
    "per_item_timeout_sec": 30
  },
  "filter": {
    "on_confirmed_false": "skip_persist",
    "on_confirmed_null": "keep_unreviewed"
  },
  "discover": {
    "output_schema": "issue_candidate_v1",
    "max_new_issues": 50
  }
}
```

- `filter` 模式：`on_confirmed_false` 仅作用于 **管线候选未落库** 路径（`skip_persist` = 不入库）。按需对已落库 issue 时忽略该键，一律走 §5.1「只写 run / 可选 suggestion、不改 status」。
- `filter` 模式必须设 `skip_ufa: true`（与今日 `_batch_llm_review` 对 `UFA-` 前缀 bypass 对齐）；runtime 强制执行，即使 config 写 false 也 bypass UFA- 前缀。
- `discover` 模式忽略 `on_confirmed_*`；使用 `discover.*`。

模板占位符（实现须文档化并校验未知占位符）：

| 占位符 | 含义 |
|--------|------|
| `{{issue_title}}` / `{{issue_description}}` / `{{section_text}}` / `{{rule_description}}` | filter 单条 |
| `{{report_meta}}` / `{{section_bundle}}` / `{{existing_issues_summary}}` | discover |

### 3.3 表：`audit_skill_run`

一次执行记录（机器人或 API 触发）。

| 字段 | 类型 | 说明 |
|------|------|------|
| `id` | UUID PK | 即对外 `run_id` |
| `skill_id` / `skill_version_id` | UUID | 执行快照指向不可变版本 |
| `report_id` | UUID FK | |
| `session_id` | String nullable | 机器人会话 |
| `trigger` | String(32) | `robot` \| `api` \| `pipeline` |
| `status` | String(16) | `queued` \| `running` \| `succeeded` \| `partial` \| `failed` \| `cancelled` |
| `progress` | JSONB | `{done, total, message}` |
| `result_summary` | JSONB | 过滤统计 / 新建 issue ids / 错误摘要 |
| `error_message` | Text nullable | |
| `started_at` / `finished_at` | timestamptz nullable | |
| `created_by` | UUID | |
| `created_at` | timestamptz | |

索引：`(report_id, status)`、`(created_at DESC)`、`skill_version_id`。

### 3.4 生命周期

```text
draft ──试跑──▶ try ──发布──▶ published
                  │              │
                  │              ├──迭代──▶ 新 version(draft→…→published)
                  │              │         旧 published → superseded
                  │              └──回滚──▶ 将 published_version_id 指回历史
                  │                        被替换者 → rolled_back / superseded
                  └──废弃 skill → archived（不可再触发；历史 run 只读）
```

规则：

1. **创建**：`rule_admin+` 创建 skill（`status=draft`）+ version 1（`state=draft`）。
2. **试跑（try）**：对指定 `report_id` 跑该 draft/try 版本；结果写入 `audit_skill_run`；discover 试跑默认 **不落库 audit_issue**（除非请求显式 `persist=true` 且角色 `rule_admin+`）。
3. **发布**：将该 version 标 `published`，更新 `audit_skill.published_version_id` 与 `status=published`；上一生产版本 → `superseded`。
4. **迭代**：始终追加新 version；禁止改已发布内容。
5. **回滚**：`published_version_id` 指回仍存在的历史 published/superseded 版本，并记 changelog；不删除历史 run。
6. **触发生产 skill**：仅允许 `audit_skill.status=published` 且指针非空；auditor 不可指定非 published 版本（rule_admin 试跑除外）。

### 3.5 Markdown 导入 / 导出（Hybrid Approach C）

**导出**（published 或指定 version）：

```markdown
---
slug: filter-non-ufa-issues
name: 非 UFA 问题复核
mode: filter
version: 3
---

# 说明
（人类可读 description，可含示例对话）

## System Prompt
...

## User Prompt Template
...

## Config
```json
{ ... }
```
```

**导入**：解析 frontmatter + 分节 → 新建 draft version（或新建 skill）；**从不**在运行时直接读 Markdown 文件。仓库内可保留示例 skill 文档于 `docs/` 或导出目录，仅作交换与评审。

校验失败（缺 mode、JSON 非法、mode 与现有 skill 不一致）→ 400，整单拒绝，不写半成品。

---

## 4. 对话协议与异步执行

### 4.1 机器人工具表

| Tool 名 | 谁可调 | 作用 | 主要参数 |
|---------|--------|------|----------|
| `list_audit_skills` | auditor+ | 列出 published skills（可按 mode 过滤） | `mode?` |
| `start_channel_l_run` | auditor+（报告可读） | 启动按需 L | `skill_id` 或 `slug`，`report_id`，可选 `issue_ids` |
| `get_channel_l_run` | 触发者或 rule_admin+ | 查询 run 状态 | `run_id` |
| `cancel_channel_l_run` | 触发者或 rule_admin+ | 尽力取消 | `run_id` |

内部实现调用与 HTTP 相同的 runtime 服务；工具层做自然语言参数解析与二次确认（高成本 discover 可先 `chunk` 确认再 start）。

### 4.2 SSE 事件（增量，兼容旧客户端）

现有事件保持不变：`session`、`thinking`、`chunk`、`done`。

新增：

| event | data（JSON） | 时机 |
|-------|--------------|------|
| `tool_call` | `{tool, arguments, tool_call_id}` | 决定调用工具时 |
| `channel_l_started` | `{run_id, skill_id, skill_version_id, mode, report_id}` | runtime 接受任务后 |
| `channel_l_progress` | `{run_id, done, total, message}` | 周期性或每 N 条 |
| `channel_l_done` | `{run_id, status, result_summary}` | 终态（含 `partial` / `failed`） |

约定：

- 旧前端可忽略未知 event；新前端用进度 UI，最终仍用 `chunk` 摘要 + `done` 结束流。
- 长任务：SSE 可在 `channel_l_started` 后继续推 progress；若连接中断，客户端用 `run_id` 调轮询 API（§4.3）续看，不要求同一条 SSE 撑满全程。
- `thinking` 仍可用于「正在选择技能」等轻量步骤；**不得**用 thinking 替代 `channel_l_*` 结构化事件。

### 4.3 异步 `run_id` 与管理端轮询

`POST /api/channel-l/runs` **一律**立即返回 `202` + `{run_id, status:"queued"}`（异步统一契约；禁止短任务走同步 `200` 终态，避免机器人与 Admin 两套客户端逻辑）。后台 worker / `asyncio.create_task` 推进状态；客户端靠 SSE 或 `GET /runs/{id}` 观察。

管理端 / 断线续看：

```http
GET /api/channel-l/runs/{run_id}
```

返回 status、progress、result_summary、关联 skill 元数据。列表：

```http
GET /api/channel-l/runs?report_id=&status=&limit=
```

---

## 5. 执行语义

### 5.1 `filter` 模式

- 输入：报告上已有（或管线候选）issues，按 `config.scope` 过滤。
- 对每条非 UFA 候选调用与 `call_llm_for_review` 等价的复核（可用 skill 模板覆盖默认 prompt）。
- **UFA bypass（锁定，与今日 `_batch_llm_review` 一致）**：仅当候选/`AuditIssue` 的 `rule_code`（或等价 `rule_id` 展示码）以 `UFA-` 开头时跳过 LLM、视为保留。**不**因 `issue_source=data_validator` 整类 bypass（通道 B 也用该源，扩大会误跳过）。`config.scope.skip_ufa` 即便为 `false`，runtime 仍强制执行上述 UFA- 前缀 bypass。
- **管线路径**（`trigger=pipeline`，候选尚未落库）：`confirmed=false` → 不入库（与今日一致）；`confirmed=true` → 入库并写 `ai_suggestion`；`confirmed=null`/超时 → 入库并标未复核。
- **按需路径**（`trigger=robot|api`，针对**已落库** issue）：`confirmed=false` → **仅写入 `audit_skill_run.result_summary` 建议项，不改 `audit_issue.status`，不物理删除**；可选追加/更新 `ai_suggestion` 前缀如 `[通道L驳回建议]`。**不得**静默删历史人工已处理单。`confirmed=true`/`null` 同样只更新 run 摘要与可选 suggestion。
- **不**把 filter 结果的 `issue_source` 改成 `ai_audit`；不伪造成通道 C。

### 5.2 `discover` 模式

- 按 skill 范围读取章节/摘要/已有问题摘要，LLM 产出新问题列表。
- 新问题落库时：
  - `issue_source` = **`channel_l`**（规范取值；分析雷达与前端展示需识别该源，文案如「通道 L / 审文技能」）。
  - 禁止使用 `ai_audit`（留给通道 C）。
  - 可选在 `highlight_pos` 或扩展元数据中写入 `skill_id` / `skill_version_id` / `run_id` 便于溯源。
- 与通道 C 去重：同一 `report_id` 下标题+section 近似重复时，runtime 标记 `duplicate_of` 于 result_summary，默认不重复插入（可配置）。

### 5.3 与通道 C 的 `issue_source` 区分

| 来源 | `issue_source` | 说明 |
|------|----------------|------|
| 通道 C 文字审核 | `ai_audit` | 不变 |
| 通道 L discover 技能 | `channel_l` | 本规格规范名 |
| 历史 / 兼容别名 | — | 实现与文档统一用 `channel_l`；**不要**再引入第二套 `ai_audit_skill` 落库值，以免统计分裂。若外部讨论曾用 `ai_audit_skill`，视为同义口语，代码与 DB 只认 `channel_l`。 |
| 通道 U / B | `data_validator` 等 | 不变；filter 不改写 |
| 通道 A 历史 | `rule` | 只读展示；不新写 |

### 5.4 并发与队列

- **每报告最多一个 active L**（`queued`/`running`）：新请求 **拒绝并返回已有 `run_id`（409 Conflict + 现有 run）**，避免双开烧额度（不排队）。
- 全局并发：复用或对齐 `_LLM_REVIEW_CONCURRENCY = 5`；可另设进程级 Channel L 信号量。
- 自动管线 L 与按需 L 共享「每报告单 active」锁，防止管线与机器人互踩。

### 5.5 超时与部分成功

- 总超时默认 300s（与 `_LLM_REVIEW_TIMEOUT_SEC` 对齐），可在 skill `config` 下调低，不可超过系统上限（建议硬顶 300s）。
- 超时：已完成条目生效；未完成标未复核；run `status=partial`；SSE `channel_l_done.status=partial`。
- LLM 密钥缺失 / 熔断打开：run `failed`，明确错误码；机器人 `chunk` 说明原因。
- 按需 L **不**读取 `audit_channel_l_enabled`；若需运维总关按需能力，使用独立配置键 `audit_channel_l_ondemand_enabled`（缺省 `true`）。该键不在 2026-07-24 四开关 UI 内，可后续加到 Admin；本规格要求实现读取该键（缺失=开）。

---

## 6. API 表面草图

前缀建议挂在 `/api` 下（多数派路由风格）。鉴权一律 JWT + `require_role`。

### 6.1 Skill CRUD 与版本

| 方法 | 路径 | 角色 | 说明 |
|------|------|------|------|
| GET | `/api/channel-l/skills` | auditor+ | 列表；auditor 默认仅 `published`；rule_admin+ 可 `?status=` |
| POST | `/api/channel-l/skills` | rule_admin+ | 创建 skill + v1 draft |
| GET | `/api/channel-l/skills/{id}` | auditor+ | 详情；非 published 对 auditor 404 |
| PATCH | `/api/channel-l/skills/{id}` | rule_admin+ | 改 name/description/archive；不改 mode |
| GET | `/api/channel-l/skills/{id}/versions` | rule_admin+ | 版本列表 |
| POST | `/api/channel-l/skills/{id}/versions` | rule_admin+ | 新 draft version |
| GET | `/api/channel-l/skills/{id}/versions/{vid}` | rule_admin+ 或（published 时）auditor+ | 版本详情 |
| POST | `/api/channel-l/skills/{id}/versions/{vid}/publish` | rule_admin+ | 发布 |
| POST | `/api/channel-l/skills/{id}/rollback` | rule_admin+ | body: `target_version_id` |
| POST | `/api/channel-l/skills/import` | rule_admin+ | multipart/文本 Markdown |
| GET | `/api/channel-l/skills/{id}/export` | rule_admin+ | Markdown；`?version_id=` |

### 6.2 Run

| 方法 | 路径 | 角色 | 说明 |
|------|------|------|------|
| POST | `/api/channel-l/runs` | auditor+ | body: `report_id`, `skill_id`\|`slug`, 可选 `issue_ids`, `persist`, `skill_version_id`（仅 rule_admin 试跑） |
| GET | `/api/channel-l/runs/{run_id}` | 触发者或 rule_admin+ 或对该报告有权的 auditor | 状态 |
| GET | `/api/channel-l/runs` | 同上 + 报告范围过滤 | 列表 |
| POST | `/api/channel-l/runs/{run_id}/cancel` | 触发者或 rule_admin+ | 取消 |

报告访问：与现有报告 RBAC / 数据权限一致；无报告读权限则 404（防枚举）。

`POST /runs` 响应示例：

```json
{
  "run_id": "...",
  "status": "queued",
  "skill_id": "...",
  "skill_version_id": "...",
  "mode": "filter",
  "report_id": "..."
}
```

冲突：

```json
{
  "detail": "report already has an active Channel L run",
  "active_run_id": "..."
}
```

状态码 `409`。

### 6.3 与机器人关系

- 机器人**优先**走 tool → runtime（Approach 1）。
- Admin UI **只**调 HTTP API，不嵌入对话协议。
- 禁止管理端与机器人各写一套 prompt 循环。

---

## 7. 错误处理、测试、迁移与兼容、范围外

### 7.1 错误处理

| 场景 | 行为 |
|------|------|
| 无 LLM key | run `failed`；API 503 或 422 明确信息；管线双闸路径保持今日「跳过复核、保留 issue」 |
| 熔断打开 | 同失败；记 metrics |
| skill 未发布 / 已归档 | 400/404 |
| 报告不存在或无权限 | 404 |
| 每报告 active 冲突 | 409 + `active_run_id` |
| 单项 LLM 异常 | 该项未复核，run 可继续；全部失败则 `failed` |
| 总超时 | `partial` |
| Markdown 导入非法 | 400，无部分写入 |
| 试图改不可变 version | 409 |

日志：`run_id`、`skill_version_id`、`report_id`、耗时、成功/失败计数；禁止把完整报告正文打进 info 日志。

### 7.2 测试计划

**后端**

1. `_read_channel_flags`：L 缺省 false；显式 true/false；U/B/C 行为回归。
2. 管线：L 关时 `_batch_llm_review` 收到 false / 或等效跳过；双闸全开时行为与现网一致。
3. Runtime filter：UFA bypass；confirmed false/null；超时 partial。
4. Runtime discover：`issue_source=channel_l`；不写 `ai_audit`；试跑默认不 persist。
5. RBAC：auditor 不能 publish；不能读他人 draft；不能对无权限报告 start。
6. 并发：同 report 第二次 start → 409。
7. Markdown import/export round-trip。
8. 版本不可变：publish 后 PATCH body 被拒。

**前端（实现阶段）**

1. SSE：忽略/处理新事件不破坏 `done`。
2. Admin 通道 L 文案与默认关展示。
3. 问题列表展示 `channel_l` 来源标签。

**回归**：现有 `test_audit_channel_flags.py`、robot SSE、通道 C 落库测试全绿。

### 7.3 迁移与兼容

1. Alembic 新建三表：`audit_skill`、`audit_skill_version`、`audit_skill_run`（禁止改已应用旧迁移）。
2. `issue_source` 列宽：现为 `String(20)`，`channel_l`（9）可容纳；若后续加长名再扩列。
3. 分析雷达（`analytics_metrics.py`）：增加「通道 L」维度，`issue_sources: ["channel_l"]`；旧数据无该源时得分为满分下限策略与现网一致。
4. 通道开关：L 缺省语义变更；文档更新 Admin 说明；**不**自动把现网已设为 true 的配置改掉。
5. 机器人旧客户端：未知 SSE event 可忽略，兼容。
6. 自动管线：默认不再消耗 L；需要自动 L 的环境由管理员显式打开 `audit_channel_l_enabled=true` 且请求 `llm_review=true`。

### 7.4 明确范围外

- 通道 A 任何形式的回归执行。
- Skill 可视化拖拽编排、A/B 实验框架。
- 跨报告批量 skill 调度器（除「每报告单 run」外的队列产品化）。
- 修改 UFA 提取/勾稽语义。
- 前端完整 Skill IDE（本规格只保证 API；简易管理页可另开计划）。

---

## 8. 现有代码锚点（本规格不修改代码，仅引用）

| 锚点 | 路径 | 本设计如何衔接 |
|------|------|----------------|
| 批量 LLM 复核 | `backend/app/services/audit_pipeline.py` → `_batch_llm_review` | 自动 L 默认跳过；双闸开启时**交付即**经 shared runtime + `filter-non-ufa-issues`；旧函数抽入或薄包装，禁止双路径 |
| 通道旗标 | 同文件 `_read_channel_flags`、`effective_llm_review = channel_flags["l"] and llm_review` | L 缺省改为 OFF；双闸公式保留 |
| 单条复核 | `backend/app/services/robot_service.py` → `call_llm_for_review` | filter 模式复用或薄封装 |
| 机器人 SSE | `backend/app/routers/robot.py`；前端 `frontend/src/api/robot.ts` | 保留 session/thinking/chunk/done；增量 tool_call 与 channel_l_* |
| Admin L 开关 | `frontend/src/views/AdminView.vue` + `system_config.audit_channel_l_enabled` | 文案与缺省 OFF 对齐；仍为自动管线总闸 |
| RBAC | `backend/app/core/rbac.py` → `ROLE_HIERARCHY` | auditor=fund_accountant=1；rule_admin=3；按 §1.3 |
| 问题落库 | `result_aggregator.persist_pipeline_issues` | discover 经同一持久化路径并 stamp `issue_source=channel_l` |
| 通道开关设计 | `docs/superpowers/specs/2026-07-24-audit-channel-toggles-design.md` | 本规格修正 L 缺省；U/B/C 不变 |

---

## 9. 默认 Skill 种子（本规格必交付）

实现须在迁移后种子（或 `app.seed` / 专用 seed 脚本）写入并 **publish** 以下两个 skill（slug 固定，便于管线与机器人引用）：

| slug | mode | 用途 |
|------|------|------|
| `filter-non-ufa-issues` | filter | 对齐今日管线非 UFA 二次复核；自动 Stage 4 与「帮我复核这些问题」默认技能 |
| `discover-section-issues` | discover | 按章节/摘要发现新问题；需用户或 rule_admin 显式选择；默认 `max_new_issues=50` |

种子 content：system/user prompt 从现网 `call_llm_for_review` 默认文案迁出（filter）；discover 用保守「只报高置信度、引用原文」模板。同时导出一份 Markdown 样例到 `docs/channel-l/skills/`（仅文档，非运行时读取）。

---

## 10. 实现顺序建议（供后续 implementation plan 拆解）

1. 管线 L 缺省 OFF（`_read_channel_flags` + Admin 文案/加载语义）+ 双闸回归测试（含「读取异常 L 仍关」）。
2. 迁移三表 + ORM + 默认 skill 种子（filter/discover）+ Markdown import/export 纯函数。
3. Shared runtime（filter 对齐现网 bypass/超时；discover 落 `channel_l`）+ runs API（一律 202）+ 每报告单 active。
4. 管线 Stage 4 改为调用 runtime + `filter-non-ufa-issues`；删除或薄包装旧 `_batch_llm_review` 路径。
5. Skill CRUD/版本/发布/回滚 HTTP API + 最小 Admin 技能列表/导入页。
6. 机器人 tool + SSE 新事件 + `RobotChatPanel` 进度；工作台/`issuePresentation` + 雷达识别 `channel_l`。

---

## 11. 自审清单（本规格）

- 无 TBD/TODO 占位；原先「二选一」已锁定：runs 一律 202；filter 已落库不改 status；管线交付即迁 runtime；UFA bypass 仅 `UFA-` 前缀；L 读异常 fail-closed。
- 自动 L 默认关 vs 按需 L 独立总控键，不矛盾。
- Approach 1 为主、HTTP 复用，与「1 为主、API 给管理端复用」一致。
- Hybrid skill、mode、RBAC 与锁定决策一致。
- 明确不写 `ai_audit_skill` 落库值，避免与口语别名冲突。
- 与现码对照：今日 `_read_channel_flags` / AdminView 对 L 仍为 fail-open——本规格要求改为 fail-closed，属**有意破坏性兼容修正**，测试 `test_default_all_enabled` 须改期望（`l=False`）。
- 范围可在一个 implementation plan 内分阶段交付；完整 Skill IDE 仍范围外，最小管理 UI 在范围内。
