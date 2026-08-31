# 审核 Inbox 节奏 + 文字证据/判决链 — 设计规格**评审补丁**

- 日期：2026-08-29
- 状态：待确认（评审产出，未落地）
- 被评审文档：`2026-08-29-audit-inbox-cadence-and-text-verdict-design.md`
- 前置规格：`2026-07-24-audit-channel-toggles-design.md`、`2026-07-29-channel-l-robot-skills-design.md`、`2026-07-30-channel-c-configurable-rules-design.md`、`2026-08-04-memory-module-design.md`
- 评审范围：对照原始需求「①协调各通道审核节奏、审完进工作台供人工确认 ②降低模型审核误报」，逐条核实规格对现状的描述是否属实
- 证据约定：本文所有 `file:line` 均已逐条打开源码核实，未采信转述
- 修订记录：v1 初版评审 → **v2 经 fable 反驳后收敛**（见 §2.2）。v2 撤回了 v1 中超出规格自定范围的判断

## 0. 结论摘要

| 维度 | 判定 |
|------|------|
| 需求 ① 覆盖度 | **准确**。拆信号量、Inbox 只取「待复核」、提交后拉下一份 —— 三处都对症 |
| 需求 ② 覆盖度 | **在自定范围内完整**。quote 闸门 + L 开庭 + 清单收敛，覆盖了本期承诺的降噪手段 |
| 现状描述（§1.1 五条） | **逐条属实**，可放心作为设计前提 |
| 事实口径修正 | **1 处**：§4.1「全场 C 并发 = 1」在 4 worker 下实为「每进程 1、全局 4」 |
| 可观测性补丁 | **3 项**：L 超时丢弃计数、Inbox 在审数、quote 阈值先测后定 |
| 第 1 期前置 | **1 项**：工作台人工判决按钮（非当前故障，见 §2.1） |

**一句话**：规格本身站得住，本期只需修正一处并发口径表述，并补上三处可观测性（否则「C 今天一个问题都没报」无从排查）。

---

## 1. 核实清单

### 1.1 §1.1 五条现状 —— 逐条属实

| 规格原文要点 | 证据 | 判定 |
|---|---|---|
| 同一份报告内 `gather(U+B, C)`，然后对全部候选跑 L，最后才 persist | `audit_pipeline.py:822-825`（gather）、`:853`（L 跑 `issue_candidates = numeric + text`）、`:905`（persist）、`:908`（`status="待复核"`）、`:918`（commit） | ✅ |
| `_MAX_CONCURRENT_AUDITS=3` 包住**整段** pipeline；手动入口不走该信号量 | `extraction_pipeline.py:21` 定义、`:90-98`；`reports.py:594-598` 直接 `add_task(run_audit_pipeline, …)` | ✅ |
| 工作台 `current-auditing` 优先「审核中」、其次「待复核」，两者均 `desc` | `reports.py:270-278` | ✅ |
| L 在候选无 `Rule` 记录时直接保留、不调 LLM；C 的 `rule_code` 不在 `Rule` 表中 | `channel_l_runtime.py:443-445`；`text_auditor.py:271` `f"TEXT-{dimension.upper()[:3]}-{section_id}"` | ✅ |
| C 按章自由发现、超 6000 字截断、低置信度降 info 仍入库 | `text_auditor.py:43, 113`；`audit_pipeline.py:270, 802`；阈值 0.6 见 `text_auditor_config_service` | ✅ |

§5.1 的隐藏前提也成立：quote 已写进 description 后缀 `原文引用:`（`text_auditor.py:265-266`），闸门「须能解析出同一字符串」可实现。

### 1.2 其余关键事实

| 事实 | 证据 |
|---|---|
| 生产为 4 worker 进程 | `docker-compose.prod.yml:44` `uvicorn app.main:app --workers 4` |
| 另有独立 `channel_l_worker` 进程（走**按需 L**，与管线不共享预算） | `docker-compose.prod.yml:52` |
| C 逐章**串行**，单章超时 120s，重试 1 次 | `text_auditor.py:113, 44, 46` |
| L 并发 5、总超时 300s、单项默认 30s、**无重试** | `channel_l_runtime.py:52-53, 278-280, 463-467` |
| UFA 无条件绕过 L | `channel_l_runtime.py:440-441` |
| `ai_suggestion` **只**来自 L 的 review_results | `audit_pipeline.py:884` |
| **`Rule` 表代码内唯一写入源是 `classification_rule_importer`，生成 `CLS-RT-*` / `CLS-FT-*` 码**；全库无 `rule` 表种子插入 | `classification_rule_importer.py:156, 189, 222` |
| 各通道产出码为 `DB-*`/`CY-*`（`db_validator.py:152, 178, 226`）、`UFA-*`（`channel_u_service.py:479`）、`TEXT-*`（`text_auditor.py:271`） | 同上 |
| 记忆块已注入 C 与 L 的提示词 | `text_auditor.py:227-228, 329-330`；`channel_l_runtime.py:132, 357` |
| 记忆钩子只在 `已修订`/`已关闭` 触发（记忆模块原设计） | `issues.py:272`；状态机 `issues.py:35, 38` |
| `submit_review` 不碰任何 issue 状态，只置报告为「已完成」+ 写 `AuditSession` | `reports.py:767-815` |
| 工作台对「有 AI 建议」的条目传 `已采纳`/`已拒绝`；前端无映射 | `AuditWorkbenchView.vue:444-445, 702-703`；`useAuditWorkbench.ts:774-776` |
| 「有 AI 建议」的判定条件是 `aiSuggestion` 非空 | `AuditWorkbenchView.vue:70-72, 440, 448` |
| 非法状态 → **HTTP 422** `INVALID_TRANSITION` | `issues.py:31, 255-257` |
| 按需 L 会给已落库 issue 写 `[通道L·疑似误报]` 前缀 | `channel_l_runtime.py:64, 1111` |
| analytics 现有 `by_status`/`by_severity`/`by_source`，无 `rule_code` 维度 | `analytics.py:394, 444, 447-450` |

---

## 2. 修正记录

### 2.1 v1 的自我修正（4 处）

| # | v1 说法 | 修正后 |
|---|---------|--------|
| 1 | 「有 AI 建议的问题（即 C/L 产出的全部）都点不动」 | 触发条件是 `ai_suggestion` 非空。准确范围：**经 L 复核且 `ai_suggestion` 非空的条目**（今天是按需 L 标注过的；第 1 期后覆盖全部 C 项） |
| 2 | 「8 章就是半小时量级」 | 是**最坏情况**（每章都撞 120s 且都重试 = 8×240s），非典型值。15 分钟的构成尚无埋点数据 |
| 3 | 「无误报率度量」 | 过强。analytics 已有 `by_status`/`by_severity`/`by_source`，缺的是按 `rule_code` 的分组与人工驳回率 |
| 4 | L 超时「30 候选 → 180s → 逼近 300s」 | 示意值，候选数取决于报告 |

### 2.2 v1 中超出规格范围的判断（fable 反驳，6 条 → 认 5 条、部分保留 1 条）

| # | fable 意见 | 认定 | 处置 |
|---|-----------|------|------|
| 1 | §6.1 排序 `desc→asc` 是有意改语义，不是「与代码冲突」 | **认**。分类错误：我在 v1 里自己也写了"改成 asc 是对的"，却把它归到冲突栏 | 降级为表述建议，不作缺陷 |
| 2 | 「今天人工判决 100% 失效」不成立 | **认，且比 fable 说的更彻底**。回查发现：`ai_suggestion` 只来自 L（`audit_pipeline.py:884`），L 的开庭条件是 `rule_map` 命中（`channel_l_runtime.py:442`），而 `Rule` 表代码内唯一写入源生成 `CLS-*` 码（`classification_rule_importer.py:156,189,222`），对不上 `DB-*`/`CY-*`/`UFA-*`/`TEXT-*` ⇒ **今天管线产出的候选全部走「无 Rule 则保留」，`ai_suggestion` 恒为 `None`，422 分支基本不可达** | 定性由「P0 必修、当前故障」降为「**第 1 期前置**」——第 1 期让 L 对 C 开庭后，C 项全部带 `ai_suggestion`，会整批落进该分支 |
| 3 | 「最大缺口是人工反馈闭环、回路是反的」是产品加码 | **认**。记忆只在 `已修订`/`已关闭` 触发是记忆模块原设计（处理完成才提炼），非本规格写漏。且把每条驳回灌进 C/L 提示词会污染记忆、还需过人工确认 | 撤回"最大缺口"定性，移入 §4 明确不做 |
| 4 | 「需求 ② 不完整」是拿更大愿景判规格 | **认**。用规格自己列进 §1.4 非目标的愿景判它不合格，会把本期撑爆 | 改为"在自定范围内完整" |
| 5 | 第 1 期按 `rule_code` 查 `text_audit_rule.content` 几乎查不到 | **认**。C 的码是 `TEXT-DIS-sec4`，配置表是 `disclosure_completeness`/`sec4`；且 `-DIS-` 只取维度前 3 字符、有损，映射不可靠 | **撤回**该补丁 |
| 6 | 章级并发 + 统一 LLM 预算是另开性能项目 | **认**。「15 分钟主要来自逐章串行」是猜测、无埋点；且与已定的「接受约 15 分钟、打满整批」正交 | **撤回**补丁，降级为 §10 风险里一句「待埋点确认」 |

---

## 3. 修订补丁

> 标注【建议】的非缺陷，可选择性采纳；其余为事实修正或可观测性补齐。

### 补丁 1 — §1.1 背景：追加现状 6–8（第 21 行后，仅列事实）

```markdown
6. **`Rule` 表的规则码与任何通道产出的码都不匹配**：代码内 `Rule` 表唯一写入源是 `classification_rule_importer`，生成 `CLS-RT-*` / `CLS-FT-*` 码（`classification_rule_importer.py:156, 189, 222`）；而通道产出的是 `DB-*`/`CY-*`（`db_validator.py:152, 178, 226`）、`UFA-*`（`channel_u_service.py:479`）、`TEXT-*`（`text_auditor.py:271`）。因此今天**管线内所有候选都走「无 Rule 则保留」**（`channel_l_runtime.py:443-445`），`ai_suggestion` 恒为 `None`（`audit_pipeline.py:884`）。这是 §5.2「L 必须复核 C」的直接前提。
7. **人工对单条问题的判决只有一条通路**：`submit_review`（`reports.py:767-815`）只置报告为「已完成」并写 `AuditSession`，**不改任何 issue 状态**；单条判决只能走 `PATCH /issues/{id}/status`。
8. **C 逐章串行**（`text_auditor.py:113`），单章超时 120s 且重试 1 次（`:44, :46`）。15 分钟的具体构成（C / L / 排队各占多少）**目前无埋点数据**，本期不对其做优化假设（见 §10）。
```

### 补丁 2 — §1.2 问题：追加第 4 条

```markdown
4. **L 有超时悬崖**：`channel_l_runtime.py:52-53` 并发 5、总超时 300s，单项默认 30s（`:278-280`）且**无重试**（`:463-467`）。候选较多时（示意：30 条 ≈ 6 波 × 30s ≈ 180s）逼近总超时，尾部一旦撞线即**批量** `confirmed=null`。按 §5.2 新规则 null 不入库 —— 超时会被静默转成「不入库」，表现为「C 今天一个问题都没报」且无从排查。
```

### 补丁 3 — §1.4 非目标：追加

```markdown
- 人工判决回流记忆（`已驳回`/`已忽略` → 记忆块）：属后续产品项，本期不做。注：记忆模块按「处理完成才提炼」设计（`issues.py:272` 仅 `已修订`/`已关闭` 触发），非本规格遗漏。
- 缩短单份报告的墙钟时间（如 C 章级并发、统一 LLM 预算）：本期接受约 15 分钟并打满整批，不做性能优化；15 分钟的构成待埋点后再议（见 §10）。
```

### 补丁 4 — §2 决策表：追加 2 行

| # | 决策 | 结论 |
|---|------|------|
| 12 | 跨进程 C 并发 | 每进程 1（`--workers 4` ⇒ 实际全局 4）；不引入外部锁 |
| 17 | L 超时丢弃 | 必须可观测：丢弃条数进 `audit_verdict` 与指标，不只进日志 |

### 补丁 5 — §4.1：修正「全场 1」的口径

表格中「通道 C」一行：`上限 1` → `上限 1（每进程）`。并替换该节末段：

```markdown
**并发口径修正**：生产为 `uvicorn --workers 4`（`docker-compose.prod.yml:44`），`asyncio.Semaphore` 是**进程内**的，因此「跨报告 C=1」的实际语义是 **每进程 1、全局 4**。文档不承诺进程级以上的限流；若后续需要严格全局限流，须引入外部锁（Postgres advisory lock / Redis），本期不做。

另：`channel_l_worker`（`docker-compose.prod.yml:52`）是独立进程，走**按需 L** 路径，与管线 C 不共享预算，不计入本节并发账。

不另设「在途管线数」上限：重活已被 U/B=3 与 C=1 限制。同进程排队顺序依赖 `asyncio.Semaphore` 等待队列，不保证跨重启 FIFO。
```

### 补丁 6 — §5.1：quote 阈值先测后定【建议】

替换第 3、4 点：

```markdown
3. **丢弃**若：quote 为空、规范化后长度小于 `QUOTE_MIN_CHARS`、或规范化 quote **不是**规范化章节正文的连续子串。
   `QUOTE_MIN_CHARS` 初值 8。**建议**：上线前先以「只记日志不丢弃」模式跑一批，得到 `dropped_no_quote` / `dropped_quote_mismatch` 的分布后再开闸门，避免阈值拍脑袋。
4. 丢弃的候选不进 L、不入库；日志须**保留原始 quote 与章节 id** 以便复核，避免模型轻微改写（标点、数字格式）被静默误杀。
```

### 补丁 7 — §5.2：超时丢弃必须可观测

表格（L 结果 → 入库）后追加：

```markdown
**超时悬崖护栏**（`channel_l_runtime.py:52-53, 278-280, 463-467`）：候选较多时尾部会批量撞 300s 总超时得到 `confirmed=null`，按上表即整批静默不入库。因此：

1. 「因未复核（`null`/超时）而丢弃」的条数**必须**进入 `audit_verdict` 与指标，不得只写日志（文案见 §6.3）。
2. 本期**不**调整 L 的并发/超时参数、不做去重限流 —— 那些属性能优化，另议。
```

### 补丁 8 — §6.1：响应体扩展计数【建议】

```markdown
- 在数据权限内，`status == "待复核"`，`order_by(Report.created_at.asc())` 取第一条。（注：现网两个查询均为 `created_at.desc()`，`reports.py:273, 278`；此处改为 `asc()` 是**有意的语义变更** —— Inbox 是队列，应 FIFO。）
- **不再**回退到「审核中」。没有待复核时 `report_id` 为 `null`。
- 路径不变；**建议**扩展两个可选字段（前端向后兼容）：
  - `pending_review_count: int` —— 数据权限内 `status == "待复核"` 的报告数；
  - `in_progress_count: int` —— 数据权限内 `status == "审核中"` 的报告数。
  **理由**：§2 决策 3 选择「打满整批不暂停」，Inbox 空时若不返回在审数，人工无法判断是「真的审完了」还是「还在路上」。
```

### 补丁 9 — §6.3：追加一条 verdict 文案

```markdown
  - L 部分超时/未复核导致 C 项被丢弃：`审文完成，待人工复核；{m} 条文字问题未获复核未纳入待办，发现 {n} 个问题`
```

### 补丁 10 — §8：追加测试用例

```markdown
后端：
13. L 总超时：构造候选数使尾部撞 300s，断言丢弃条数出现在 `audit_verdict` 且等于未 finalize 的候选数。
14.（**第 1 期前置**，非当前回归）工作台对有 AI 建议的条目点「拒绝」：后端收到的是 `已驳回` 而非 `已拒绝`，返回 200。（回归 `AuditWorkbenchView.vue:444-445`）

前端：
4. `current-auditing` 返回 `in_progress_count > 0` 且 `report_id` 为 `null` 时，工作台显示「还有 N 份在审核中」，而非空白完成态。（随补丁 8 取舍）
```

### 补丁 11 — §9 实施切分：新增「前置」行

在表格第 1 期前插入一行：

| 期 | 内容 | 完成标准 |
|----|------|----------|
| **前置** | 工作台人工判决按钮修复：`已采纳`/`已拒绝` → `已确认`/`已驳回`（`AuditWorkbenchView.vue:444-445, 702-703`）。**非当前故障**：今天 `ai_suggestion` 恒为 `None`，走的是合法按钮；第 1 期让 L 对 C 开庭后，C 项全部带 `ai_suggestion`，将整批落进该分支 | §8 用例 14 |

两期划分维持原样，不引入 1a/1b 拆分。

### 补丁 12 — §10 风险：追加

```markdown
- **L 超时导致文字问题静默消失**：不只是「误杀」，是超时。护栏见 §5.2；指标必须可见，否则表现为「C 今天一个问题都没报」且无从排查。
- **quote 闸门误杀**：建议先测后开（§5.1-3），避免把「真原文、模型轻微改写」的项静默丢掉。
- **15 分钟的构成未知**：本期按「约 15 分钟」设计并打满整批。若后续要压缩，须先埋点拆出 C / L / 排队三段耗时，再决定是否做章级并发或统一 LLM 预算 —— 本期明确不做。
```

---

## 4. 明确不做（已撤回，勿重复提出）

以下为 v1 提出、v2 撤回的判断，记录理由以免后续重复讨论：

| 撤回项 | 撤回理由 |
|--------|---------|
| 人工判决回流记忆（`已驳回`/`已忽略` → 记忆块） | 产品加码。记忆模块按「处理完成才提炼」设计，非本规格遗漏；且未经筛选地灌入提示词会污染记忆 |
| 按 `rule_code` 统计驳回率 / 误报率度量 | 产品加码。analytics 已有 `by_status`/`by_severity`/`by_source`，`rule_code` 维度属下一期清单调优的输入 |
| 第 1 期按 `rule_code` 回查 `text_audit_rule.content` 供 L 判决 | 第 1 期几乎查不到（`TEXT-DIS-sec4` vs `disclosure_completeness`/`sec4`），会静默回退到第 1 期既有方案；待第 2 期 `rule_code` 改为清单 code 后再议 |
| C 章级并发 + 统一 LLM 调用预算 | 等于另开性能项目。「15 分钟主要来自逐章串行」无埋点支撑，且与「接受约 15 分钟、打满整批」的既定决策正交 |
| L 候选去重 / 限量 / 严重度截断 | 属性能治理，本期只做可观测 |
| 1a/1b 拆分、把人工闭环提前为独立期 | 人工闭环已撤回，拆分失去依据 |

---

## 5. 待确认

1. 【建议】三项（补丁 6 quote 先测后定、补丁 8 `in_progress_count`、补丁 10 前端用例 4）是否采纳。
2. 补丁 11 的「前置」是否并入第 1 期，还是作为独立缺陷单另开。

## 6. 落地方式

本补丁为**展示用**，未修改被评审文档。确认后按第 3 节补丁编号逐条应用到
`2026-08-29-audit-inbox-cadence-and-text-verdict-design.md`，应用完将本文状态改为「已合并」。
