# 通道 C（文字 AI 审核）规则与提示词可配置化 — 设计文档

- 日期：2026-07-30
- 状态：已确认（方案 A：专用通道C配置表）
- 前置调研：`text_auditor.py` 现状梳理（5 维度、7 条章节规则、TEXT-CROSS-001、执行参数硬编码）

## 1. 背景与目标

通道 C 的校验规则目前全部硬编码在 `backend/app/services/text_auditor.py`（`AUDIT_DIMENSIONS`、`_TEXT_AUDIT_PROMPT`、`_SECTION_AUDIT_RULES`）和 `audit_pipeline.py`（置信度降级阈值 0.6）中，未接入统一规则表族，改规则必须改代码发版。

**目标**：通道 C 的维度、章节专项要求、禁用词、提示词片段与执行参数在前端页面可见、可配置，保存即生效（热重载），支持按报告类型覆盖。交叉审核规则条目（`TEXT-CROSS-001`）本期代码锁定，仅其 `cross_check_instruction` 片段和 `cross_check_max_sections`/`cross_check_excerpt_chars` 参数可调。

**已确认的决策**：

| 决策点 | 结论 |
|---|---|
| 配置粒度 | 全局默认 + 按报告类型覆盖；库内 canonical 为 `annual`/`semi`/`quarterly`（中文 `年报`/`中报`/`季报` 读侧归一化，见 §3.6） |
| Prompt 自由度 | 结构化片段拼装；安全约束与输出 JSON schema 代码锁定 |
| 配置范围 | 规则 + 提示词片段 + 执行参数（置信度阈值、截断长度、超时/重试等） |
| 生效机制 | 保存即生效，复用 `worker_sync_service` 热重载（revision + Redis pub/sub + 30s 轮询兜底） |
| 存储方案 | 方案 A：3 张专用表，不动统一规则表族 |

## 2. 架构

```
┌─ 前端 RulesView「文字审核」Tab ─────────────────┐
│  规则条目 CRUD / prompt 片段编辑 / 执行参数表单   │
└──────────────┬────────────────────────────────┘
               │ REST /api/text-audit-config/*
┌──────────────▼────────────────────────────────┐
│  routers/text_audit_config.py                  │  保存后 bump revision + broadcast_reload
├────────────────────────────────────────────────┤
│  services/text_audit_config_service.py         │  读：全局+按报告类型覆盖合并，内存快照缓存
├────────────────────────────────────────────────┤
│  services/prompt_assembler.py                  │  纯函数拼装器（骨架代码锁定）
├────────────────────────────────────────────────┤
│  services/text_auditor.py（改造，变薄）          │  删除硬编码常量，改从快照读
└────────────────────────────────────────────────┘
```

代码内保留一份内置默认值作为兜底快照：配置表为空或快照加载失败时回落。兜底内容以附录 A 为准（与迁移 seed 一致），保证空表回落与 seed 后运行行为等价；相对改造前线上硬编码，关键语义不劣化（见 §4.1 / 附录 A 注）。

## 3. 数据模型

一个 Alembic 迁移新增 3 张表，并为 `config_change_log` 补充 `revision_before`/`revision_after` 两个 `Integer` 列（不修改已应用的迁移）。

### 3.1 `text_audit_rule` — 规则条目

维度定义、章节专项要求、禁用词统一为一张表，`rule_type` 区分。

| 字段 | 类型 | 说明 |
|---|---|---|
| id | UUID PK | |
| rule_type | String(30) | `dimension` / `section_requirement` / `banned_word` |
| code | String(50) | 如 `disclosure_completeness`、`sec4`、`保证`；(rule_type, code, report_type) 唯一。code 白名单策略见 §3.6 |
| name | String(200) | 显示名 |
| content | Text | 规则文本（维度描述 / 章节要求 / 禁用词及理由） |
| default_severity | String(10) | danger/warning/info，默认 warning |
| report_type | String(20) | `''`=全局默认；`annual`/`semi`/`quarterly`=类型覆盖（写入前归一化，见 §3.6） |
| enabled | Boolean | 默认 true；类型行 enabled=false 可压掉全局行 |
| sort_order | Integer | prompt 内排序 |
| version | Integer | 乐观锁版本，保存成功后递增，默认 1 |
| created_at / updated_at | DateTime | |

注：全局行 `report_type` 存空字符串 `''` 而非 NULL（Postgres 唯一索引中 NULL 互不相等，会导致全局行唯一约束失效）；查询全局行用 `report_type = ''`。3.2、3.3 同理。

数据库必须落地以下唯一约束：`text_audit_rule(rule_type, code, report_type)`、`text_audit_prompt_segment(segment_key, dimension_code, report_type)`、`text_audit_config(key, report_type)`。其中 `dimension_code` 也不得使用 NULL：非 `dimension_extra` 片段统一存空字符串 `''`，否则 PostgreSQL 的 NULL 唯一性语义仍可能允许重复的 `role_instruction` 或 `cross_check_instruction`。

### 3.2 `text_audit_prompt_segment` — prompt 片段

安全约束和输出 JSON schema 不入库，代码锁定。

| 字段 | 类型 | 说明 |
|---|---|---|
| id | UUID PK | |
| segment_key | String(50) | `role_instruction`（角色与总纲）/ `cross_check_instruction`（交叉审核引导）/ `dimension_extra`（维度补充说明，配合 `dimension_code`） |
| dimension_code | String(50) | 仅 `dimension_extra` 使用，标记补充说明挂到哪个维度；其他片段存 `''`，不使用 NULL |
| template_text | Text | 片段文本；单片段最多 4,000 个字符，按 `segment_key` 使用独立占位符白名单 |
| report_type | String(20) | 同 3.1 覆盖机制；(segment_key, dimension_code, report_type) 唯一 |
| enabled | Boolean | 默认 true |
| version | Integer | 乐观锁版本，每次保存 +1 |
| created_at / updated_at | DateTime | |

### 3.3 `text_audit_config` — 执行参数 KV

| key | 默认值 | 说明 |
|---|---|---|
| confidence_downgrade_threshold | 0.6 | 低于此值的 danger/warning 降级为 info |
| section_max_chars | 6000 | 单章节送审截断长度 |
| section_timeout_sec | 120 | 单章节整体超时（外层 asyncio.wait_for，含拼装与重试等待） |
| llm_call_timeout_sec | 60 | 单次 LLM HTTP 调用超时（内层 chat_json）。约束：`0 < llm_call_timeout_sec < section_timeout_sec`，保存时校验，不满足拒绝 |
| section_max_retries | 1 | 单章节最大重试次数 |
| cross_check_max_sections | 10 | 交叉审核最多章节数 |
| cross_check_excerpt_chars | 500 | 交叉审核每章节摘要长度 |

每 key 一行，字段：key / value(Text，按 key 白名单做类型解析) / report_type(`''`=全局) / description / updated_at。

`text_audit_config` 增加 `version`（Integer，默认 1）。三张配置表的写接口都接收 `expected_version`；版本不匹配返回 409，不得覆盖其他管理员刚提交的修改。

### 3.4.1 配置变更审计

复用现有 `config_change_log`。所有新增、修改、删除、恢复继承和参数保存都必须写入审计记录，且与配置变更、revision bump 位于同一个数据库事务中。审计记录至少包含：`table_name`、`record_id`、`action`、`operator_id`、`old_value`、`new_value`、`changed_fields`、`reason`、`revision_before`、`revision_after`。

写操作请求必须提供非空变更原因。由于现有 `config_change_log` 没有 `revision_before/revision_after` 字段，本功能迁移需补充这两个整数列。审计记录写入失败时，整个配置事务回滚，不允许出现“配置已生效但没有审计记录”。

### 3.4.2 Prompt 片段安全约束

- `template_text` 去除首尾空白后校验；长度不得超过 4,000 个字符，禁止 NUL、不可见控制字符和超长连续空白；
- 占位符采用逐段白名单：`role_instruction` 不允许动态占位符；`cross_check_instruction` 仅允许 `{section_summaries}`；`dimension_extra` 仅允许 `{dimension_code}`、`{dimension_name}`、`{dimension_description}`；章节正文、标题和规则内容只由代码锁定骨架注入；
- 保存时扫描所有 `{...}` 标记，任何未定义、未闭合或异常占位符均返回 400；不能通过片段修改锁定段、JSON schema 或输出字段；
- 预览和实际审核必须调用同一个 assembler 和校验器，不能使用两套渲染逻辑。

### 3.5 覆盖合并规则

运行时按 `report_type` 查询：同 code / segment_key / key 存在类型行则用类型行，否则用全局行；类型行 `enabled=false` 可压掉（禁用）对应全局行。

### 3.6 report_type 规范与 code 白名单

**库内合法值（canonical）**：`''`（全局）、`annual`、`semi`、`quarterly`。表字段与快照缓存 key 只存这四种；前端 Tab 展示中文，写入前必须归一化。现有报告记录还可能使用 `q1`/`q2`/`q3`/`q4`，这些值均归一化为 `quarterly`，不能静默回落到全局配置。

归一化函数 `normalize_report_type(raw, *, strict: bool = False)` 放在 `text_audit_config_service.py`：

| 输入（去空白；英文大小写不敏感） | 归一化结果 |
|---|---|
| None / NULL / `''` / `global` / `default` | `''` |
| `annual` / `年报` | `annual` |
| `semi` / `中报` / `半年报` | `semi` |
| `quarterly` / `季报` / `一季报` / `二季报` / `三季报` / `四季报` / `q1` / `q2` / `q3` / `q4` | `quarterly` |
| 其他任意值 | **写路径**（API，`strict=True`）：抛 `ValueError` → 400；**读路径**（`report.report_type` → `get_snapshot`，`strict=False`）：记 warning 并静默回落 `''`（用全局快照，不中断审核） |

说明：现网 `Report.report_type` 同时存在中文值（`年报`/`中报`/`季报`）和解析器产出的英文值（`annual`/`semi`/`q1`…`q4`），管线传入后必须经上表映射到 canonical，否则类型覆盖行会 miss、只会命中全局默认。DB 写入前一律 `strict=True`；审核热路径一律 `strict=False`。`strict=False` 只对真正未知值回落全局，不能把已知季度别名当作未知值。

**维度 code 白名单**（rule_type=`dimension`）：固定 5 个 —— `disclosure_completeness` / `text_compliance` / `risk_disclosure` / `format_norm` / `semantic_consistency`。不允许新增维度 code（LLM 返回的 dimension 字段解析、severity 归一化、rule_code 生成均依赖代码内枚举，新增维度需要改代码）；已有维度行只允许改 name / content / default_severity / enabled / sort_order。

**章节 code 白名单**（rule_type=`section_requirement`）：固定 7 个 —— `sec1`…`sec7`（与现有 `_SECTION_AUDIT_RULES` keys 一致）。每个章节 code 在同一 `report_type` 下至多一行（与唯一约束一致）；多条要求写在该行 `content` 内（换行或条目列表）。不允许白名单外的章节 code。

章节命中采用精确匹配 `section_id == code`。旧 `_get_relevant_rules` 条件为 `section_id.startswith(key.replace("sec","")) or section_id == key`：现网章节 ID 由解析器生成形如 `secN`（见 `docx_parser._identify_sections`），对标准 `secN` 而言 `startswith("N")` 分支因首字符为 `s` 永不成立，实际只靠 `section_id == key` 命中，故本期精确匹配与现网对 `sec1`…`sec7` 的行为等价；同时删除对标准 ID 无效的 `startswith` 死分支，避免日后若出现裸数字 ID（如 `"10"`）时误命中 `sec1`。精确匹配是有意为之：`sec3.1` / `sec10` 等不命中 `sec3` / `sec1`，回落通用披露提示（与现网一致）。若未来要父章节继承，需另定前缀规则（如 `startswith(code + ".")`），本期不做。

**禁用词 code**（rule_type=`banned_word`）：自由值，code 即词条本身，无白名单。

API 层对非白名单 code 的写入返回 400 并附白名单说明。

**跨章节规则范围**：现有代码还有固定规则 `TEXT-CROSS-001`，负责全文跨章节一致性审核。**本期结论：`TEXT-CROSS-001` 规则条目代码锁定，不入 `text_audit_rule` 表**。可配置面仅限其关联的 `cross_check_instruction` 片段（§3.2）和 `cross_check_max_sections`/`cross_check_excerpt_chars` 参数（§3.3），前端页面不展示该规则的启停或编辑入口。

## 4. 后端组件

### 4.1 `services/text_audit_config_service.py`（新增）

- `get_snapshot(report_type) -> TextAuditSnapshot`：按覆盖规则合并全局+类型行，返回不可变快照（dimensions / section_requirements / banned_words / prompt_segments / exec_params）
- 进程内缓存 `{report_type: (revision, snapshot)}`。revision 由 worker 本地运行时状态维护：收到 `rules.reload` 或 30s 轮询发现新 revision 时先清理 Channel C 缓存；因此审核热路径不查询数据库。若实现选择每次查询数据库比对 revision，必须将“零 DB 开销”改为“零规则表查询”，不得同时保留两种表述。
- `invalidate()`：**复用全局 bump，不设独立 channel**——配置事务内递增共享的 `ruleset_revision`，事务成功提交后再调用 `broadcast_reload()`（`rules.reload` Redis 频道 + 30s 轮询兜底）。worker 端 `_do_reload` 在现有 UFA reload 之外增加 Channel C 快照缓存清理（连带 UFA 重建为接受的代价，换单一失效通道）。revision 递增必须在单行记录上加行锁，避免并发保存丢失 revision。
- 广播失败不回滚已经提交的配置，依靠 30s 轮询兜底；配置读取失败时保留旧快照，首次加载失败才回落代码默认快照。
- 兜底：`get_snapshot` 异常或维度为空 → 返回代码内置默认快照（**以附录 A 为准**，与迁移 seed 同文），记 warning 日志。附录相对改造前硬编码有个别有意差异（见附录 A 注，如 `sec7` 文案补全）；新 prompt 为固定 7 段结构（禁用词独立成段），故兜底与「改造前整段 `_TEXT_AUDIT_PROMPT`」不做全文等价，回归只要求关键子串 parity（role opener / safety / 禁用词 / JSON keys，见 §9）

### 4.2 `services/prompt_assembler.py`（新增，纯函数，可独立单测）

```
build_section_prompt(snapshot, section_id, title, text) -> str
build_cross_check_prompt(snapshot, summaries) -> str
```

- 骨架（安全约束 + 输出 JSON schema + 占位符）代码锁定
- 从快照注入：启用的维度清单（名称+描述+severity）、该章节命中的专项要求、禁用词清单、prompt 片段
- 占位符渲染用白名单逐项替换，不用 `str.format` 全文渲染（避免片段文本中的 `{` 破坏渲染）

**段落顺序写死，锁定段不可被片段覆盖**。`build_section_prompt` 输出固定 7 段，顺序如下：

| # | 段落 | 来源 | 可配性 |
|---|---|---|---|
| 1 | 角色与总纲 | 片段 `role_instruction` | 可编辑 |
| 2 | 审核维度清单（标题 + 逐维度名称/描述/severity） | 锁定标题 + 快照维度注入 | 标题锁定，内容随维度行 |
| 3 | 禁用词清单 | 锁定标题 + 快照禁用词注入 | 标题锁定，内容随禁用词行 |
| 4 | 安全约束（不可信输入声明） | **代码锁定，不入库不可改** | 不可编辑 |
| 5 | 待审核章节（标题/正文占位） | 锁定骨架 + 白名单占位符 | 不可编辑 |
| 6 | 章节专项要求 | 锁定标题 + 快照章节规则注入 | 标题锁定，内容随规则行 |
| 7 | 输出 JSON schema 说明与 confidence 约定 | **代码锁定，不入库不可改** | 不可编辑 |

锁定段（4/5/7 及各段标题）不对应 `text_audit_prompt_segment` 行，片段只能填充第 1 段或作为 `dimension_extra` 追加到第 2 段对应维度条目之后，无法覆盖、重排或删除锁定段。`build_cross_check_prompt` 同理：片段 `cross_check_instruction` 提供开场引导，安全约束与输出 schema 锁定。

### 4.3 `services/text_auditor.py`（改造）

- 删除 `AUDIT_DIMENSIONS` / `_TEXT_AUDIT_PROMPT` / `_SECTION_AUDIT_RULES` 常量，改为调用 assembler
- 截断长度、超时、重试次数从快照 `exec_params` 读
- `run_text_audit` 接收调用方已经获取的 `TextAuditSnapshot`，不在每个章节重新读取配置；`report_type` 只作为构造快照的入口信息。一次审核内所有章节和交叉审核必须使用同一个 snapshot/revision。

### 4.4 `services/audit_pipeline.py`（小改）

- 进入通道 C 前：`rt = normalize_report_type(report.report_type)`，再 `snapshot = get_snapshot(rt)`（本次审核只取一次）
- 调用 `run_text_audit(..., snapshot=snapshot)`，不再只传 `report_type` 让审核函数自己反复读配置
- 置信度降级阈值改为从**同一** `snapshot.exec_params.confidence_downgrade_threshold` 读取

## 5. 数据流（一次审核）

```
pipeline(report.report_type)                    # 现网同时可能是中文、annual/semi、q1-q4
  → rt = normalize_report_type(report_type)     # 「年报」→ annual；q1-q4 → quarterly；未知 → ''
  → snapshot = config_service.get_snapshot(rt)  # 本次审核只获取一次并固定 revision
  → run_text_audit(..., snapshot=snapshot)      # 全部章节 + 交叉审核共用同一快照
  → 每章节: prompt = assembler.build_section_prompt(snapshot, ...)
  → LLM 调用（超时/重试参数来自 snapshot.exec_params）
  → pipeline 按同一 snapshot 的 confidence_downgrade_threshold 做降级
  → 产出 IssueCandidate(issue_source="ai_audit")          # 不变
```

## 6. REST API

`routers/text_audit_config.py`，挂在 `/api/text-audit-config`。权限细分如下：

- GET 规则、片段、参数和 Prompt 预览：`require_role("auditor")`（层级模型门槛为 1，与 `rules.py` UFA status 等读接口惯例一致）→ **所有已登录且具备系统角色的用户可读**（含 `fund_accountant`；未登录仍 401）。勿理解为「仅审核岗可读 / 有角色隔离」。
- POST/PUT/DELETE 配置：`require_role("rule_admin")`，按现有层级规则同时允许 admin；请求必须携带 `reason` 和 `expected_version`（新增记录的 `expected_version` 可为空）；
- POST `/reload`：`require_role("rule_admin")`；
- 前端 `/rules` 页面最低要求为 `auditor`，低于 `rule_admin` 的用户只读，隐藏新增、编辑、删除、覆盖和 reload 控件，后端权限检查仍为最终防线。

所有写操作必须在同一个数据库事务内完成数据写入、乐观锁版本递增、审计日志写入和 revision bump；commit 成功后统一调用 `broadcast_reload(new_revision)`，不能在 commit 前广播。广播失败返回成功但记录 warning，由 30s 轮询兜底。

写接口统一先过 `normalize_report_type(..., strict=True)`（§3.6，含中文→canonical）；规则条目写接口校验 code 白名单（§3.6），非白名单返回 400 并附白名单说明；Prompt 片段执行长度、控制字符和占位符校验遵循 §3.4.2；`exec-params` 写接口校验 `llm_call_timeout_sec < section_timeout_sec` 联动约束（§3.3）。

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/rules?report_type=` | 规则条目列表（全局+类型行，带生效标记） |
| POST | `/rules` | 新增规则条目（含类型覆盖行「覆盖」） |
| POST | `/rules/batch-import` | 禁用词批量导入（仅 `banned_word`）；请求体为换行文本或词条列表 + `reason` + 可选 `report_type`；单次上限 200 条；code 已存在则跳过并在响应中返回 `created`/`skipped` 列表；单事务、只 bump 一次 revision；不要求逐条 `expected_version`。并发下「先查后插」可能与另一未提交事务竞态：实现须**逐条 flush（或 savepoint）**，捕获唯一约束冲突时将该词归入 `skipped` 并继续，不得因单条冲突整单 500 |
| PUT | `/rules/{id}` | 修改规则条目；维度/章节行禁止改 `code`（§3.6） |
| DELETE | `/rules/{id}` | 删除；仅允许删类型覆盖行，全局行走 enabled=false |
| GET | `/prompt-segments?report_type=` | prompt 片段列表 |
| POST | `/prompt-segments` | 新增片段行（全局、类型覆盖「覆盖」、或 `dimension_extra`）；body 含 `segment_key` / `dimension_code` / `template_text` / `report_type` / `reason`；占位符与长度校验同 §3.4.2。PUT-by-id 无法创建新 `report_type` 行，故类型覆盖必须走本接口 |
| PUT | `/prompt-segments/{id}` | 片段编辑（占位符白名单校验，非法 400）；禁止改 `segment_key` / `dimension_code` / `report_type` 身份字段 |
| GET | `/exec-params?report_type=` | 执行参数读取 |
| PUT | `/exec-params` | 执行参数修改（Pydantic 范围校验；按 `(key, report_type)` upsert 类型覆盖） |
| GET | `/preview-prompt?report_type=&section_id=` | 拼装预览：返回该章节最终 prompt 全文。查询参数仅 `report_type` + `section_id`；**标题与正文使用代码固定占位示例**注入锁定段第 5 段，不读取真实报告。约定：`title="（示例章节标题）"`，`text="（示例章节正文）"`（可含一两句说明性占位句，实现时写成模块常量）。预览与审核共用同一 `build_section_prompt`；仅注入的 title/text 不同（审核用真实章节，预览用上述常量） |
| POST | `/reload` | 手动触发全 worker 刷新（调试用；不直接修改配置） |

## 7. 前端页面

`RulesView.vue`（`/rules` 规则引擎页，现有 tab-bar 结构：classification / fundInfo / extraction / reconciliation / accountExtraction / formulaEditor）新增 `textAudit` Tab「文字审核」。

**接入点**（沿用现有页面机制）：

- **page_module**：Tab 注册进 `usePageConfig('rules_engine')` 的 tabMeta —— `FALLBACK_TAB_META` 增加 `textAudit: { label: '文字审核', icon: '✍️' }`，同时后端 page_config 的 `rules_engine` 模块 seed 增加同名条目（textAudit 无 `ruleKind`，不接入统一规则分类树）
- **api 层**：新增 `frontend/src/api/textAuditConfig.ts`，映射函数沿用 `mapXxx` 命名：`mapTextAuditRule` / `mapTextAuditPromptSegment` / `mapTextAuditExecParams` / `mapPromptPreview`，响应 snake_case → 前端 camelCase
- **测试**：RulesView 现有 tab 相关测试（tabMeta 计数/快照）需从 6 Tab 更新为 7 Tab；为 `textAuditConfig.ts` 的 mapXxx 函数补单测（对照 `api/__tests__` 现有模式）

顶部报告类型切换（全局默认 / 年报 / 半年报 / 季报；UI 中文，请求体与查询参数用 canonical `''`/`annual`/`semi`/`quarterly`），下方四个分区：

1. **审核维度** — 表格：名称、描述、默认级别（下拉）、启停开关、排序；行内编辑
2. **章节专项要求** — 表格：章节（sec1-7 下拉）、要求文本、启停
3. **禁用词库** — 词条 + 理由 + 级别；支持批量导入（粘贴换行文本，调 `POST /rules/batch-import`；单次上限 200 条；code 重复时跳过已存在行并在响应中列出跳过列表；一次导入请求只 bump 一次 revision）
4. **提示词与参数** — 左侧片段编辑器（textarea + 占位符提示，**`maxLength=4000` 与字数计数**，与后端上限一致，避免输到一半被 400）；右侧预览面板调 `/preview-prompt`（预览基于已保存的配置，未保存的编辑不反映在预览中；前端对预览请求加 500ms debounce）；下方执行参数表单（数字输入带 min/max）。预览不拉真实报告正文；「待审核章节」段由后端注入固定占位常量 `（示例章节标题）` / `（示例章节正文）`（见 §6），前端无需上传样例文本。

类型覆盖交互：类型 Tab 下展示"继承自全局"的灰色行，点击"覆盖"生成类型行副本后可改（规则 → `POST /rules`；片段 → `POST /prompt-segments`；执行参数 → `PUT /exec-params` upsert）；类型行可"恢复继承"（删除覆盖行）。UI 状态（如当前 `reportType`、活动子面板）须通过 `bindStateToConfig('textAudit', …)` 挂到 page_config，与 classification / fundInfo 等现有 tab 一致，否则刷新后报告类型切换等状态丢失。

## 8. 错误处理

| 场景 | 行为 |
|---|---|
| 配置表为空（新部署） | 迁移 seed 内置默认值；seed 缺失时回落代码兜底快照 |
| 配置写入事务失败 | 回滚配置和 revision，不广播 reload |
| 配置已提交但 Redis 广播失败 | 保留已提交配置，记录 warning，由 30s revision 轮询最终刷新 worker |
| `expected_version` 不匹配 | 返回 409，回滚本次修改并提示重新加载最新配置 |
| 变更原因缺失 | 返回 400，不写入配置、不增加 revision |
| 片段含非法占位符 | 保存时 API 校验拒绝（400 + 白名单提示） |
| 片段超长或含控制字符 | 保存时 API 校验拒绝（400） |
| 执行参数越界（如 timeout<1） | 保存时 Pydantic 范围校验拒绝 |
| 快照加载异常（DB 抖动） | 用上次内存快照；首次启动失败用代码兜底快照 |
| LLM 超时/429 | 沿用现有重试逻辑，仅参数来源变化 |

## 9. 测试策略

| 层 | 内容 |
|---|---|
| 单测 | `prompt_assembler`：维度/章节/禁用词注入、覆盖合并、占位符渲染、禁用行压掉全局行；`config_service`：缓存命中/失效、兜底快照 |
| API 测试 | CRUD 全路径、`POST /rules/batch-import`（≤200、重复跳过、单次 revision bump）、读写角色矩阵、占位符/长度/控制字符/参数校验 400、全局行禁止 DELETE、`expected_version` 冲突 409、保存后 revision 递增且写入 config_change_log |
| 集成 | `年报`/`annual`、`中报`/`semi`、`季报`/`q1`/`q2`/`q3`/`q4` 均命中对应 canonical 覆盖；改配置 → 不重启进程 → 下一次 `run_text_audit` 用新 prompt（mock LLM 断言 prompt 内容含新禁用词） |
| 一致性 | 同一次审核的全部章节和交叉审核使用同一个 snapshot revision；事务失败不增加 revision；commit 后广播，广播失败由轮询兜底 |
| 数据库约束 | 验证三组 scope 唯一约束，特别是 `dimension_code=''` 的非维度片段不能重复 |
| 审计一致性 | 配置写入、审计日志和 revision bump 同事务；任一失败全部回滚，广播只发生在 commit 后 |
| 回归 | 现有 `text_auditor` 相关测试保持绿；兜底快照与附录 A / seed 一致；相对改造前线上 prompt 做 **substring 级 parity**（role opener、safety 句、禁用词「保证」「稳赚」、JSON 字段名与 confidence 约定），不做全文等价（段落结构已变为 7 段锁定骨架） |

## 10. 实施范围外（YAGNI）

- 草稿/发布版本流与历史回滚（本期不做；表上 `version` 仅用于乐观锁，不提供历史回滚）
- 接入统一规则表族 UnifiedRule（治理统一性由前端规则中心入口收敛弥补）
- 交叉审核 prompt 的章节摘要截取策略可配置化（参数已入库，算法不变）
- **与通道 L 的边界**：通道 C 是「发现式」文字审核（落库 `issue_source=ai_audit`），本规格的配置面只覆盖通道 C 的规则与 prompt；通道 L 是「过滤式」二次复核 + 审文机器人 skill 编排（见 `2026-07-29-channel-l-robot-skills-design.md`），其复核 prompt 与 skill 定义不属于本配置面，由 Channel L runtime 自行管理，两边不共享配置表。

## 附录 A：seed 数据（迁移内置默认值）

以下数据从当前 `text_auditor.py` 硬编码常量抽出，作为迁移 seed（全部 `report_type=''` 全局行）。

### A.1 `text_audit_rule` — dimension（5 行）

| code | name | content | default_severity | sort_order |
|---|---|---|---|---|
| disclosure_completeness | 法定披露完整性 | 检查是否遗漏法律法规要求的必须披露事项 | danger | 1 |
| text_compliance | 文字表述合规性 | 检查是否使用了禁用词、绝对化表述或不当用语 | warning | 2 |
| risk_disclosure | 风险提示充分性 | 检查风险提示是否覆盖要求的风险类别 | warning | 3 |
| format_norm | 格式规范性 | 检查标题层级、编号连续性、标点使用等格式问题 | info | 4 |
| semantic_consistency | 语义一致性 | 检查不同章节对同一事项的描述是否存在矛盾 | warning | 5 |

### A.2 `text_audit_rule` — section_requirement（7 行）

| code | name | content | sort_order |
|---|---|---|---|
| sec1 | 重要提示章节 | 必须包含基金经理承诺、投资有风险提示 | 1 |
| sec2 | 基金简介章节 | 必须完整披露基金基本信息 | 2 |
| sec3 | 主要财务指标/净值表现章节 | 数据必须有文字说明 | 3 |
| sec4 | 管理人报告章节 | 必须包含公平交易专项说明 | 4 |
| sec5 | 投资组合报告章节 | 必须披露前十大重仓股、行业分布 | 5 |
| sec6 | 开放式基金份额变动章节 | 必须说明份额变动原因 | 6 |
| sec7 | 其他重要信息 | 披露影响投资者决策的其他重要事项及其说明 | 7 |

> **`sec7` 有意补全**：改造前硬编码为「影响投资者决策的其他重要信息章节」（仅描述性短句）。附录采用独立 `name` + 完整 `content`，语义对齐业务表述，**不以旧字符串为权威**。代码兜底快照与 seed 均跟本表，不跟旧 `_SECTION_AUDIT_RULES["sec7"]`。

### A.3 `text_audit_rule` — banned_word（2 行，从现有 prompt 抽出）

| code | name | content | default_severity |
|---|---|---|---|
| 保证 | 保证 | 绝对化收益承诺用语，基金宣传推介与定期报告中禁止使用 | warning |
| 稳赚 | 稳赚 | 绝对化收益承诺用语，暗示保本保收益，禁止使用 | warning |

### A.4 `text_audit_prompt_segment`（2 行）

| segment_key | template_text |
|---|---|
| role_instruction | 你是一名基金定期报告文字审核专家。请对以下章节文本进行审核，检查以下维度的问题： |
| cross_check_instruction | 你是基金定期报告审核专家。请检查以下不同章节之间是否存在表述矛盾或不一致。 |

### A.5 `text_audit_config`（7 行）

| key | value |
|---|---|
| confidence_downgrade_threshold | 0.6 |
| section_max_chars | 6000 |
| section_timeout_sec | 120 |
| llm_call_timeout_sec | 60 |
| section_max_retries | 1 |
| cross_check_max_sections | 10 |
| cross_check_excerpt_chars | 500 |

seed 与代码兜底快照内容一致（均以本附录为准），保证「空表回落」与「seed 后运行」行为等价。相对改造前线上硬编码：维度 / 多数章节要求 / 禁用词 / 角色开场与交叉引导对齐抽出；`sec7` 见上注有意补全；组装后的 prompt 结构按 §4.2 七段骨架，§9 只验 substring parity，不验全文 verbatim。
