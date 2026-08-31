# 审核 Inbox 节奏 + 文字问题证据/判决链 — 设计规格

- 日期：2026-08-29
- 状态：已确认（对话定稿，待实现计划）
- 修订：2026-08-29 纳入评审核实成立的口径与可观测性——C 并发每进程 1；工作台按钮映射；L 超时与 quote 丢弃可追查；Inbox 返回在审数与待复核队列深度。明确不做：记忆回流、章级并发、全局外锁、按 `rule_code` 驳回率、强制「quote 先日志后开闸」、调整 L 超时参数。
- 涉及管线：`audit_pipeline.run_audit_pipeline`、`extraction_pipeline.run_audit_with_limit`、`channel_l_runtime.run_filter_for_pipeline`、`text_auditor.run_text_audit`
- 涉及页面：审核工作台（`AuditWorkbenchView` / `useAuditWorkbench`）、`GET /reports/current-auditing`
- 前置规格：`2026-07-24-audit-channel-toggles-design.md`（通道开关）、`2026-07-29-channel-l-robot-skills-design.md`（L filter 语义）、`2026-07-30-channel-c-configurable-rules-design.md`（C 配置表）

## 1. 背景、问题、目标与非目标

### 1.1 背景

启用通道 C（文字 LLM 审核）与通道 L（filter 复核）后，单份报告的机器耗时从约 5 分钟（U/B）升到约 15 分钟（C+L）。日常场景是**一批多份**连续审，工作台供人工确认。

当前管线（`audit_pipeline.py`）：

1. 同一份报告内 `asyncio.gather(U+B, C)`，然后对**全部**候选跑 L，最后才 `persist_pipeline_issues`，报告状态才变为「待复核」。
2. 提取链式审核用 `_MAX_CONCURRENT_AUDITS = 3` **包住整段** `run_audit_pipeline`；手动 `POST /reports/{id}/audit` **不走**该信号量。
3. 工作台 `GET /reports/current-auditing` **优先「审核中」**，其次「待复核」。
4. 管线 L 在候选没有 `Rule` 表记录时**直接保留、不调用 LLM**（`channel_l_runtime` `_compute_one`）；UFA 另有无条件绕过。通道产出码是 `TEXT-*` / `DB-*` / `CY-*` / `UFA-*`，与分类导入的 `CLS-*`、开发种子 `R-04xx`（`app/seed.py`）对不上。Rules 页虽可手工建任意 `Rule.code`，默认库上 **C 与 B 在管线里实际都不会被 L 复核**。本期只改 C（§5.2）；B 维持「无 Rule 则保留」。
5. C 按章把禁用词、格式、披露、语义一次性交给 LLM 自由发现；章节超过 `section_max_chars`（默认 6000）截断；低置信度只降为 `info` 仍入库。
6. 工作台对 `aiSuggestion` 非空的问题发送 `已采纳`/`已拒绝`（`AuditWorkbenchView.vue`），后端 `VALID_STATUSES` 不含这两值 → **HTTP 422**。今日 C 因 L 跳过而无建议，走合法的确认/驳回/忽略；第 1 期 C 成立项会带上 L 的 `ai_suggestion`，将全部走进坏按钮，必须在第 1 期一并修掉。
7. 生产 API 为 `uvicorn --workers 4`（`docker-compose.prod.yml`）。模块级 `asyncio.Semaphore` 是**进程内**锁。

### 1.2 问题

1. **节奏**：慢通道拖住快通道；多份同时跑 C 抢 LLM，第一份完整结果更晚；人可能被「审核中」报告抢走，旁边已「待复核」的没人看。
2. **噪音**：Inbox 里文字问题太吵。根因不是「L 不够勤快」，而是 C 在自由发现、L 对 C 根本没开庭。无原文的幻觉、以及「原文真实但判断错误」都会进待办。
3. **L 超时会变成静默不入库**：filter 并发 5、总超时 300s、单项默认 30s 且无重试。决策 8 下 `confirmed=null` 的 C 项不入库；若不把条数写入 `audit_verdict`，会表现为「C 今天没报问题」且无从排查。

### 1.3 目标

1. **完成即入队（Inbox）**：一份报告必须 U/B +（若开启）C +（若开启）L 都结束后，问题一次性入库，状态变为「待复核」，才进入工作台待确认队列。打满整批：不因 Inbox 已有待确认而暂停慢通道。
2. **跨报告限流、报告内并行**：同一份报告里 C 与 U/B 同时开（C 不依赖勾稽结果）；**每个 API 进程**同时跑 C 的报告数为 1；C 一结束即释放名额，本份跑 L 的同时下一份可以开 C。
3. **工作台只拉 Inbox**：自动打开与「下一份」只指向「待复核」，不自动打开「审核中」。Inbox 为空时须能区分「真的没有待确认」和「还在审核中」。
4. **文字项证据/判决**：C 负责按清单找证据（必须有能在正文命中的 quote）；L 负责判决；**仅 L `confirmed=true` 的文字项进入 Inbox 待办**（L 关闭时的例外见 §4.3）。
5. **两期落地**：第 1 期先打通闸门（quote + L 真正复核 C）并修好工作台判决按钮；第 2 期把 C 从自由发现改为清单是/否。
6. **L 超时可观测**：因未复核而不入库的文字条数必须出现在 `audit_verdict`，不得只写日志。

### 1.4 非目标（本规格明确不做）

- 问题列表在人工确认过程中追加（分波上桌 / 两轮人工确认）。
- 按 Inbox 深度暂停 C/L（看板 WIP）；本规格选择打满整批。
- 新报告状态（如「数值已完成」）、新表、新迁移。
- 独立 C/L worker 进程（继续留在现有审核进程；按需 L worker 不动）。
- 按「最短报告」插队；跨进程重启的严格 FIFO。
- 长章节分块补漏、通道 L discover 补漏（漏报不是本期优先级）。
- 重做 C 配置表结构或 Rules「文字审核」页信息架构。
- 复活通道 A。
- **跨 worker 的全局 C 锁**（Redis / Postgres advisory lock）。本期只保证每进程 1。
- **C 章级并发、统一 LLM 调用预算**（压缩 15 分钟墙钟）。可另开规格，先埋点再定标。
- **误报回流记忆**（`已驳回`/`已忽略` 触发 `propose_from_issue`）以及 analytics 按 `rule_code` 的驳回率看板。
- 把 `current-auditing` 的 Inbox 排序改回 `created_at.desc()`（现网最新优先）；本期有意改为升序 FIFO。
- **调整 L 的并发 / 总超时 / 单项超时、对 L 候选做去重或条数截断**：本期只做超时可见，不改 filter 性能参数。
- **Quote 闸门强制两阶段上线**（先全量只记日志再开丢弃）。第 1 期直接按 §5.1 丢弃；日志必须带原始 quote 与 `section_id`，便于事后收紧或放宽阈值。

## 2. 已确认的决策

| # | 决策 | 结论 |
|---|------|------|
| 1 | 人工何时看问题 | 整份通道结束后一次性上桌；不中途变长 |
| 2 | 日常场景 | 一批多份 |
| 3 | Inbox 已有待确认时慢通道 | 打满整批，不暂停 |
| 4 | 同报告内 C 与 U/B | 必须并行；C 不等勾稽 |
| 5 | 跨报告 C 并发 | **每进程 1**。生产 `--workers 4` ⇒ 全局最多 4 份同时跑 C。不引入外部锁 |
| 6 | L 与下一份 C | 重叠：C 结束即放名额（同进程内） |
| 7 | 文字误报策略 | C 找证据、L 做判决；不把 C 当自由投诉箱 |
| 8 | 进 Inbox 的文字项 | L 开启时仅 `confirmed=true`；`false` / `null` / 超时未复核均不入库 |
| 9 | UFA | 继续无条件绕过 L，勾稽问题照常入库 |
| 10 | 失败 | C/L 失败不堵队；数值结果仍可待复核 |
| 11 | 低置信度降 info | **不是**进 Inbox 的主闸；第 1 期不靠「低于阈值丢弃」替代 L 判决 |
| 12 | 工作台判决按钮 | 第 1 期必修：`已采纳`→`已确认`、`已拒绝`→`已驳回`，后端状态机不变 |
| 13 | L 超时丢弃 | 条数写入 `audit_verdict`（及既有任务进度 extra，可选） |
| 14 | Inbox 空态 | `current-auditing` 返回 `in_progress_count` 与 `pending_review_count`；有在审、无待复核时工作台说明「还有 N 份在审核中」 |

## 3. 架构

```
一批报告（提取可并行，现有提取槽位不变）
        │
        ▼
每份 run_audit_pipeline（每进程）
  ├─ U/B：独立信号量，并发上限 3（每进程），只包数值通道
  ├─ C：独立信号量，并发上限 1（每进程），只包 run_text_audit（含交叉审核）
  │     同一份上 U/B 与 C 用 gather 并行，两把锁禁止嵌套，避免死锁
  ├─ 原文闸门：丢掉无 quote / quote 未命中章节正文的 C 候选
  ├─ L：不占 C 名额；对 C 候选即使没有 Rule 行也要复核
  └─ persist 一次 → status=待复核 → Inbox
        │
        ▼
工作台只取 待复核（created_at 升序）
提交复核成功 → 打开下一份待复核
```

C 名额与 L 重叠（同一 API 进程内）：

```
报告1:  [U/B || C========][L====]
报告2:  [U/B ||     (等C名额) C========][L====]
                 ↑ 报告1 的 C 一结束，报告2 即可开 C
```

## 4. 调度与并发

### 4.1 信号量（所有入口共用）

两把锁都定义在审核管线模块内（或与 `run_audit_pipeline` 同生命周期的模块级 `asyncio.Semaphore`），**所有**入口必须经过它们：

- `run_audit_pipeline`（`POST /reports/{id}/audit` 的 BackgroundTasks）
- `run_audit_with_limit` / 提取完成后的链式审核
- `resume_interrupted_pipelines` 重投的审核

禁止再使用「整段 pipeline 持有 `_MAX_CONCURRENT_AUDITS=3`」——否则 3 份卡在等 C 会堵住第 4 份的 U/B。提取槽位 `_MAX_CONCURRENT_EXTRACTIONS=3` 不变。

| 锁 | 上限 | 持有区间 | 释放时机 |
|----|------|----------|----------|
| 数值 | 3（每进程） | 仅 `_run_numeric_subtask`（U+B） | U/B 结束（含跳过/失败） |
| 通道 C | 1（每进程） | 仅 `_run_text_subtask` 中实际调用 `run_text_audit` 的区间 | C 结束（含跳过/失败）。**L 不持有此锁** |

**并发口径**：`asyncio.Semaphore` 不能跨 uvicorn worker。文档承诺的「跨报告 C=1」仅指**每个 API 进程**。生产 4 worker 时，全局同时跑 C 的报告数上限为 4。按需 `channel_l_worker` 是独立进程、走按需 L，不占管线 C 名额，不计入本节。

同一份报告：`numeric_task` 与 `c_task` 并行 `gather`，各自内部 acquire 自己的锁，**禁止**数值锁内再 acquire C 锁（嵌套会死锁）。

C 关闭或无 `LLM_API_KEY`：不 acquire C 锁，走现有 skipped 路径。

不另设「在途管线数」上限：重活已被 U/B=3 与 C=1（均为每进程）限制。同进程排队顺序依赖 `asyncio.Semaphore` 等待队列，不保证跨重启、跨 worker FIFO。

单测（§8.1–3）在单进程内断言 C≤1，不模拟 4 worker。

### 4.2 单份阶段顺序

1. 提取（本规格不改提取本身；`audit_only` 仍跳过提取）。
2. `gather(U+B, C)`。C 需要的是章节文本，不需要 U/B 结果。
3. 对 C 产出做原文闸门（§5.1）。
4. 若 L 有效（`audit_channel_l_enabled` 为 true **且** 请求 `llm_review=true`，与既有双闸一致）：`run_filter_for_pipeline`。
5. 按 §5.2 / §5.3 过滤后 **一次** `persist_pipeline_issues`（diff/replace 语义不变）。
6. `report.status = "待复核"`，`complete_task`，写 `AuditSession.robot_verdict`（含 §5.2 的未复核丢弃条数，若有）。

### 4.3 通道关闭

- **C 关**：不抢 C 名额；U/B →（可选 L，仅作用于非 C 候选）→ 入库 → 待复核。无文字候选。
- **L 关**：不跑 filter。C 候选只过原文闸门后入库（与 2026-07-24「关 L = 不复核但保留」一致）。此时没有判决官，**允许文字项进 Inbox**，否则关 L 会让文字问题全部消失。关 L 时工作台判决按钮仍须可用（§6.4 不依赖 L）。
- **U/B 关**：维持现有跳过行为。

## 5. 文字证据/判决链

作用域：**仅** `issue_source=ai_audit`（通道 C）。`data_validator` / UFA（`UFA-` 规则码）维持 2026-07-29 既有 L 语义：UFA 绕过；`confirmed=false` 不入库；`confirmed=null` 保留为未复核。

### 5.1 原文闸门（C 之后、L 之前）

对每条 C 候选：

1. 取 `quote`（JSON 字段；若只写在 description 的「原文引用:」后缀，闸门须能解析出同一字符串）。
2. 规范化：Unicode 空白折叠为单空格、去首尾空白。章节 `full_text` 做相同规范化。
3. **丢弃**若：quote 为空、规范化后长度小于 8 个字符、或规范化 quote **不是**规范化章节正文的连续子串。阈值 8 为初值，不在本规格内做「先观察再开闸」的强制流程。
4. 丢弃的候选不进 L、不入库。日志须含：原因码（`dropped_no_quote` / `dropped_quote_mismatch`）、`section_id`、**原始 quote**（截断到合理上限即可，例如 200 字）。便于区分「没引用」和「模型改了标点对不上正文」。

不做模糊匹配、不跨章节找 quote。

### 5.2 第 1 期：L 必须复核 C

修改管线 filter 路径（`run_filter_for_pipeline` → `_review_candidates` → `_compute_one`）：

- UFA 规则码：仍绕过，返回保留。
- **`issue_source=ai_audit` 或 `rule_code` 以 `TEXT-` 开头**：即使 `rule_map` 无记录，也必须调用 LLM filter。`IssueCandidate.issue_source` 在进入 L 之前已由通道 C 打上 `ai_audit`（见 `audit_pipeline` 现有构造）。`rule_description` 在第 1 期用候选 `title` + `description`（截断到现有 filter prompt 预算内），不得再走「无 Rule 则保留」。第 1 期 **不**按 `TEXT-*` 去查 `text_audit_rule`（对不上清单 `code`）；独立规则原文留给第 2 期 `rule_code` 改为清单 `code` 之后。
- 其他来源无 Rule 行：维持今日「不复核、保留」。

L 开启时，对上述 C 候选：

| L 结果 | 入库 |
|--------|------|
| `confirmed=true` | 入库，`ai_suggestion` 为判决理由（沿用现有前缀规则） |
| `confirmed=false` | **不入库**（与今日管线 `None` 跳过一致） |
| `confirmed=null` / 超时 / 未复核 | **不入库**（覆盖 2026-07-29 对 **C 候选** 的 `on_confirmed_null=keep_unreviewed`；非 C 候选不改） |

这是「宁可漏、不可吵」在 L 开启时的强制解释。

**超时可见性**：设 `m` = 因 `confirmed=null`、单项/总超时或未 finalize 而未入库的 C 候选条数。`m > 0` 时必须写入本次 `AuditSession.robot_verdict`（从而进入 `audit_verdict`），不得只打日志。文案见 §6.3。既有 L 内部 `result_summary` 的 `unreviewed` 计数可继续写，但不替代 verdict。

### 5.3 第 2 期：C 改为清单是/否

清单权威源（只读现有表，不改 schema）：

- `text_audit_rule.rule_type = section_requirement` 且 `enabled=true`（含报告类型覆盖合并，沿用 `text_audit_config_service` 快照）。
- `text_audit_rule.rule_type = banned_word` 且 `enabled=true`。

`rule_type=dimension` **只作分类标签**，不再作为「按维度自由发现」的入口。第 2 期 pipeline 不得再要求模型「列出本章所有问题」。

**每章一次 LLM**（避免「章节 × 清单条数」打爆耗时）：prompt 输入该章正文（仍受 `section_max_chars`）+ 本章适用清单条目（code、name、content）。输出每条：`{code, violated: bool, quote, confidence}`。仅 `violated=true` 的条目成为 C 候选，再走 §5.1 与 §5.2。第 2 期 L 的 `rule_description` 取该清单行 `content`。

交叉审核（`TEXT-CROSS-001`）：仍一次全文交叉调用；产出同样必须带 quote，并走原文闸门与 L。不得恢复自由发挥式交叉投诉。

**禁用词**：能用字面/正则在章节正文命中则**不经 C 的 LLM**，直接生成带匹配片段为 quote 的候选，再交给 L 判决（否定句、引用法规等语境由 L 否决）。正则在规范化后的正文上匹配；一条禁用词多次命中可合并为一条候选（quote 取首处命中，description 注明次数）以免刷屏。

候选 `rule_code` 第 2 期改为清单 `code`（稳定、可进 L 的 `rule_description` 用该行 `content`），不再使用 `TEXT-{dimension}-{section}`。

### 5.4 与按需 L 的边界

本规格只改**管线** `trigger=pipeline` 的 C 候选是否入库。按需 L 对已落库 issue 的「疑似误报」前缀、不改 status，维持 2026-07-29 §5.1。不要让按需路径套用「null 不入库」（已落库无法适用）。

## 6. 工作台 Inbox

### 6.1 `GET /reports/current-auditing`

语义改为：**只返回 Inbox 队头**，并带在审数量。

- 在数据权限内，`status == "待复核"`，`order_by(Report.created_at.asc())` 取第一条（有意相对现网 `desc()` 改为先到先审）。
- **不再**回退到「审核中」。没有待复核时 `report_id` 为 `null`。
- 路径不变。响应体在原有 `report_id` 上**增加**可选字段（缺省 0，旧前端忽略即可）：
  - `in_progress_count: int` —— 数据权限内 `status == "审核中"` 的报告数。
  - `pending_review_count: int` —— 数据权限内 `status == "待复核"` 的报告数（含当前队头）。
- **理由**：打满整批时 Inbox 可能暂时为空，但后台仍在跑 C/L；没有在审数，人会以为整批已经结束。队列深度让人知道后面还有几份。

### 6.2 打开与切下一份

- 工作台无 `reportId` 时仍调 `getCurrentAuditingReport`；`report_id` 为空则保持现有空态/最近查看，但**不得**把「审核中」当当前任务打开。若此时 `in_progress_count > 0`，展示「还有 N 份在审核中」，不要做成「全部完成」的空白态。
- `handleSubmitReview` 成功后再次请求该接口：有下一份则路由跳到该 `reportId`；否则留在当前页。toast：Inbox 已空；若 `in_progress_count > 0` 则同时说明还有 N 份在审核中。
- 前端 `getCurrentAuditingReport` / `mapXxx` 增加 `inProgressCount`、`pendingReviewCount`。

### 6.3 展示

- 进 Inbox 的文字项已是 L 成立项，默认列表**不过滤掉 info**（避免人找不到已入库项）。
- `GET /reports/{id}` 的 `ReportOut` 增加可选字段 `audit_verdict: str | None`：取该报告**最近一次** `AuditSession.robot_verdict`（按 `started_at` 降序）。无 session 则为 `null`。无新表、无迁移。前端 `mapReport()` 映射为 `auditVerdict`，工作台用它做横幅。
- C/L 部分失败或未复核时，`audit_verdict` 文案：
  - C 失败或跳过且无文字入库：`审文完成，待人工复核；文字审核未完成，发现 {n} 个问题`
  - L 失败且 C 因此未判决入库：`审文完成，待人工复核；LLM 复核未完成，文字问题未纳入待办，发现 {n} 个问题`
  - L 部分超时/未复核导致 C 项被丢弃（`m > 0`）：`审文完成，待人工复核；{m} 条文字问题未获复核未纳入待办，发现 {n} 个问题`
  - 正常：`审文完成，待人工复核，发现 {n} 个问题`（可保留现有句式）
- 若同时满足多条异常，优先「文字审核未完成」，其次「LLM 复核未完成」，再次「{m} 条未获复核」。

不改问题面板的 U/B 分类与高亮行为。

### 6.4 单条问题按钮（第 1 期必修）

`AuditWorkbenchView.vue` 两处「采纳 / 拒绝」（问题列表与文字检查）今日传 `已采纳` / `已拒绝`。改为在**前端发出请求前**映射：

| UI | 请求 `status` |
|----|----------------|
| 采纳 | `已确认` |
| 拒绝 | `已驳回` |

后端 `VALID_STATUSES` 与 `STATUS_TRANSITIONS` **不改**。无 `aiSuggestion` 的确认/驳回/忽略三按钮保持原样。

不在本规格扩展记忆钩子：`已驳回` 仍不触发 `propose_from_issue`。

## 7. 失败、重启与进度

- C 异常：与今日相同，不使整份 pipeline 失败；数值候选仍进入后续 L（按其来源规则）与 persist；C 锁必须在 `finally` 释放。
- L 异常：不使 pipeline 失败；C 候选因未获 `confirmed=true` **不得**入库；U/B（含 UFA）仍入库；verdict 走「LLM 复核未完成」。
- 进程重启：继续 `resume_interrupted_pipelines` 重投「审核中」；C 名额按**该进程**重新排队，不恢复中断前的精确队列顺序，也不在 worker 之间协调。
- 任务进度 extra 继续使用 `subtask_numeric` / `subtask_text` / `llm_review`，补充 `status: completed | skipped | failed`；C 闸门丢弃计数可写在 `subtask_text` extra；L 未复核丢弃数 `m` 可写在 `llm_review` extra，与 `robot_verdict` 同时存在时以 session 为工作台权威。

## 8. 测试

后端（优先 mock LLM，断言调用次数与入库集合）：

1. 三份并行进入审核（**同一进程**）：任意时刻 `run_text_audit` 进行中的报告数 ≤ 1；U/B 可与等待 C 的报告重叠。
2. 报告 1 的 C 结束后、L 尚未结束时，报告 2 的 C 已开始（用可控的 fake sleep 证明重叠）。
3. `POST /reports/{id}/audit` 与 `run_audit_with_limit` 共用同一把 C 锁（两入口交错启动，同进程 C 仍 ≤ 1）。
4. 全部通道结束后才出现 `AuditIssue` 且 `status=待复核`；中途查询不得看到半包 C 问题。
5. 无 quote / 短 quote / quote 不在该节正文：不调用该条的 L 项、不入库；丢弃日志含 `section_id` 与原始 quote。
6. `TEXT-*` 且 `Rule` 表无记录：L 仍被调用；`confirmed=true` 入库，`false` 与 `null` 不入库。
7. UFA 候选不经 L 否决仍入库。
8. `data_validator` 在 `confirmed=null` 时仍入库（回归：C 的 null 策略不泄漏到 B）。
9. L 关闭：有合法 quote 的 C 候选入库；不调用 filter。
10. C 抛错：报告仍待复核，数值问题在，`robot_verdict` 含「文字审核未完成」；后续报告的 C 能获取名额。
11. C 关闭：不 acquire C 锁（可用锁上的探测或 mock），U/B 完成后待复核。
12. 第 2 期：模型输出的 `code` 不在本章清单集合内则丢弃；禁用词只走正则证据、不进入该章 LLM 的清单输入（该章仍可为 `section_requirement` 调用一次 LLM）；L 仍复核禁用词候选。
13. 工作台映射：`handleIssueAction`（或其所调 API）对「拒绝」发出 `已驳回`，返回 200；不得再发 `已拒绝` 导致 422。
14. L 总超时或单项 `confirmed=null`：未入库的 C 条数 `m` 出现在 `robot_verdict` / `audit_verdict`，且等于未获 true 的 C 候选数（false 否决不计入 `m`）。

前端：

1. `current-auditing` 在同时存在「审核中」「待复核」时返回待复核（且为 `created_at` 更早者）。
2. 提交复核成功后请求下一份并切换路由；Inbox 空则不跳转。
3. `getReport` 映射 `auditVerdict`；值为「文字审核未完成」或「未获复核未纳入待办」类文案时工作台显示横幅。
4. `in_progress_count > 0` 且 `report_id` 为 `null` 时，工作台显示「还有 N 份在审核中」，而非空白完成态。`pending_review_count` 映射为 `pendingReviewCount`。
5. 有 AI 建议的待处理问题点「拒绝」后，请求体 `status` 为 `已驳回`。

## 9. 实施切分

| 期 | 内容 | 完成标准 |
|----|------|----------|
| 1 | 拆信号量（每进程 C=1）；Inbox API + `in_progress_count` / `pending_review_count` / 提交下一份；按钮映射 §6.4；原文闸门（丢弃日志含 quote）；L 复核无 Rule 的 C；C 在 L 开启时仅 true 入库；L 未复核条数进 verdict | §8 用例 1–11、13–14 及前端 1–5（不含 12） |
| 2 | 清单是/否 + 禁用词正则证据 | §8 用例 12 + 第 1 期回归 |

第 1 期即可启用 C+L 进 Inbox；第 2 期降低「真原文、错判断」类剩余噪音。按钮映射与 Inbox 计数和第 1 期闸门同一批交付，避免成立文字项点不动、空 Inbox 误判为整批结束。

## 10. 风险与护栏

- **L 误杀真问题**：接受，因本期优先降噪；人工仍可在正文里发现，不在本规格做 discover。
- **L 超时导致文字问题静默消失**：按决策 8 不入库；护栏是 `m` 必须出现在 `audit_verdict`（§5.2 / §6.3），否则表现为「C 今天没报问题」且无从排查。
- **关 L 后文字复吵**：文档与能力中心开关说明须写明：关 L 则只剩 quote 闸门。关 L 时 §6.4 按钮仍须可用。
- **第 2 期清单不全**：表现为漏报，已接受；用配置表补条目，不恢复自由发现。
- **C 锁饥饿**：单份 C 卡死 15+ 分钟会堵住**该进程**的文字通道；维持现有章节超时/重试，超时后必须释放 C 锁。生产 4 worker 时其他进程仍可跑 C。
- **quote 闸门误杀**：连续子串对不上模型改写的标点/数字时会丢真问题。护栏是丢弃日志保留原始 quote 与 `section_id`（§5.1），不在本期做模糊匹配或强制灰度开闸。
- **15 分钟构成未拆开**：本期按「约 15 分钟」打满整批。若以后要压缩墙钟，须先埋点区分 C / L / 排队，再另开规格。
- **生产全局 C 最多 4**：可接受；若日后要严格全场 1，另开规格上外部锁。
