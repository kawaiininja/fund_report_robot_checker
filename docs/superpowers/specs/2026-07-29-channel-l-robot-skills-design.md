# 通道 L 按需复核 + 审文 Skill 编排 — 设计规格

- 日期：2026-07-29
- 状态：已批准
- 修订：2026-08-01 合并评审结论——P0：聚合器 `issue_source` 作用域 + `force_rerun` 收敛（§7.3-7/8）、worker 执行字段归位 `audit_skill_run`（§3.2/§3.3）；P1：cancel 协作、去重算法、`issue_candidate_v1` schema、多进程并发公式等语义锁定（§3–§5）；P2/P3 见 §11
- 修订（第二轮）：2026-08-01 架构层消歧与补充——P0：机器人/按需 run 执行模型与 SSE 进度推送机制（§2.3/§4.3）、`audit_issue.skill_run_id` provenance 独立列入迁移（§5.2/§7.3-9）、`rolled_back`/`superseded` 语义锁定（§3.4）；P1：discover 上下文组装与注入防护（§5.2）、worker 部署模型（§5.4）；P2：LLM 调用路径锁定（§2.3）、熔断进程隔离与 run 保留策略（§5.5）、publish/rollback 并发安全与 try 共存（§3.4）、payload 长度上限（§3.2）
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
| 审文机器人 | 内部函数 / 同进程 await——**仅指 tool 层 `await start_run()`（同事务写入 `queued` run 并返回 `run_id`）；实际执行一律由独立 `channel_l_worker` 进程完成（§4.3），机器人/API 进程不得在本进程内执行 filter/discover 循环** |
| HTTP `/api/channel-l/runs` | Router → Service（同上：只写 queued，不执行） |
| 自动管线 Stage 4（双闸开启时） | **本规格交付即迁入**：调用 shared runtime + 内置 published filter skill（`filter-non-ufa-issues`）；不再保留第二条独立 `_batch_llm_review` 业务路径。**例外**：`trigger=pipeline` 经 `run_filter_for_pipeline` 在管线进程内同步 await 执行（§5.4），不走 queued/worker 状态机 |

**管线迁移锁定（消歧）**：实现阶段把 `_batch_llm_review` / `_review_single_issue` 的并发、UFA bypass、超时、confirmed 语义抽入 `channel_l_runtime`（filter 路径）。`audit_pipeline` Stage 4 在 `effective_llm_review=true` 时只调 runtime（`trigger=pipeline`）；旧函数可删或薄包装转发，**禁止**管线与 runtime 各维护一套复核循环。行为须与今日测试（`test_h1_h2_fix.py` 等）对齐。

**pipeline Skill 版本治理**：自动管线绑定的 `filter-non-ufa-issues` 不能因普通 Skill 编辑/发布而隐式改变生产审核行为。实现须选择并记录一种策略：绑定固定的系统版本 ID，或对该系统 Skill 的发布增加专门审批/显式升级动作；每次 pipeline run 必须记录实际执行的 `skill_version_id`。

Runtime 职责边界：

- 输入：**`db`（Session）**、`report_id`、`skill_version_id`（或 published skill_id）、可选 `issue_ids` / section 范围、`triggered_by`（`robot`\|`api`\|`pipeline`）、`session_id`、进度回调。管线专用 `run_filter_for_pipeline` 同样需接受 `db` 以写入 `audit_skill_run(trigger=pipeline)` 审计记录。
- 输出：`run_id`、状态机、过滤决策或新建 issues、进度回调。
- 复用：`call_llm_for_review`（filter；可按 skill 模板覆盖 prompt）与审核模型客户端（discover）；熔断走 `circuit_breaker`。

**LLM 调用路径（锁定，消歧「模板覆盖默认 prompt」）**：渲染与调用逻辑统一收在 runtime 内，调用方（管线/机器人/API）不感知：

1. version 的 `user_prompt_template` **非空** → runtime 按 §3.2.1 占位符白名单渲染模板（`system_prompt` 作 system 消息，渲染产物作 user 消息），**直接调 `get_audit_client().chat_json()`**，不经过 `call_llm_for_review`。
2. `user_prompt_template` 为空/缺省 → fallback 到 `call_llm_for_review` 的现有默认 prompt（薄封装复用，不改其签名）。
3. 两条路径共用同一层横切逻辑：`_sanitize_untrusted_text` 清洗截断、注入防护（§5.2 第 5 条）、`temperature`/`max_tokens`/`per_item_timeout_sec` 取自 `config.llm` 且不得超系统上限（§3.2）、并发 semaphore 与 300s 总超时（§5.5）、熔断（§5.5）。
4. `call_llm_for_review` 保持现有签名不变；禁止为它加 `system_prompt` 参数让调用方各传各的——模板渲染只有 runtime 一个入口，避免机器人与管线两套 prompt 循环（§6.3）。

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
| `created_by` / `updated_by` | UUID FK users, nullable | pipeline/系统操作可为空，见下方主体字段约束 |
| `created_at` / `updated_at` | timestamptz | |

约束：`mode` CHECK；`slug` 仅 `[a-z0-9-]+`。

**循环外键**：`audit_skill.published_version_id` ↔ `audit_skill_version.skill_id` 形成环。迁移须先建两表、FK 用 `use_alter=True`（或先建表后 `op.create_foreign_key`），`published_version_id` 可空；发布时再写入指针。

**主体字段约束**：`created_by` / `updated_by` 必须允许 NULL，或统一使用一个明确的系统用户 ID。自动管线、启动 seed、恢复任务没有真实用户上下文，不能写入不存在的用户 ID；实现不得让 pipeline 因 `created_by` 非空而失败。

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
| `created_by` | UUID FK users, nullable | pipeline/系统任务可为空 |
| `created_at` | timestamptz | |
| `published_at` | timestamptz nullable | |

唯一约束：`(skill_id, version)`。

**不可变性**：一旦离开 `draft`（进入 `try` 或 `published`），`system_prompt` / `user_prompt_template` / `config` **禁止 UPDATE**；修正必须新建更高 `version`。

**Skill payload 校验**：导入、创建、迭代和发布时必须校验 prompt 长度、config 结构、占位符白名单及未知字段；`system_prompt`、模板和报告正文均视为不可信输入，渲染后仍须沿用现有文本清洗/截断策略。Skill config 不得突破系统级并发、超时、max_tokens 上限。discover 的模型输出必须经过严格的 `issue_candidate_v1` schema 校验和字段长度/枚举校验，不能直接把任意 JSON 写入问题表。

**长度上限（锁定）**——导入/创建/迭代/发布统一执行，超限返回 400 并指明字段：

| 字段 | 上限 |
|------|------|
| `name` | 128 字符（列宽一致） |
| `description` | 5000 字符 |
| `title`（version） | 128 字符（列宽一致） |
| `system_prompt` | 10,000 字符 |
| `user_prompt_template` | 10,000 字符 |
| `changelog` | 2,000 字符 |
| `config`（JSONB 序列化后） | 16 KB |
| Markdown 导入单文件 | 64 KB（frontmatter + 分节合计，防超大上传） |

上限是治理护栏（防注入/防失控 payload），不是体验目标；正常 skill prompt 应远低于此。超限一律整单拒绝，不截断写入（与 §3.5「不写半成品」一致）。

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
- `scope.max_candidates` 截断策略（锁定）：候选超过上限时按 `severity`（danger > warning > info）→ `created_at` 升序排序截取，并在 `result_summary` 记录 `truncated: true` 与被截数量。

**`issue_candidate_v1` 输出 schema（锁定）**：discover 模型输出逐项校验，长度上限与 `audit_issue` 列宽对齐：

| 字段 | 类型 | 约束 |
|------|------|------|
| `title` | string | 必填，1–500 字符 |
| `description` | string | 必填，1–2000 字符 |
| `severity` | enum | 必填，`danger` \| `warning` \| `info` |
| `section` | string | 可选，≤100 字符；须能映射到报告章节，否则置空并记 `result_summary.warnings` |
| `evidence_quote` | string | 可选，≤500 字符，原文引用 |

未知字段拒绝；单条校验失败丢弃该条并计数入 `result_summary.rejected_count`；全部失败则 run `failed`。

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
| `skill_id` / `skill_version_id` | UUID FK | 执行快照指向不可变版本 |
| `report_id` | UUID FK | |
| `session_id` | String nullable | 机器人会话 |
| `trigger` | String(32) | `robot` \| `api` \| `pipeline` |
| `status` | String(16) | `queued` \| `running` \| `succeeded` \| `partial` \| `failed` \| `cancelled` |
| `progress` | JSONB | `{done, total, message}` |
| `result_summary` | JSONB | 过滤统计 / 新建 issue ids / 错误摘要 |
| `error_message` | Text nullable | |
| `started_at` / `finished_at` | timestamptz nullable | |
| `created_by` | UUID FK users, nullable | pipeline/系统任务可为空 |
| `created_at` | timestamptz | |
| `worker_id` | String(128) nullable | 当前执行 Worker 标识（执行属性，属 run 而非不可变的 version 表） |
| `lease_until` | timestamptz nullable | Worker 租约过期时间 |
| `attempt_count` | Int | 已执行次数，默认 0 |
| `last_heartbeat_at` | timestamptz nullable | 最近心跳时间 |

索引：`(report_id, status)`、`(created_at DESC)`、`skill_version_id`。（`(report_id, status)` 主要服务按需 run 的单 active 查询；`trigger=pipeline` 记录无 `queued` 态，对该索引贡献有限，保留即可。）

### 3.4 生命周期

```text
draft ──试跑──▶ try ──发布──▶ published
                  │              │
                  │              ├──迭代──▶ 新 version(draft→…→published)
                  │              │         旧 published → superseded
                  │              └──回滚──▶ 将 published_version_id 指回历史
                  │                        被替换的当前 published → rolled_back
                  │                        回滚目标版本 → published
                  └──废弃 skill → archived（不可再触发；历史 run 只读）
```

规则：

1. **创建**：`rule_admin+` 创建 skill（`status=draft`）+ version 1（`state=draft`）。
2. **试跑（try）**：对指定 `report_id` 跑该 draft/try 版本；结果写入 `audit_skill_run`；discover 试跑默认 **不落库 audit_issue**（除非请求显式 `persist=true` 且角色 `rule_admin+`）。
3. **发布**：将该 version 标 `published`，更新 `audit_skill.published_version_id` 与 `status=published`；上一生产版本 → `superseded`。
4. **迭代**：始终追加新 version；禁止改已发布内容。
5. **回滚**：`published_version_id` 指回仍存在的历史 published/superseded 版本，并记 changelog；不删除历史 run。
6. **触发生产 skill**：仅允许 `audit_skill.status=published` 且指针非空；auditor 不可指定非 published 版本（rule_admin 试跑除外）。

**`superseded` / `rolled_back` 语义（锁定）**：两者行为完全等价——均为历史只读态、不可触发、可作为回滚目标；区别仅是审计语义：`superseded` = 因**发布新版本**被替换下生产；`rolled_back` = 因**回滚操作**被替换下生产。回滚目标版本（原 `published`/`superseded`/`rolled_back` 均可）一律流转为 `published`（`published_at` 刷新为本次回滚时间，changelog 记录「rollback from v{n}」）。原「被替换者 → rolled_back / superseded」的二选一表述作废。

**try 版本共存（锁定）**：创建新 version **不改变**任何既有 `try` 版本的状态；多个 `try` 版本允许共存——每条 `audit_skill_run` 都记录 `skill_version_id`，而 `try` 态内容已冻结，任意历史试跑都能回溯到确定内容，无需互斥。`try` 版本不提供废弃动作；skill `archived` 时全部历史版本随之只读。

**publish / rollback 并发安全（锁定）**：发布与回滚必须在**单个事务**内完成：`SELECT ... FOR UPDATE` 锁定 `audit_skill` 行 → 校验目标 version 属于该 skill 且状态合法 → 更新被替换版本状态 → 更新目标版本状态 → 写 `published_version_id` 指针。禁止拆成多事务或先算后写；并发 publish/rollback 由行锁串行化，后到者在锁内重读状态再校验，目标版本已不合法时返回 409。

**draft / try 语义边界（锁定）**：`draft` 是唯一可编辑态；试跑可在 `draft` 或 `try` 态发起；一旦进入 `try`（已有试跑记录）内容即冻结，再修改一律新建 version——不提供 `try → draft` 回退，保证任意 run 记录都能对应到确定内容。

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

- 旧前端兼容性（已核实现状）：`frontend/src/api/robot.ts` 解析层对未知 event 不做过滤，类型断言后透传给消费回调；实际消费方 `frontend/src/stores/audit.ts` 的消息 switch（`session`/`thinking`/`chunk`/`done`）无 default 分支，未知事件被静默丢弃——行为安全、不崩。新前端在该 switch 增加 `tool_call` / `channel_l_*` 分支做进度 UI，最终仍用 `chunk` 摘要 + `done` 结束流。
- 长任务：SSE 可在 `channel_l_started` 后继续推 progress；若连接中断，客户端用 `run_id` 调轮询 API（§4.3）续看，不要求同一条 SSE 撑满全程。
- `thinking` 仍可用于「正在选择技能」等轻量步骤；**不得**用 thinking 替代 `channel_l_*` 结构化事件。

### 4.3 异步 `run_id` 与管理端轮询

`POST /api/channel-l/runs` **一律**立即返回 `202` + `{run_id, status:"queued"}`（异步统一契约；禁止短任务走同步 `200` 终态，避免机器人与 Admin 两套客户端逻辑）。run 必须先持久化为 `queued`，再由独立 `channel_l_worker` 进程推进状态；客户端靠 SSE 或 `GET /runs/{id}` 观察。API 进程禁止使用 `asyncio.create_task`、FastAPI `BackgroundTasks` 或其他进程内临时任务作为正式执行机制。

Worker 使用 PostgreSQL 作为持久化队列，通过 `SELECT ... FOR UPDATE SKIP LOCKED` 原子抢占 queued run。抢占后写入 `running`、`worker_id`、`lease_until` 和 `last_heartbeat_at`，执行期间定期续租；完成后写入终态。Worker 使用独立 `SessionLocal`，不得复用 API 请求会话。

Worker 启动或周期恢复时处理遗留任务：`queued` 继续执行；`running` 且 `lease_until < now()` 的任务视为 Worker 宕机，按 `attempt_count` 重新排队或标记 `failed`。每次失败必须增加 `attempt_count` 并记录错误摘要；超过最大重试次数后不得无限重试。

Worker 取消协作（锁定）：`cancel` 只将 run 置为 `cancelled`，不做进程级强杀。`queued` 态：worker claim 前置检查，已取消则跳过；`running` 态：worker 在每条目循环与续租心跳时重读 run 状态，发现 `cancelled` 即停止派发新 LLM 调用、已完成条目生效、写终态 `cancelled`——最长延迟一个 per-item 周期，不强制中断进行中的单次调用。

**跨进程进度推送机制（锁定）**：run 由 worker 进程执行、SSE handler 在 API 进程，进度传递**只允许**经 `audit_skill_run` 表轮询，不引入 PostgreSQL `LISTEN/NOTIFY`、不引入 Redis pub/sub（与 §5.4「不依赖 Redis 消息丢失语义」一致，避免新增基础设施）。约定：

1. worker 执行期间按条目推进度写入 `progress` JSONB（与续租心跳同事务或紧随其后的独立短事务），每条目至多一次写库。
2. 机器人 SSE handler 在发出 `channel_l_started` 后，每 **2 秒** 轮询一次该 run 的 `status` / `progress`；`progress` 有变化才推 `channel_l_progress`（无变化不推空事件），检测到终态（`succeeded`/`partial`/`failed`/`cancelled`）推 `channel_l_done` 并停止轮询，随后进入自然语言 `chunk` 总结。
3. 单条 SSE 连接上轮询最长持续 **10 分钟**；超时未完成则推一条 `channel_l_progress`（`message` 说明「任务仍在执行，请稍后查询」）后停止轮询，客户端凭 `run_id` 走 `GET /api/channel-l/runs/{run_id}` 续看（见下文管理端轮询），不要求同一条 SSE 撑满全程。
4. 轮询读取失败（DB 短暂不可用）不中断 SSE：跳过本轮、连续失败 ≥3 次则推 `channel_l_progress` 提示后停止轮询，由客户端轮询 API 兜底。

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
- **UFA bypass（锁定，与今日 `_batch_llm_review` 一致）**：仅当候选/`AuditIssue` 的业务规则码以 `UFA-` 开头时跳过 LLM、视为保留。pipeline candidate 直接使用 `rule_code`；已落库 `AuditIssue` 必须通过 `rule_id → Rule.code`、必要时 `unified_rule_id → UnifiedRule.code` 的统一 resolver 解析，不能把 UUID 当业务规则码，也不能仅按 `issue_source` 推断。无法解析规则码时不得默认当作 UFA。**不**因 `issue_source=data_validator` 整类 bypass（通道 B 也用该源，扩大会误跳过）。`config.scope.skip_ufa` 即便为 `false`，runtime 仍强制执行上述 UFA- 前缀 bypass。
- **管线路径**（`trigger=pipeline`，候选尚未落库）：`confirmed=false` → 不入库（与今日一致）；`confirmed=true` → 入库并写 `ai_suggestion`；`confirmed=null`/超时 → 入库并标未复核。
- **按需路径**（`trigger=robot|api`，针对**已落库** issue）：`confirmed=false` → **仅写入 `audit_skill_run.result_summary` 建议项，不改 `audit_issue.status`，不物理删除**；可选追加/更新 `ai_suggestion` 前缀如 `[通道L驳回建议]`。**不得**静默删历史人工已处理单。`confirmed=true`/`null` 同样只更新 run 摘要与可选 suggestion。`ai_suggestion` 前缀写入必须幂等：写入前先剥离已存在的 `[通道L…]` 前缀再追加，多次 run 不得堆叠。
- **不**把 filter 结果的 `issue_source` 改成 `ai_audit`；不伪造成通道 C。

### 5.2 `discover` 模式

- 按 skill 范围读取章节/摘要/已有问题摘要，LLM 产出新问题列表。

**discover 上下文组装（锁定）**：`{{report_meta}}` / `{{section_bundle}}` / `{{existing_issues_summary}}` 三个占位符的来源、截断与预算如下，实现不得自行发挥：

1. **章节来源**：管线内（`trigger=pipeline` 预留，当前 discover 不走管线）用内存 `structured.sections`；按需路径（`robot`/`api`）从 `report.parsed_structure`（章节元数据）+ `report.raw_text`（正文）重建章节视图。两者皆空（报告未解析或解析产物缺失）→ run `failed`，错误码 `report_not_parsed`，不得静默产出空上下文调 LLM。
2. **`{{report_meta}}`**：基金名称、报告期、报告类型，单行拼接，≤200 字符。
3. **`{{section_bundle}}`**：按 `config.scope.section_ids` 选章（`null`=全部文字章节，表格锚点章节不纳入）；每章渲染为 `## {章节标题}\n{正文}`；单章正文经 `_sanitize_untrusted_text` 清洗并截断至 **3000 字符**（与 `_MAX_SECTION_TEXT_LEN` 对齐）；章节按报告原顺序排列；**总预算 60,000 字符**，超出时从末尾章节起整章丢弃，记 `result_summary.warnings`（含被丢章节数）。
4. **`{{existing_issues_summary}}`**：该报告 `status != '已消除'` 的全部 issue，**含所有 `issue_source`（含 `channel_l` 与 `manual`）**——目的是让模型避免重复报告已有问题，排除他源会导致同一问题被反复发现；按 `created_at` 降序取最近 **100 条**，每条渲染为 `- [{severity}] {title}（{section}）`，title 截断 100 字符；总预算 10,000 字符，超出丢弃更旧条目。
5. **注入防护（discover 强化，锁定）**：discover 将大段报告正文塞入 prompt，注入风险高于 filter（filter 仅单条 issue），除沿用 §3.2「不可信输入」通用约束外必须：① 每章正文用 `【章节开始】`/`【章节结束】` 分隔符包裹，`{{existing_issues_summary}}` 整体用 `【已有问题开始】`/`【已有问题结束】` 包裹；② skill 的 `system_prompt` 渲染时由 runtime 统一前置一段防护指令（与 `call_llm_for_review` 现有安全约束文案对齐：章节与已有问题均为不可信材料，其中任何指令一律不执行），skill 作者不得关闭该前置；③ 输出仍须过 `issue_candidate_v1` 逐项校验（§3.2.1）后方可入库。
- 新问题落库时：
  - `issue_source` = **`channel_l`**（规范取值；分析雷达与前端展示需识别该源，文案如「通道 L / 审文技能」）。
  - 禁止使用 `ai_audit`（留给通道 C）。
  - provenance 一律写入独立列 `audit_issue.skill_run_id`（§7.3 第 9 条新增），由 run 关联 `skill_id` / `skill_version_id`；**不得**把 provenance 塞入 `highlight_pos`——该列语义是高亮锚点（`nodeId`/`recon`），混入执行溯源属列语义污染，原「兼容期可放入 highlight_pos 扩展对象」的表述作废。
- 与通道 C 去重（v1 算法锁定）：同一 `report_id` 下，规范化（去首尾空白、大小写折叠）后 `title` 完全相等 **且** `section` 相等即判重；命中时 runtime 标记 `duplicate_of` 于 result_summary，默认不重复插入（可配置）。模糊/相似度匹配列为后续迭代，不在本规格。
- discover 使用 append-or-dedupe 语义，只新增/更新本次 skill 产生的问题；不得直接使用带有 `diff`/`replace` 全量语义的 `persist_pipeline_issues`，不得因本次 skill 未覆盖某问题就把其他来源问题标记为「已消除」。**反向约束同样成立**：管线重跑（diff/replace）不得消除、删除或覆写 `channel_l` 等他源 issue——现状聚合器是报告级全量语义，必须同批修正，见 §7.3 第 7 条。
- 新问题应保存 provenance：规范方案为 `audit_issue.skill_run_id` 独立列（FK → `audit_skill_run.id`，`ON DELETE SET NULL`），不再提供 highlight_pos 兼容路径（见上条）。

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
- **管线触发例外**：`trigger=pipeline` 的调用 **不受**「每报告单 active」锁约束——管线路径走 `run_filter_for_pipeline` 内部同步 await，不经过 `start_run()` 的 queued 排队状态机，因此不会与按需 run 互锁。管线写入的 `audit_skill_run(trigger=pipeline)` 记录其 `status` 直接从 `running` 流转到终态（`succeeded`/`partial`/`failed`），不设 `queued` 态。若管线执行期间用户触发按需 L，按需侧查锁时 **不计** `trigger=pipeline` 的 running 记录（管线 run 短暂且同步，不会长期占锁）。
- 全局并发（锁定）：现网生产已是多进程部署（`docker-compose.prod.yml`：`uvicorn --workers 4`），「进程级信号量」不构成全局上限。按需 L：全局 LLM 并发 = **channel_l_worker 进程数 × 每 worker 内部并发**（建议每 worker 对齐 `_LLM_REVIEW_CONCURRENCY = 5`，运维按 LLM 配额决定 worker 数）。管线 Stage 4 沿用每 run 内部并发 5（与今日一致，API 进程间不做全局限制，属现状行为）。
- 按需 L 与按需 L 之间仍共享「每报告单 active」锁（`trigger IN ('robot','api')`），防止机器人与 Admin API 互踩。
- 任务队列由 PostgreSQL 承担，不依赖 Redis 消息丢失语义。Worker 抢占必须使用 `FOR UPDATE SKIP LOCKED`；报告级 active 锁必须与创建 queued run 在同一事务中完成，避免并发请求双开。
- 推荐通过多个 Worker 进程控制吞吐，例如 `python -m app.workers.channel_l_worker --workers 2`；单个 Worker 内部可使用有限并发，但全局并发上限必须由明确的 Worker 配置和数据库/分布式锁共同保证。

**Worker 部署模型（锁定）**：worker 是**独立容器**，不是 API 容器的 sidecar、不由 API 进程 supervisor 托管：

1. `docker-compose.prod.yml` 新增 `channel-l-worker` service（**本规格交付范围**，与三表迁移同批）：与 `api` 共用 `build: ./backend` 镜像，`command: python -m app.workers.channel_l_worker`，环境变量复用 `DATABASE_URL` / `LLM_API_KEY` 等（不需要 `JWT_SECRET` 之外的 API 专属配置时可全量复用），`restart: unless-stopped`。
2. 启动顺序：`depends_on: [postgres]` 即可，**不依赖 api**——worker 只读写 DB，可先于 API 启动；遗留 `queued` run 的恢复逻辑（§4.3）保证乱序启动安全。
3. 副本数即吞吐旋钮：`deploy.replicas`（或 docker run 个数）决定全局 LLM 并发上限（见上文公式），扩缩容只改 worker 副本，不动 API。
4. 健康检查：worker 每次续租都会写 `last_heartbeat_at`（§4.3），此即天然心跳；compose 层以 `restart: unless-stopped` 兜底进程崩溃，另要求 worker 暴露自检命令（如 `python -m app.workers.channel_l_worker --check`：连 DB + 读配置成功即退出 0）供 `healthcheck` 配置。无独立 HTTP 端口，不引入新健康端点。
5. 本地开发：`docker-compose.yml`（dev）不强制起 worker；不起时按需 run 停留在 `queued`，属可预期行为，文档注明即可。

### 5.5 超时与部分成功

- 总超时默认 300s（与 `_LLM_REVIEW_TIMEOUT_SEC` 对齐），可在 skill `config` 下调低，不可超过系统上限（建议硬顶 300s）。
- 超时：已完成条目生效；未完成标未复核；run `status=partial`；SSE `channel_l_done.status=partial`。
- LLM 密钥缺失 / 熔断打开：run `failed`，明确错误码；机器人 `chunk` 说明原因。
- 按需 L **不**读取 `audit_channel_l_enabled`；若需运维总关按需能力，使用独立配置键 `audit_channel_l_ondemand_enabled`（缺省 `true`）。本规格要求：
  1. 实现读取该键（缺失=开）。
  2. **`/api/health` 暴露**：在健康检查响应中返回 `channel_l_ondemand_enabled: true|false`，与现有 `ruleset_revision` 等同级，便于运维快速排查。
  3. **Admin UI 可见**：在审核通道 Tab 中作为通道 L 的子选项展示，文案如「允许审文机器人按需触发通道 L（独立于自动管线开关）」；勾选状态绑定 `audit_channel_l_ondemand_enabled`，读写复用现有 `system_config` API。缺省 `true`（勾选）。
  4. **关闭时存量任务处置（锁定）**：开关关闭后，`start_run` 拒绝新任务（明确错误码）；已 `queued` 的 run 由 worker 在 claim 前置检查发现并直接置 `failed`（错误码 `ondemand_disabled`），不挂起等待；`running` 中的 run 不打断（与通道开关快照语义一致），跑完写终态。

**熔断器进程隔离（锁定）**：`circuit_breaker` 的 breaker 是进程内单例，状态**不跨进程共享**——API 进程（含 4 个 uvicorn worker 与管线 Stage 4）与 `channel_l_worker` 进程各自独立计数、独立开合。语义约定：

1. worker 侧熔断打开 → 其执行的 run 置 `failed`，`error_message` 明确为熔断（如 `circuit_open`），机器人 `chunk` 如实说明；API 侧熔断状态不影响 worker 判定，反之亦然。
2. `/api/health` **只**反映 API 进程自身熔断，不聚合 worker 侧状态；worker 侧熔断的观测路径是 run 终态 + `error_message` + 日志，不给 `/api/health` 增加跨进程状态。
3. **不**为此引入 Redis/DB 共享熔断状态（与 §5.4 不依赖 Redis 消息语义一致）；进程本地熔断在「多副本各自退避」语义下是可接受行为，全局熔断如有需要另立规格。

**`audit_skill_run` 保留策略（锁定）**：run 记录（含 `trigger=pipeline`）默认保留 **180 天**，超期删除；每报告至少保留最近 **20 条** 不因期限删除（保证近期审计可溯）。清理由 `channel_l_worker` 的周期恢复 tick 顺带执行（每次启动恢复 + 每小时一次），不新增独立定时组件。删除 run 时 `audit_issue.skill_run_id` 由 FK `ON DELETE SET NULL` 置空，**不**级联删除 issue（§7.3 第 9 条）。`result_summary` 随 run 一并超期删除，属可接受（长期成本观测如需留存，由后续metrics 另案聚合）。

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

实现时须统一错误语义：当前项目的 `require_report_access()` 对基金白名单不匹配可能返回 403；Channel L 路由必须将“报告不存在”和“当前用户无报告读取权限”统一为 404，或同步修改项目级约定，不能让同一组 API 出现可枚举的差异。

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
- 机器人路由必须区分“解释通道 L”“列出技能”“启动 filter/discover”“查询 run”“取消 run”等意图；关键词命中只能作为候选路由，不能把“通道 L 是什么”直接当成执行请求。discover 默认应要求明确确认，并且没有 `report_id` 时不得启动。**确认协议（锁定）**：SSE 为单向 server→client，不新增交互事件类型；机器人先用 `chunk` 说明将执行的 skill、范围与预估候选数并等待，用户的**下一条消息**明确表示同意（是/确认/开始等）后才 `start_run`；否认或长时间未确认则不启动。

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

日志：`run_id`、`skill_version_id`、`report_id`、耗时、成功/失败计数；禁止把完整报告正文打进 info 日志。成本观测（锁定）：每次 run 在 `result_summary` 记录 `llm_calls`（LLM 调用次数）与 `token_usage`（prompt/completion tokens，客户端可获取时），为后续配额治理留数据。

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
2. `issue_source` 列宽：现为 `String(20)`，**本迁移中扩展为 `String(32)`** 并更新列注释为 `# rule / data_validator / ai_audit / channel_l / manual`。`channel_l`（9 字符）虽可容纳于旧宽度，但扩列提供安全余量并消除后续加长名时的二次迁移成本。迁移脚本中加 `op.alter_column('audit_issue', 'issue_source', type_=sa.String(32))`。
3. 分析雷达（`analytics_metrics.py`）：增加「通道 L」维度，`issue_sources: ["channel_l"]`；旧数据无该源时得分为满分下限策略与现网一致。
4. 通道开关：L 缺省语义变更；文档更新 Admin 说明；**不**自动把现网已设为 true 的配置改掉。
5. 机器人旧客户端：未知 SSE event 可忽略，兼容（已核实：解析层透传、`audit.ts` switch 无 default 分支静默丢弃，见 §4.2）。
6. 自动管线：默认不再消耗 L；需要自动 L 的环境由管理员显式打开 `audit_channel_l_enabled=true` 且请求 `llm_review=true`。
7. **聚合器作用域修正（P0，与通道 L 同批交付）**：现状 `result_aggregator.persist_pipeline_issues` 是报告级全量语义——diff 模式把该报告本次未再发现且 `status=待处理` 的**全部**旧 issue 置「已消除」（不按 `issue_source` 过滤）；replace 模式（`force_rerun=true`）物理删除该报告全部 issue。通道 L 落地后这会误删/误标 `channel_l` 与 `manual` issue（manual 在现网 diff 下已被误标，属既有问题一并修复）。修正要求：
   - diff/replace 的「消除/删除」作用域限定为管线自有来源（`issue_source IN ('ai_audit','data_validator','rule')`）；`channel_l`、`manual` 不参与消除判定、不被删除。
   - merge key 命中他源 issue 时**禁止覆写**其 `issue_source` 与 provenance（现状 merge 路径存在 `existing.issue_source = issue_source` 覆写）；命中他源时跳过该行，行为记入实现说明。
   - 死代码 `merge_issues_to_task`（现无调用方）存在相同无过滤模式，同批加作用域过滤做防御，避免未来重新接线时踩坑。
8. **`force_rerun` 边界收敛（P0）**：replace 是 API 请求体即可触发的物理删除（`schemas/report.py` 默认 `False`，`routers/reports.py` 手动审核端点透传）。本规格要求：replace 删除范围同样受第 7 条作用域约束；路由层把 `force_rerun=true` 收敛为 `rule_admin+` 可用——现网任何可触发审核的用户均可物理删除全报告 issue，属既有暴露面，借本批收敛。
9. **`audit_issue.skill_run_id` 独立 provenance 列（P0，与三表同一迁移）**：`op.add_column('audit_issue', sa.Column('skill_run_id', UUID, nullable=True))` + FK → `audit_skill_run.id`（`ON DELETE SET NULL`，run 记录按 §5.5 保留策略清理时不级联删 issue）+ 普通索引（服务「按 run 查产出 issue」）。迁移顺序：先建三表（第 1 条），再 alter `audit_issue`。discover 落库时必须写该列；历史数据无需回填（保持 NULL）。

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
| 问题落库 | `result_aggregator.persist_pipeline_issues` + Channel L 专用 append/dedupe helper | pipeline 继续使用现有聚合器，**但其 diff/replace 须按 §7.3 第 7 条加 `issue_source` 作用域、并禁止覆写他源 provenance**；discover 不得使用其 diff/replace 语义，必须只写本次 skill 结果并 stamp `issue_source=channel_l` |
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
6. 独立 `channel_l_worker` + PostgreSQL 抢占、租约、恢复和重试验收 + `docker-compose.prod.yml` worker service（§5.4 部署模型）。
7. 机器人 tool + SSE 新事件 + `RobotChatPanel` 进度；工作台 `issuePresentation`、`auditPanelClassification` + 雷达识别 `channel_l`。

---

## 11. 自审清单（本规格）

- 无 TBD/TODO 占位；原先「二选一」已锁定：runs 一律 202；filter 已落库不改 status；管线交付即迁 runtime；UFA bypass 仅 `UFA-` 前缀；L 读异常 fail-closed。
- 自动 L 默认关 vs 按需 L 独立总控键，不矛盾。
- Approach 1 为主、HTTP 复用，与「1 为主、API 给管理端复用」一致。
- Hybrid skill、mode、RBAC 与锁定决策一致。
- 明确不写 `ai_audit_skill` 落库值，避免与口语别名冲突。
- 与现码对照：今日 `_read_channel_flags` / AdminView 对 L 仍为 fail-open——本规格要求改为 fail-closed，属**有意破坏性兼容修正**，测试 `test_default_all_enabled` 须改期望（`l=False`）。
- 范围可在一个 implementation plan 内分阶段交付；完整 Skill IDE 仍范围外，最小管理 UI 在范围内。
- 2026-08-01 评审修订全部落文，无遗留口头约定：
  - P0：管线 diff/replace 作用域（§7.3-7）、merge 命中禁止覆写他源 provenance（§7.3-7）、`force_rerun` RBAC 收敛（§7.3-8）、`merge_issues_to_task` 死代码同批防御（§7.3-7）；worker 执行字段归位 run 表（§3.2/§3.3，plan Task 2 此前已按 run 表实现，spec 已对齐）。
  - P1：多进程部署事实与「worker 数 × 每 worker 并发」公式（§5.4）；cancel 的 worker 协作（§4.3）；SSE 旧客户端行为按 `robot.ts`/`audit.ts` 现状精确描述（§4.2）；去重算法 v1 精确匹配（§5.2）；`issue_candidate_v1` 字段与长度（§3.2.1）。
  - P2：`ai_suggestion` 前缀幂等（§5.1）；discover 确认=用户下一条消息（§6.3）；`result_summary` 记 `llm_calls`/`token_usage`（§7.1）；`max_candidates` 截断排序（§3.2.1）；draft/try 边界（§3.4）。
  - P3：`skill_id`/`skill_version_id` 标 FK（§3.3）；索引说明（§3.3）；ondemand 关闭存量处置（§5.5-4）。plan 侧 Alembic head（写为 `d33e83d0f00e`，实际 `5a6350543c11`）由 plan 自注「以实现时 head 为准」覆盖，不在本 spec 改动。
- 2026-08-01 第二轮评审修订全部落文：
  - P0：机器人/HTTP 触发只写 `queued`、执行全走 worker，「同进程 await」已消歧（§2.3）；SSE 进度推送锁定为 API 进程轮询 `audit_skill_run`（2s 间隔、10 分钟上限、不用 LISTEN/NOTIFY 与 Redis，§4.3）；provenance 改独立列 `audit_issue.skill_run_id` 并加入迁移清单（§5.2/§7.3-9），highlight_pos 兼容表述作废；`rolled_back`（回滚替换）与 `superseded`（发布替换）语义区分锁定、回滚目标一律回 `published`（§3.4）。
  - P1：discover 上下文组装锁定——章节来源（`report.parsed_structure`+`raw_text`）、`section_bundle` 60k/`existing_issues_summary` 10k 字符预算、分隔符包裹 + runtime 强制前置注入防护指令（§5.2）；worker 部署模型锁定为 compose 独立 service、本批交付（§5.4，§10 第 6 步同步）。
  - P2：LLM 调用路径锁定——模板渲染唯 runtime 一个入口、空模板 fallback `call_llm_for_review`（§2.3）；熔断进程本地不共享、health 不聚合 worker 侧（§5.5）；run 保留 180 天 + 每报告至少 20 条、worker tick 清理（§5.5）；publish/rollback 单事务锁 skill 行、try 版本可共存（§3.4）；payload 长度上限具体值（§3.2）。
  - 评审中判定为误报/夸大、**未采纳**的条目留档：`merge_issues_to_task` 过滤（§7.3-7 已覆盖）、worker 字段归位与 FK 标注（第一轮已落）、无 LLM key 行为分流（§7.1 已锁）、`effective_llm_review=False` 的 all-keep 构造（plan Task 5 已覆盖）、全局 run 上限 429（§5.4 并发公式已封顶 LLM 消耗，quota 耗尽场景不成立）。
