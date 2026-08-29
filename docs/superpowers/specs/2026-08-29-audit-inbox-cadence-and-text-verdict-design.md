# 审核 Inbox 节奏 + 文字问题证据/判决链 — 设计规格

- 日期：2026-08-29
- 状态：已确认（对话定稿，待实现计划）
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
4. 管线 L 在候选没有 `Rule` 表记录时**直接保留、不调用 LLM**（`channel_l_runtime` `_compute_one`）。C 的 `rule_code` 形如 `TEXT-DIS-sec4`，不在 `Rule` 表中，因此**打开 L 几乎滤不掉 C 误报**。
5. C 按章把禁用词、格式、披露、语义一次性交给 LLM 自由发现；章节超过 `section_max_chars`（默认 6000）截断；低置信度只降为 `info` 仍入库。

### 1.2 问题

1. **节奏**：慢通道拖住快通道；多份同时跑 C 抢 LLM，第一份完整结果更晚；人可能被「审核中」报告抢走，旁边已「待复核」的没人看。
2. **噪音**：Inbox 里文字问题太吵。根因不是「L 不够勤快」，而是 C 在自由发现、L 对 C 根本没开庭。无原文的幻觉、以及「原文真实但判断错误」都会进待办。

### 1.3 目标

1. **完成即入队（Inbox）**：一份报告必须 U/B +（若开启）C +（若开启）L 都结束后，问题一次性入库，状态变为「待复核」，才进入工作台待确认队列。打满整批：不因 Inbox 已有待确认而暂停慢通道。
2. **跨报告限流、报告内并行**：同一份报告里 C 与 U/B 同时开（C 不依赖勾稽结果）；全场同时跑 C 的报告数为 1；C 一结束即释放名额，本份跑 L 的同时下一份可以开 C。
3. **工作台只拉 Inbox**：自动打开与「下一份」只指向「待复核」，不自动打开「审核中」。
4. **文字项证据/判决**：C 负责按清单找证据（必须有能在正文命中的 quote）；L 负责判决；**仅 L `confirmed=true` 的文字项进入 Inbox 待办**（L 关闭时的例外见 §4.3）。
5. **两期落地**：第 1 期先打通闸门（quote + L 真正复核 C）；第 2 期把 C 从自由发现改为清单是/否。

### 1.4 非目标（本规格明确不做）

- 问题列表在人工确认过程中追加（分波上桌 / 两轮人工确认）。
- 按 Inbox 深度暂停 C/L（看板 WIP）；本规格选择打满整批。
- 新报告状态（如「数值已完成」）、新表、新迁移。
- 独立 C/L worker 进程（继续留在现有审核进程；按需 L worker 不动）。
- 按「最短报告」插队；跨进程重启的严格 FIFO。
- 长章节分块补漏、通道 L discover 补漏（漏报不是本期优先级）。
- 重做 C 配置表结构或 Rules「文字审核」页信息架构。
- 复活通道 A。

## 2. 已确认的决策

| # | 决策 | 结论 |
|---|------|------|
| 1 | 人工何时看问题 | 整份通道结束后一次性上桌；不中途变长 |
| 2 | 日常场景 | 一批多份 |
| 3 | Inbox 已有待确认时慢通道 | 打满整批，不暂停 |
| 4 | 同报告内 C 与 U/B | 必须并行；C 不等勾稽 |
| 5 | 跨报告 C 并发 | 全场 1 |
| 6 | L 与下一份 C | 重叠：C 结束即放名额 |
| 7 | 文字误报策略 | C 找证据、L 做判决；不把 C 当自由投诉箱 |
| 8 | 进 Inbox 的文字项 | L 开启时仅 `confirmed=true`；`false` / `null` / 超时未复核均不入库 |
| 9 | UFA | 继续无条件绕过 L，勾稽问题照常入库 |
| 10 | 失败 | C/L 失败不堵队；数值结果仍可待复核 |
| 11 | 低置信度降 info | **不是**进 Inbox 的主闸；第 1 期不靠「低于阈值丢弃」替代 L 判决 |

## 3. 架构

```
一批报告（提取可并行，现有提取槽位不变）
        │
        ▼
每份 run_audit_pipeline
  ├─ U/B：独立信号量，并发上限 3，只包数值通道
  ├─ C：独立信号量，并发上限 1，只包 run_text_audit（含交叉审核）
  │     同一份上 U/B 与 C 用 gather 并行，两把锁禁止嵌套，避免死锁
  ├─ 原文闸门：丢掉无 quote / quote 未命中章节正文的 C 候选
  ├─ L：不占 C 名额；对 C 候选即使没有 Rule 行也要复核
  └─ persist 一次 → status=待复核 → Inbox
        │
        ▼
工作台只取 待复核（created_at 升序）
提交复核成功 → 打开下一份待复核
```

C 名额与 L 重叠：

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
| 数值 | 3 | 仅 `_run_numeric_subtask`（U+B） | U/B 结束（含跳过/失败） |
| 通道 C | 1 | 仅 `_run_text_subtask` 中实际调用 `run_text_audit` 的区间 | C 结束（含跳过/失败）。**L 不持有此锁** |

同一份报告：`numeric_task` 与 `c_task` 并行 `gather`，各自内部 acquire 自己的锁，**禁止**数值锁内再 acquire C 锁（嵌套会死锁）。

C 关闭或无 `LLM_API_KEY`：不 acquire C 锁，走现有 skipped 路径。

不另设「在途管线数」上限：重活已被 U/B=3 与 C=1 限制。同进程排队顺序依赖 `asyncio.Semaphore` 等待队列，不保证跨重启 FIFO。

### 4.2 单份阶段顺序

1. 提取（本规格不改提取本身；`audit_only` 仍跳过提取）。
2. `gather(U+B, C)`。C 需要的是章节文本，不需要 U/B 结果。
3. 对 C 产出做原文闸门（§5.1）。
4. 若 L 有效（`audit_channel_l_enabled` 为 true **且** 请求 `llm_review=true`，与既有双闸一致）：`run_filter_for_pipeline`。
5. 按 §5.3 过滤后 **一次** `persist_pipeline_issues`（diff/replace 语义不变）。
6. `report.status = "待复核"`，`complete_task`，写 `AuditSession.robot_verdict`。

### 4.3 通道关闭

- **C 关**：不抢 C 名额；U/B →（可选 L，仅作用于非 C 候选）→ 入库 → 待复核。无文字候选。
- **L 关**：不跑 filter。C 候选只过原文闸门后入库（与 2026-07-24「关 L = 不复核但保留」一致）。此时没有判决官，**允许文字项进 Inbox**，否则关 L 会让文字问题全部消失。
- **U/B 关**：维持现有跳过行为。

## 5. 文字证据/判决链

作用域：**仅** `issue_source=ai_audit`（通道 C）。`data_validator` / UFA（`UFA-` 规则码）维持 2026-07-29 既有 L 语义：UFA 绕过；`confirmed=false` 不入库；`confirmed=null` 保留为未复核。

### 5.1 原文闸门（C 之后、L 之前）

对每条 C 候选：

1. 取 `quote`（JSON 字段；若只写在 description 的「原文引用:」后缀，闸门须能解析出同一字符串）。
2. 规范化：Unicode 空白折叠为单空格、去首尾空白。章节 `full_text` 做相同规范化。
3. **丢弃**若：quote 为空、规范化后长度小于 8 个字符、或规范化 quote **不是**规范化章节正文的连续子串。
4. 丢弃的候选不进 L、不入库；日志记计数（`dropped_no_quote` / `dropped_quote_mismatch`）。

不做模糊匹配、不跨章节找 quote。

### 5.2 第 1 期：L 必须复核 C

修改管线 filter 路径（`run_filter_for_pipeline` → `_review_candidates` → `_compute_one`）：

- UFA 规则码：仍绕过，返回保留。
- **`issue_source=ai_audit` 或 `rule_code` 以 `TEXT-` 开头**：即使 `rule_map` 无记录，也必须调用 LLM filter。`IssueCandidate.issue_source` 在进入 L 之前已由通道 C 打上 `ai_audit`（见 `audit_pipeline` 现有构造）。`rule_description` 在第 1 期用候选 `title` + `description`（截断到现有 filter prompt 预算内），不得再走「无 Rule 则保留」。
- 其他来源无 Rule 行：维持今日「不复核、保留」。

L 开启时，对上述 C 候选：

| L 结果 | 入库 |
|--------|------|
| `confirmed=true` | 入库，`ai_suggestion` 为判决理由（沿用现有前缀规则） |
| `confirmed=false` | **不入库**（与今日管线 `None` 跳过一致） |
| `confirmed=null` / 超时 / 未复核 | **不入库**（覆盖 2026-07-29 对 **C 候选** 的 `on_confirmed_null=keep_unreviewed`；非 C 候选不改） |

这是「宁可漏、不可吵」在 L 开启时的强制解释。

### 5.3 第 2 期：C 改为清单是/否

清单权威源（只读现有表，不改 schema）：

- `text_audit_rule.rule_type = section_requirement` 且 `enabled=true`（含报告类型覆盖合并，沿用 `text_audit_config_service` 快照）。
- `text_audit_rule.rule_type = banned_word` 且 `enabled=true`。

`rule_type=dimension` **只作分类标签**，不再作为「按维度自由发现」的入口。第 2 期 pipeline 不得再要求模型「列出本章所有问题」。

**每章一次 LLM**（避免「章节 × 清单条数」打爆耗时）：prompt 输入该章正文（仍受 `section_max_chars`）+ 本章适用清单条目（code、name、content）。输出每条：`{code, violated: bool, quote, confidence}`。仅 `violated=true` 的条目成为 C 候选，再走 §5.1 与 §5.2。

交叉审核（`TEXT-CROSS-001`）：仍一次全文交叉调用；产出同样必须带 quote，并走原文闸门与 L。不得恢复自由发挥式交叉投诉。

**禁用词**：能用字面/正则在章节正文命中则**不经 C 的 LLM**，直接生成带匹配片段为 quote 的候选，再交给 L 判决（否定句、引用法规等语境由 L 否决）。正则在规范化后的正文上匹配；一条禁用词多次命中可合并为一条候选（quote 取首处命中，description 注明次数）以免刷屏。

候选 `rule_code` 第 2 期改为清单 `code`（稳定、可进 L 的 `rule_description` 用该行 `content`），不再使用 `TEXT-{dimension}-{section}`。

### 5.4 与按需 L 的边界

本规格只改**管线** `trigger=pipeline` 的 C 候选是否入库。按需 L 对已落库 issue 的「疑似误报」前缀、不改 status，维持 2026-07-29 §5.1。不要让按需路径套用「null 不入库」（已落库无法适用）。

## 6. 工作台 Inbox

### 6.1 `GET /reports/current-auditing`

语义改为：**只返回 Inbox 队头**。

- 在数据权限内，`status == "待复核"`，`order_by(Report.created_at.asc())` 取第一条。
- **不再**回退到「审核中」。没有待复核时 `report_id` 为 `null`。
- 路径与响应形状不变，避免前端新 API。

### 6.2 打开与切下一份

- 工作台无 `reportId` 时仍调 `getCurrentAuditingReport`；空则保持现有空态/最近查看，但**不得**把「审核中」当当前任务打开。
- `handleSubmitReview` 成功后再次请求该接口：有下一份则路由跳到该 `reportId`；否则留在当前页并 toast 提示 Inbox 已空。

### 6.3 展示

- 进 Inbox 的文字项已是 L 成立项，默认列表**不过滤掉 info**（避免人找不到已入库项）。
- `GET /reports/{id}` 的 `ReportOut` 增加可选字段 `audit_verdict: str | None`：取该报告**最近一次** `AuditSession.robot_verdict`（按 `started_at` 降序）。无 session 则为 `null`。无新表、无迁移。前端 `mapReport()` 映射为 `auditVerdict`，工作台用它做横幅。
- C/L 部分失败时，`audit_verdict` 文案：
  - C 失败或跳过且无文字入库：`审文完成，待人工复核；文字审核未完成，发现 {n} 个问题`
  - L 失败且 C 因此未判决入库：`审文完成，待人工复核；LLM 复核未完成，文字问题未纳入待办，发现 {n} 个问题`
  - 正常：`审文完成，待人工复核，发现 {n} 个问题`（可保留现有句式）

不改问题面板的 U/B 分类与高亮行为。

## 7. 失败、重启与进度

- C 异常：与今日相同，不使整份 pipeline 失败；数值候选仍进入后续 L（按其来源规则）与 persist；C 锁必须在 `finally` 释放。
- L 异常：不使 pipeline 失败；C 候选因未获 `confirmed=true` **不得**入库；U/B（含 UFA）仍入库。
- 进程重启：继续 `resume_interrupted_pipelines` 重投「审核中」；C 名额重新排队，不恢复中断前的精确队列顺序。
- 任务进度 extra 继续使用 `subtask_numeric` / `subtask_text` / `llm_review`，补充 `status: completed | skipped | failed`；C 闸门丢弃计数可写在 `subtask_text` extra，非必须展示。

## 8. 测试

后端（优先 mock LLM，断言调用次数与入库集合）：

1. 三份并行进入审核：任意时刻 `run_text_audit` 进行中的报告数 ≤ 1；U/B 可与等待 C 的报告重叠。
2. 报告 1 的 C 结束后、L 尚未结束时，报告 2 的 C 已开始（用可控的 fake sleep 证明重叠）。
3. `POST /reports/{id}/audit` 与 `run_audit_with_limit` 共用同一把 C 锁（两入口交错启动，C 仍 ≤ 1）。
4. 全部通道结束后才出现 `AuditIssue` 且 `status=待复核`；中途查询不得看到半包 C 问题。
5. 无 quote / 短 quote / quote 不在该节正文：不调用该条的 L 项、不入库。
6. `TEXT-*` 且 `Rule` 表无记录：L 仍被调用；`confirmed=true` 入库，`false` 与 `null` 不入库。
7. UFA 候选不经 L 否决仍入库。
8. `data_validator` 在 `confirmed=null` 时仍入库（回归：C 的 null 策略不泄漏到 B）。
9. L 关闭：有合法 quote 的 C 候选入库；不调用 filter。
10. C 抛错：报告仍待复核，数值问题在，`robot_verdict` 含「文字审核未完成」；后续报告的 C 能获取名额。
11. C 关闭：不 acquire C 锁（可用锁上的探测或 mock），U/B 完成后待复核。
12. 第 2 期：模型输出的 `code` 不在本章清单集合内则丢弃；禁用词只走正则证据、不进入该章 LLM 的清单输入（该章仍可为 `section_requirement` 调用一次 LLM）；L 仍复核禁用词候选。

前端：

1. `current-auditing` 在同时存在「审核中」「待复核」时返回待复核（且为 `created_at` 更早者）。
2. 提交复核成功后请求下一份并切换路由；Inbox 空则不跳转。
3. `getReport` 映射 `auditVerdict`；值为「文字审核未完成」类文案时工作台显示横幅。

## 9. 实施切分

| 期 | 内容 | 完成标准 |
|----|------|----------|
| 1 | 拆信号量；Inbox API/提交下一份；原文闸门；L 复核无 Rule 的 C；C 在 L 开启时仅 true 入库 | §8 用例 1–11（不含 12） |
| 2 | 清单是/否 + 禁用词正则证据 | §8 用例 12 + 第 1 期回归 |

第 1 期即可启用 C+L 进 Inbox；第 2 期降低「真原文、错判断」类剩余噪音。

## 10. 风险与护栏

- **L 误杀真问题**：接受，因本期优先降噪；人工仍可在正文里发现，不在本规格做 discover。
- **关 L 后文字复吵**：文档与能力中心开关说明须写明：关 L 则只剩 quote 闸门。
- **第 2 期清单不全**：表现为漏报，已接受；用配置表补条目，不恢复自由发现。
- **C 锁饥饿**：单份 C 卡死 15+ 分钟会堵住整批文字通道；维持现有章节超时/重试，超时后必须释放 C 锁。
