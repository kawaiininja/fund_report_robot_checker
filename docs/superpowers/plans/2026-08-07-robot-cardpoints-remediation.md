# 审文机器人卡点打通 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 打通审文机器人本地按需通道 L（worker）、消除误导意图/chips、统一报告问题统计口径，并在一期边界内扩展 UFA 失败问题的机器人排查证据质量——不把「对话触发主流水线」纳入一期。

**Architecture:** 分四阶段独立可合并：Phase 0 运维面（compose profile / 本地启动命令 + poll **与最终 chunk** 诚实失败文案 + 能力中心提示；health queued-age 可砍）；Phase 1 体验消歧（quickChips、`is_channel_l_intent` 收紧、能力中心/空态文案）；Phase 2 统计口径（**默认方案 B 标注**；仅 spike 通过后可升方案 A 近似对齐）；Phase 3 排查扩源（UFA failed + `highlight_pos.recon.ruleCode` / address 优先证据，文本/L/manual 仍非目标）。

> **对抗审查修订记录**  
> - **R1 ITERATE → 已吸收：** P0 chunk 闭环意图；Method A 场景分流；Phase2 默认 B + skip≠UFA skipped；P3 `highlight_pos.recon.ruleCode`；diary/data_query/health 默认 skip。  
> - **R2 ITERATE → 已吸收：** `_poll_run`→`_flow_start_confirmed` **结构化 reason 契约**（禁靠解析 message）；§6 PR-A 含 confirmed chunk；P2-T1 双路径（启发式 + LLM report_issues）标注进 **chunk**；补 running-cap 单测建议。  
> - **GPT 外审（2026-08-09）→ 已吸收（去夸大）：**  
>   - **A1 必补：** `queued_stale` 复合判据 = 超时 ∧ 无存活 running/lease（防 worker 忙误报「请启动 worker」）；文案分「无人认领」vs「前方排队」。  
>   - **A2 登记：** 孤儿 queued 无清理出口 + 堵 `ChannelLConflict`；一期默认 YAGNI（§4），禁止在无 A1 时「文案后立刻 cancel」。  
>   - **A3 仅升 A：** P2-T0 锁定 run 选取（`created_at`，无 `finished_at`）+ 去重键 `scope:ruleCode`。  
>   - B1 计时起算 / B2 SSE 断连局限 / B3 lease 窗口说明；C2 路由顺序约束；D1 recon_results 上限；E1 可断言意图行；F1 evidence 统一 `tmp/evidence/`。  
> - **GPT 外审二轮（2026-08-09）→ 已吸收：** P0-T3 一期锁定 `created_at` 计时（`queued_since` 降级后续，免改 runtime/worker）；意图矩阵「通道Ｌ复核」改为弱词+共现标注（非 NFKC）；`queued_busy` 验收写明须两份不同报告。
> - **P3-T2.3 补齐（2026-08-09）：** 点名 rule_code、无 audit_issue → `assemble_recon_only_pack` 临时证据包诊断（仅勾稽证据、不回写 `ai_suggestion`、不建诊断标记、chunk 含「未绑定问题单」）；P3-T2 验收补对应行。

**Tech Stack:** FastAPI + SQLAlchemy + pytest（后端）；Vue 3 + Pinia + Vitest（前端）；Docker Compose；既有 SSE（`thinking`/`chunk`/`done`/`channel_l_progress`/`channel_l_done`）。

**相关文档 / 既有 plan：**
- `docs/agents/capability-modules.md` §5b / §7（Robot ≠ 主审核引擎；按需 L 依赖独立 worker）
- `docs/superpowers/plans/2026-08-02-issue-triage-via-robot.md`（排查首期仅 `rule`/`data_validator`）
- `docs/superpowers/plans/2026-08-03-capability-center.md`（能力中心双 L 开关）
- Explorer 结论（本 plan 背景，2026-08-07）：本地无 `channel-l-worker` 为 P0；「复核」劫持 / 双口径统计 / 排查证据弱为 P1

---

## 1. 目标与非目标

### 1.1 一期 Must have

- [M1] 本地开发可启动并跑完 Channel L 按需任务（`trigger=robot|api` 的 `queued` → worker 认领 → 终态），不再假进度卡死。
- [M2] 无存活 worker（台账中无 `running` 且 `lease_until` 未过期的 ondemand 行）且本 run 长时间 `queued` 时，SSE 明确「无人认领 / 请启动 channel-l-worker」；**worker 忙导致排队**时不得使用「请启动 worker」文案（改「前方有任务排队」或继续等待）。
- [M3] `quickChips` 只暴露已支持能力；能力中心/空态说明「机器人不是一键审核」。
- [M4] 裸「复核」不再劫持排查/统计；需与通道 L / 报告 / 审一遍等共现才走 L。
- [M5] 无面板 `issue_stats` 时统计口径诚实可测：**默认方案 B**——降级文案强制含「不含面板 UFA 合成项」；仅当 Phase 2 Task 0 spike（≤0.5d）书面锁定后，才升级方案 A（actionable UFA 近似对齐，非像素级复刻）。禁止开写时 A/B 悬空。
- [M6]（Phase 3）机器人可对 UFA failed 类问题做排查：真实 `audit_issue` / `ufa_reconciliation_result` 证据；证据匹配优先 `highlight_pos.recon.ruleCode` / 精确 `ufa_address`，最后才子串。

### 1.2 一期 Must NOT have（产品边界 / YAGNI）

- **不把「对话触发 `run_audit_pipeline` / `POST .../audit`」纳入一期**——与 `capability-modules.md` §7「Robot 不是主审核引擎」一致；一期只做话术消歧 + 引导去工作台/上传后自动审。
- 不做 Redis 进度推送重做（继续 DB `progress` JSONB 轮询）。
- 不做排查→自动修规则 / 自动改稿闭环。
- 不做文本通道（`ai_audit`）/ 通道 L 产出（`channel_l`）/ manual 问题排查扩源（明确 Phase 4 或永不做）。
- 不做 thinking 气泡完整产品化（可选小补丁见 §4；默认不做）。
- **日记 fund scope / data_query「今天/本周」/ health queued-age：默认 Out of scope skip**（M1–M4 不依赖）；仅在对应 Phase 剩余工时充足时可选做。
- 不做新审核引擎、不做新 SSE 事件类型（除非 Phase 0 证明现有 `channel_l_progress.message` 无法承载诚实失败文案——优先复用 message 字段）。

### 1.3 Phase 后续可选（单独评估，不进本 plan 任务）

- 「帮我审核」→ 调用既有 `POST /api/reports/{id}/audit`（或等价入口），仅编排+权限，不做新引擎。
- 文本 / L / manual 排查扩源；修复闭环；thinking 展示。

---

## 2. 现状锚点（执行前勿再探一圈）

| 卡点 | 位置 | 现状 |
|------|------|------|
| P0 无本地 worker | `docker-compose.yml` 仅 api/postgres/redis；`docker-compose.prod.yml:46-63` 有 `channel-l-worker` | 按需 `start_run` 只写 `queued`；API 永不执行 |
| P0 poll 假进度 | `robot_channel_l_tools._poll_run` ~L594-656；封顶文案「任务仍在执行」 | worker 缺失时仍像在跑 |
| P0 产品边界 | 无 robot→`audit_pipeline` 钩子 | 符合 §7；一期只消歧 |
| P1 复核劫持 | `robot_service._CHANNEL_L_HINTS` L289；`robot.py` chat 顺序 L187-198 先于 triage | 裸「复核」进 L |
| P1 双口径 | 面板：`useAuditWorkbench`→`issue_stats`（含 UFA 合成）；降级：`robot._db_issue_stats` L135-152 仅 `audit_issue` | 无面板时对数不上 |
| P1 排查源 | `TRIAGE_SUPPORTED_SOURCES = {rule, data_validator}`；前端 `issuesViewTriage.ts` 镜像 | Channel U 落库多为 `data_validator`，但面板合成 UFA 与证据子串弱 |
| P1 证据 | `issue_triage_service._match_field_values` L80-104 | `ufa_address`/`label` 子串匹配 title+description |
| P1 开关 | 流水线 L fail-closed；按需 L fail-open（`read_ondemand_enabled`） | 能力中心双开关已暴露 |
| P2 chips | `RobotChatPanel.vue` L174-179 | 「净值增长率是否异常？」「检查持仓披露合规性」误导 |
| P2 日记 | `robot.py` `robot_diary` ~L34-102 | 无 fund/data-access scope |
| P2 thinking | `stores/audit.ts` `case 'thinking': break` | 事件丢弃 |

本地 worker 启动命令（文档必须写清；**场景分流**）：

```bash
# 方式 A（推荐 / 必写）：独立容器 postgres（docker start audit-postgres）+ 本地 uvicorn
# 必须用本机 .env 的 DATABASE_URL；compose profile worker 连的是服务名 postgres，接不上此场景
cd backend && python -m app.workers.channel_l_worker

# 方式 B：compose 全家桶（api+postgres+redis 均由同一 compose 拉起）时才用 profile
export POSTGRES_USER=audit POSTGRES_PASSWORD=auditpwd123 JWT_SECRET=dev-secret-change-in-production
docker compose --profile channel-l up -d channel-l-worker
```

**P0 验收默认按方式 A**（与 AGENTS Quick Reference「优先复用 audit-postgres」一致）；方式 B 仅作 compose 用户可选路径。

---

## 3. 分阶段实施

### Phase 0 — 运维打通（0.5–1d）

**目标：** 本地按需 L 能跑完；失败诚实；文档/健康面可发现 worker 依赖。

**改动文件（预期）：**
- `docker-compose.yml` — 增加可选 `channel-l-worker`（建议 `profiles: ["channel-l"]`，镜像 prod L46-63，但 `APP_DEBUG=true` / 源码挂载与 api 一致）
- `AGENTS.md` Quick Reference — 本地启动 worker 命令 +「按需 L 必开」
- `docs/agents/capability-modules.md` §5b/§7 — 补齐 triage / 按需 L / worker 依赖（文档已 stale）
- `backend/app/services/robot_channel_l_tools.py` — `_poll_run` **与** `_flow_start_confirmed` 无终态分支：诚实「未被认领」文案
- `frontend/src/views/CapabilityCenterView.vue` — 按需 L 开关旁提示「需独立 worker」
- （可选可砍）`backend/app/main.py` `/api/health` — `channel_l_ondemand_oldest_queued_age_sec`（仅 `trigger in (robot, api)`）
- Tests: `backend/tests/test_robot_channel_l_sse.py`、`backend/tests/test_channel_l_worker.py`（既有 claim 测保留）

**风险：**
- compose profile 被误当成默认 always-on → 用 profile 避免强依赖 LLM 的本地 compose 变慢。
- **误报「请启动 worker」：** 单副本 worker 串行执行时，后续 run 合法 queued 可远超 30s，且 queued 行 `progress` 本就为空——**禁止**仅用「queued + progress 空」判无人认领（见 P0-T3 复合判据）。
- 前端 `audit.ts` 将 `channel_l_progress` status 写死为 `running`：文案诚实后 badge 仍可能显示「运行中」——**一期接受**；PR-B 验收创建跟踪 issue（防永久失忆）。
- **SSE 断连局限（已知，不改）：** 「未被认领」文案只在 SSE progress/chunk，不落库；`GET /channel-l/runs/{id}` 的 `RunOut` 无等价字段——断连后转 GET 看不到；PR-A 描述须登记，勿当 bug 打回。
- **lease 过期窗口：** worker 崩溃后至 `recover_stale_runs` tick 前显示「仍在执行」属有界自愈（单副本最坏 = 在途时长 + tick），勿改判据。
- health 加字段勿破坏前端假定；**默认 skip，不阻塞 M1–M2**（孤儿 queued 对 health 的「恒红」不作为一期必修理由）。

#### Phase 0 任务

- [ ] **P0-T1: docker-compose 可选 channel-l-worker**

  **Files:** `docker-compose.yml`；对照 `docker-compose.prod.yml:46-63`

  **What:**
  1. 新增服务 `channel-l-worker`：`command: python -m app.workers.channel_l_worker`，`depends_on: [postgres]`，挂载 `./backend:/app`（与 api 一致），`APP_DEBUG=true`，复用同一 `DATABASE_URL`/`JWT_SECRET`/`LLM_API_KEY`。
  2. 加 `profiles: ["channel-l"]`，避免 `docker-compose up -d` 默认拉起。
  3. healthcheck 复用 prod：`python -m app.workers.channel_l_worker --check`。
  4. 注释写明：`docker compose --profile channel-l up -d channel-l-worker`。

  **Must NOT:** 改 prod compose 行为；在 api 进程内执行 run。

  **验收：**
  - [ ] `docker compose config --profiles channel-l` 含 `channel-l-worker`
  - [ ] 默认 `docker compose config` 的 services 列表可不含该服务（profile 隔离）

- [ ] **P0-T2: 文档 — AGENTS + capability-modules**

  **Files:** `AGENTS.md`；`docs/agents/capability-modules.md` §5b/§7

  **What:**
  1. Quick Reference 增加本地 worker：**方式 A（独立 audit-postgres，必写）** + 方式 B（compose profile，仅全家桶）。
  2. 明确警告：compose worker 的 `DATABASE_URL` 指向服务名 `postgres`，与 `docker start audit-postgres` **不互通**。
  3. §7 补：路由含 triage / Channel L ondemand；明确「需 worker」；Robot ≠ 主审核。
  4. §5b 与 AGENTS 通道 L 段交叉引用，避免两处矛盾。

  **验收：**
  - [ ] 文档出现方式 A 命令，且写清与 compose profile 的适用场景
  - [ ] §7 不再只列 `data_query`/`project_qa`/`general` 三路由

- [ ] **P0-T3: 诚实失败闭环（`_poll_run` + `_flow_start_confirmed` chunk）**

  **Files:** `backend/app/services/robot_channel_l_tools.py`（`_poll_run`、`_flow_start_confirmed`）；`backend/tests/test_robot_channel_l_sse.py`；只读参考 `channel_l_worker.py`（串行认领 / lease / `recover_stale_runs`）

  **状态契约（锁定，禁止靠解析 progress message 分支）：**
  1. 新增模块级常量 `_QUEUED_STALE_SEC`（默认 30；单测 monkeypatch，如 `0.02`）。与既有 `_fast_tools` 一并 patch `_POLL_INTERVAL_SEC`，**禁止** 30s 墙钟测。文案常量（如「未被认领」关键词）建议模块级，测试引用常量而非散落硬编码中文。
  2. `_poll_run` 返回约定调整为可区分非终态原因。推荐形态（实现可等价，但必须结构化）：
     - 终态：`(terminal_status: str, None)` — 保持现有「有终态」语义供 confirmed 使用
     - 非终态：`(None, {"reason": "queued_stale"|"queued_busy"|"poll_timeout"|"poll_failures"})`  
       （当前代码非终态第二元恒为 `None`——**必须改**，否则 confirmed 无法分支）
  3. **`queued_stale` 复合判据（A1，锁定）：** 仅当同时满足才报「无人认领 / 请启动 worker」：
     - 本 run `status == "queued"` 且排队时长 ≥ `_QUEUED_STALE_SEC`
     - **且** 台账中不存在任何 `trigger in (robot, api)` 且 `status == "running"` 且 `lease_until` 未过期的行  
       （心跳在 **running 行**的 `last_heartbeat_at` / `lease_until` 上，无独立 worker 心跳表——勿新建基础设施）
     - **禁止**仅用「queued + progress 空/不变」——queued 行 progress 本就为空，单副本串行时后续 run 合法排队可远超 30s
  4. **排队计时起算（B1，一期锁定）：** 用本 run 的 **`created_at`** 起算排队时长。  
     - `recover_stale_runs` 重入队不改 `created_at`，故 requeue 后可能「偏严」更快触发阈值——但在 **A1 复合判据**下，无活 worker 时偏严仍正确报「未被认领」；有活 running 时走 `queued_busy` 而非误报启动 worker。  
     - **一期不写 `queued_since`**（写入队/重入队戳需改 `channel_l_runtime.start_run` 与 `channel_l_worker.recover_stale_runs`，超出本任务 Files；降级为可选后续）。若后续做 `queued_since`，再扩 Files 并收窄 Must NOT 为「不改 `claim_next_run` 认领逻辑」。  
     - 单测补一条：模拟 requeue（同一 run `created_at` 很旧、刚回到 queued、且无活 running）→ 仍可 `queued_stale`（文档化偏严可接受）。
  5. 若 queued 超时但存在存活 running（复合判据不满足）：`reason="queued_busy"`——progress/chunk 用「前方有通道 L 任务执行中，请稍候」类文案，**禁止**「请启动 channel-l-worker」。可继续轮询至封顶，不必提前结束 SSE。  
     **构造方法（验收/手工）：** 须对 **两份不同报告** 分别确认启动（同报告第二次会被 `ChannelLConflict` 拦下，走不到本 run `queued`）。报告 A 长任务 `running` + 报告 B 的 run `queued` 超时 → 期望 `queued_busy`。
  6. 复合判据满足 → 推 progress（「未被 worker 认领」+ 方式 A 启动命令）→ 再至多 1 次间隔后 `return (None, {"reason": "queued_stale"})`。  
     **Must NOT** 在推送文案后立刻把该 run 标 `cancelled`（未修复合判据时会误杀排队任务；孤儿清理见 §4 / 可选后续）。
  7. `running` 封顶：`return (None, {"reason": "poll_timeout"})`；连续读失败：`reason="poll_failures"`。
  8. `_flow_start_confirmed` **只按第二元 `reason`（或终态第一元）选 chunk**：
     - `queued_stale` → chunk **禁止**「仍在执行」；须含「未被认领」/启动 worker 指引
     - `queued_busy` → 排队等待文案，禁「请启动 worker」
     - `poll_timeout` / `poll_failures` → 可保留「仍在执行，请稍后查询」
     - 有终态 → 保持既有成功/失败话术
  9. progress 文案与 chunk 语义一致。

  **Must NOT:** 在 API 内执行 skill；改 `claim_next_run` / `start_run` / `recover_stale_runs`（一期不写 queued_since）；用 `message` 字符串 contains 做分支；默认改前端 badge；文案后立刻 cancel run。

  **验收：**
  - [ ] 单测：无存活 running + queued 超时 → progress + chunk 均含「未被认领」类词，**均不含**「仍在执行」
  - [ ] 单测：**有** `running` 且 lease 未过期 + 本 run queued 超时 → **不**报「未被认领」/「请启动 worker」；可为 `queued_busy` 或继续等待（fixture 可用两 report_id，不必真跑双 SSE）
  - [ ] 单测 running-cap（`reason=poll_timeout`）：chunk **仍可**含「仍在执行」（防矫枉过正）
  - [ ] 单测或注释夹具：requeue 偏严（旧 `created_at`）+ 无活 running → 仍可 `queued_stale`
  - [ ] `cd backend && pytest tests/test_robot_channel_l_sse.py -q --tb=short`

- [ ] **P0-T4: 能力中心提示（必做）；health 字段（默认 skip）**

  **Files:** `frontend/src/views/CapabilityCenterView.vue`；可选 `frontend/src/views/__tests__/capabilityCenter.spec.ts`；可选 `backend/app/main.py` health

  **What（必做）：**
  1. 能力中心「按需 L」开关旁静态提示：需独立 `channel-l-worker`；文案指向 AGENTS 方式 A 命令。

  **What（默认 skip，不阻塞 Phase 0）：**
  2. health 可选字段 `channel_l_ondemand_oldest_queued_age_sec: number | null`，仅统计 `trigger in ("robot","api")` 且 `status==queued` 的最老年龄。

  **Must NOT:** 实现完整 worker 心跳表（YAGNI）；改 fail-open/fail-closed 语义。

  **验收：**
  - [ ] 能力中心文案测或快照含 worker 提示
  - [ ] （若做 health）`GET /api/health` JSON 含新字段且只增不改旧 key

**Phase 0 验收标准（整体）：**
1. **方式 A**：本地 `python -m app.workers.channel_l_worker` + 已有 uvicorn → 机器人确认启动 filter/discover → 终态 `succeeded|partial|failed`（非永久 queued）。
2. 停 worker 后启动按需 → SSE 在阈值内出现「未被认领」类文案（**progress + 最终回复 chunk**）。
3. worker 忙碌场景：对 **两份不同报告** 分别确认（同报告会被 `ChannelLConflict` 拦截）→ 后启动且仍 queued 的那条 **不**出现「请启动 worker」（`tmp/evidence/phase0-queued-busy.txt`）。
4. 文档可复制方式 A / 方式 B 及场景分流说明。
5. PR-A 描述登记：SSE 断连后 GET 无「未被认领」文案（已知局限）。

**Phase 0 风险：** LLM key 缺失导致终态 `failed` 仍算打通（认领与执行链路通）；勿与「无人认领」混淆。PR-A 执行时顺手确认 `_PendingProposal` TTL/互斥（B4，不阻塞）；测试清单可补「同 session 连发两条 L 提议」。

**跟踪 issue（PR-B 登记，一期不修）：** 前端 `audit.ts` 将 `channel_l_progress` 的 status 写死为 `running`，诚实失败文案推送后 badge 仍可能显示「运行中」——待后续 issue 修复展示层，勿当 P0-T3 回归打回。

---

### Phase 1 — 体验消歧（0.5–1d）

**目标：** chips/意图/文案与真实能力对齐；「复核」不误伤排查与统计。

**改动文件（预期）：**
- `frontend/src/components/RobotChatPanel.vue` — `quickChips`
- `frontend/src/components/__tests__/RobotChatPanel.spec.ts`
- `backend/app/services/robot_service.py` — `is_channel_l_intent` / `_CHANNEL_L_HINTS`
- `backend/app/services/robot_channel_l_tools.py` — `_START_MARKERS` 与路由层一致（避免 classify 内仍裸「复核」乱 start）
- `backend/tests/test_robot_channel_l_sse.py`、可能 `test_robot_issue_triage_sse.py`
- `frontend/src/views/CapabilityCenterView.vue` 或 Robot 空态文案位置（面板空消息/placeholder）
- 可选小补丁：`backend/app/routers/robot.py` diary fund scope（仅当 `require_report_access` / data_access 复用成本低）

**风险：**
- 收紧过猛导致「请复核一下这份报告」进不了 L → 用共现规则覆盖「复核+报告/通道/审一遍/filter」。
- IssuesView 按钮「复核」是导航，不受影响；仅聊天文本。

#### Phase 1 任务

- [ ] **P1-T1: 替换误导 quickChips**

  **Files:** `RobotChatPanel.vue` L174-179；对应 spec

  **建议 chips（已支持能力）：**
  1. `这份报告有什么问题？`（保留，report_issues）
  2. `最近审核质量怎么样？`（data_query / 近 3 工作日）
  3. `用通道 L 复核一下`（明确 L，且含共现词）
  4. `生成今日简报`（`DAILY_BRIEF_PROMPT`）

  **Must NOT:** 保留「净值增长率是否异常？」「检查持仓披露合规性」类未实现主审能力文案。

  **验收：**
  - [ ] Vitest：chips 文本集合断言
  - [ ] `cd frontend && npx vitest run src/components/__tests__/RobotChatPanel.spec.ts`

- [ ] **P1-T2: 收紧 `is_channel_l_intent`（防「复核」劫持）**

  **Files:** `robot_service.py`；`robot_channel_l_tools.py`（`_START_MARKERS` / `looks_like_*`）；SSE 测

  **规则（锁定）：**
  1. 强命中（单独即可）：去空白 + `casefold`/`lower` 后含 `通道l` / `channell`（由 `channel l` 去空白而来）/ `审一遍`，以及 `filter`/`discover` 技能语境既有词。  
     **一期不做 NFKC 全角折叠**（`str.lower()` 只把全角 `Ｌ`→`ｌ`，不会变成 ASCII `l`，故裸「通道Ｌ」**不强命中**——可接受；若产品日后要强命中裸全角，再单开 NFKC，勿在本任务暗加）。
  2. 弱词 `复核`/`复审`：必须与下列至少一类共现才算 L 意图：
     - `通道` / `技能` / `filter` / `discover` / `审一遍` / `跑一遍` / `当前报告` / `这份报告` / `report`  
     （注：共现词「通道」匹配的是汉字前缀，**不依赖**后面的 `L/ｌ/l` 半全角。）
  3. 裸「复核」「帮我复核这个问题」→ **不**进 L 短路，落到 triage / 语义理解。
  4. `_START_MARKERS` 与路由启发式对齐：进入 L 路径后的 start 分类可保留「复核」，但 **路由层** 不得因裸「复核」进入 L。
  5. 否定守卫（「不用复核了」）行为保持：不 start。

  **验收：**
  - [ ] 单测表驱动（断言「是否进入 `handle_channel_l_chat` / `is_channel_l_intent`」，不写死下游 triage/LLM）：

    | message | expect |
    |---------|--------|
    | `复核` | 非 L（`is_channel_l_intent` False） |
    | `请复核` | 非 L |
    | `通道L复核一下` | L（强命中 `通道l` 或弱词+共现） |
    | `用通道 L 审一遍` | L |
    | `这份报告复核一下` | L（弱词+共现「这份报告」） |
    | `不用复核了` | 非 start（既有否定守卫） |
    | `帮我看看这条勾稽` | **非 L**（不调用 `handle_channel_l_chat`；下游 triage/LLM 不断言） |
    | `通道Ｌ复核`（全角Ｌ） | L（**弱词「复核」+ 共现「通道」**；非 NFKC/非强命中 `通道l`） |
    | `通道Ｌ`（裸全角，无复核） | **非 L**（一期无 NFKC；锁定此行为） |
    | `channelL审一遍` / `Channel L 复核` | L（去空白 + 大小写 → 强命中 / 弱词+共现） |

  - [ ] `pytest tests/test_robot_channel_l_sse.py tests/test_robot_issue_triage_sse.py -q --tb=short`

- [ ] **P1-T3: 能力中心 / 空态文案 — 机器人 ≠ 一键审核**

  **Files:** `CapabilityCenterView.vue` 和/或 `RobotChatPanel.vue` 空态；`capability-modules.md`（若 P0-T2 未写全）

  **What:** 1–2 句确定性文案：主审核在工作台上传/流水线自动跑；机器人支持统计、简报、勾稽排查、按需通道 L（需 worker）。

  **验收：**
  - [ ] 前端测或快照断言关键短语（「不是一键审核」或「请在审核工作台」）
  - [ ] 文案不含「对话即可完成全量审核」类承诺

- [ ] **P1-T4（默认 skip）: diary fund scope**

  **Out of scope default skip**，不阻塞 Phase 1 / M3–M4。若做：`robot_diary` 按 `require_report_access` 过滤；参考 `test_robot_history_authz.py`。

**Phase 1 验收标准（整体）：** chips 无误导；裸「复核」不进 L；文案边界清晰。

---

### Phase 2 — 统计口径（0.5–1.5d；默认 B）

**目标：** 无面板时统计口径诚实可测；**禁止**静默双口径。

**决策门（锁定，禁止悬空）：**
- **默认方案 B（标注）：** 保持 `_db_issue_stats` DB-only；降级 chunk **强制**含「不含面板 UFA 合成项」；有 `body.issue_stats` 时继续「审核面板实时统计」。**一期默认交付 B。**
- **方案 A（可选升级）：** 仅当 **P2-T0 spike ≤0.5d** 书面结论「可安全近似」后开启；目标是 actionable 子集近似，**不是**像素级复刻 `buildAuditPanelModel`。

**面板事实（实施必读，R1 纠正）：**
- UFA `pass` / `skipped` / `formula_parse_failed` / `UFA-EXTRACT-*` **不进**面板 `issues`（见 `isActionableStatus` / `buildAuditPanelModel`）。
- `issueStats.skip` = 真实 issue 的 `已忽略` 或 `severity===skip`，**不是** UFA skipped 计数。
- 完整面板四维还含 **comparisons mismatch** 与 G-001/镜像簇去重——完整复刻超出 1–2d，故默认 B。

**改动文件（预期）：**
- `backend/app/routers/robot.py` — report_issues 降级文案（B）；若升 A 则 `_db_issue_stats` / 新 `robot_issue_stats.py`
- 对照：`frontend/src/views/audit-workbench/auditPanelClassification.ts`、`useAuditWorkbench.ts` `issueStats`
- `backend/tests/test_robot_report_issues.py`
- data_query 窗口：**默认 skip**

**风险：**
- 勿把 UFA skipped 计入 skip；勿把合成写回 `audit_issue`。
- 升 A 时漏 comparisons → 文案须声明「近似含勾稽失败项，可能与面板略有差异」。

#### Phase 2 任务

- [ ] **P2-T0: 决策门（必做，默认锁 B）**

  **What:** 开写前在 PR 描述写一行：`Phase2=B`（默认）或 `Phase2=A` + spike 笔记路径（≤0.5d）。未写决策禁止合并 P2-T1 的 A 实现。

  **升 A 时 spike 书面结论必须锁定（否则禁止升 A）：**
  1. **run 选取谓词：** 按 `report_id` + `scope`（current/cross 分别）取 **`created_at` 最新**的 `UFAReconciliationRun`（表 **无 `finished_at`**——勿写该字段）；建议排除明显未完成行（若 `status` 有 in-flight 约定则过滤，否则以最新 `created_at` 为准并在文案声明「取最新创建 run」）。
  2. **去重键：** 对齐面板 `syntheticUfaIdentity`——**`{scope}:{ruleCode}`**（如 `current:G-xxx` / `cross:G-xxx`）；**不要**用 `report_id+rule_code+ufa_address`（与面板不一致）。
  3. 开工前前置检查：re-verify `highlight_pos.recon.ruleCode` 锚点仍在（在途 `fund_extractor/reconciliation/` 改动可能导致漂移）。

  **验收：**
  - [ ] PR 描述含 `Phase2=B` 或 `Phase2=A` + spike 结论（含上述 1–2 谓词原文）

- [ ] **P2-T1: 实现统计口径（默认 B）**

  **Files:** `robot.py`；`test_robot_report_issues.py`；升 A 时建议 `robot_issue_stats.py`

  **方案 B（默认）步骤：**
  1. 保持 DB-only 计数。
  2. **两条无面板路径**的 **chunk**（非仅 thinking）都必须含「不含面板 UFA 合成项」（或等价）：
     - `wants_report_issues` 启发式降级（现 thinking 里「可能不含…」不够，须进 chunk）
     - `understand_query` → `query_type=="report_issues"` 且用 `_db_issue_stats` 时（现 thinking 写「按审核面板四维」——**禁止**；改 chunk 诚实标注）
  3. 有 `body.issue_stats` 时仍可写「审核面板实时统计」。
  4. 更新 `test_robot_report_issues.py` 对上述双路径 chunk 断言。

  **方案 A（仅 Task 0 锁 A 后）最小子集：**
  1. `audit_issue` 四维 + 按 P2-T0 谓词选取的最新 recon run 中 **actionable** 状态（对照 `isActionableStatus`）。
  2. **明确不计入：** UFA skipped、formula_parse_failed、UFA-EXTRACT-*。
  3. 与 `AuditIssue` 按 **`{scope}:{ruleCode}`** 尽力去重；comparisons mismatch **一期可不纳入**，回复声明「近似对齐，未含 comparisons」。
  4. skip 仅真实 issue「已忽略」/`severity===skip`。
  5. 有 `body.issue_stats` 时仍优先面板。
  6. **一致性：** `audit_issue` 与 recon 两次查询可为近似快照——chunk 须含「统计为近似快照」或等价；不强制单事务（C1）。

  **验收：**
  - [ ] 有面板：行为不变——既有 `test_chat_report_issues_uses_panel_stats` 绿
  - [ ] 无面板 + B：正文含「不含面板 UFA」类标注
  - [ ] 无面板 + A（若做）：「仅 UFA actionable failed、无 audit_issue」→ danger/warning 非全 0；且正文不暗示 UFA skipped 计入；含近似快照声明
  - [ ] `pytest tests/test_robot_report_issues.py -q --tb=short`

- [ ] **P2-T2（默认 skip）: data_query 窗口「今天/本周」**

  **Out of scope default skip。** 不阻塞 M5。若做：识别「今天」「本周」→ 约定窗口；默认仍 3 工作日；`test_robot_data_query.py` + freeze_time。

**Phase 2 验收标准：** 无面板问「这份报告有什么问题？」时口径可理解——**默认 B 标注清晰**；若升 A 则数值为 actionable 近似且有免责声明。

---

### Phase 3 — 排查扩源（2–4d）

**目标：** UFA failed + 真实 audit_issue/recon 证据可问机器人；证据匹配 address/rule_code 优先；文本/L/manual 明确非目标。

**背景澄清（避免做错）：**
- Channel U 经流水线落库的 `AuditIssue.issue_source` 当前多为 `data_validator`（见 `channel_u_service.py` / `result_aggregator`），理论上已在白名单内。
- 真实缺口是：(1) **仅存在于面板的 UFA 合成项**无 `issue_id`；(2) 证据包 `_match_field_values` 子串弱；(3) 未结构化挂接 `UFAReconciliationResult`（left/right/status/rule_code）。

**改动文件（预期）：**
- `backend/app/services/issue_triage_service.py` — 证据装配 / 匹配 /（可选）支持源扩展
- `backend/tests/test_issue_triage_service.py`
- `frontend/src/views/issuesViewTriage.ts` + `issuesViewTriage.spec.ts`（若新增 source）
- `backend/app/services/robot_channel_l_tools.py` — triage 路由对 UFA 点名
- 可能只读：`UFAReconciliationResult` / `UFAFieldValue` models

**风险：**
- 合成项无稳定 UUID → Phase 3 **优先真实 audit_issue + recon 行**；合成项可通过「报告内 rule_code 点名」创建临时证据包（无 issue_id 回写 `ai_suggestion` 则跳过回写）。
- 扩大 source 至虚构 `channel_u` 前先核对落库真实值，避免白名单写了永远匹配不到的字符串。

#### Phase 3 任务

- [ ] **P3-T1: 证据匹配升级（address / rule_code 优先）**

  **Files:** `issue_triage_service.py`；`test_issue_triage_service.py`

  **匹配优先级（锁定；R1 纠正）：**
  1. `issue.highlight_pos.recon.ruleCode`（Channel U 权威落点；`AuditIssue` **无** `rule_code` 列）
  2. `UFAReconciliationResult.rule_code` 与上一步 code / 标题中的 G-xxx 对齐
  3. `UFAFieldValue.ufa_address` 精确出现在证据/描述中
  4. `unified_rule.code`（若有关联）— **次优**，UFA 路径常空，不得作为唯一优先
  5. 最后才 fallback 现有 label/address 子串（保留，但单测证明优先路径先命中）

  **证据包装配增加：**
  - `recon_results`: 最近 run 中与 rule_code 匹配的 failed/actionable 行（left/right/status/message）；**上限 10 条**（大报告防撑爆 triage prompt）
  - `field_values`: 按地址精确取，而非全表子串扫（限制 20 条）
  - 证据包整体保持既有 EVIDENCE 分隔；必要时截断并注明「已截断」
  - 按 `highlight_pos.recon.ruleCode`（JSONB）查询：实现后对典型报告做一次 EXPLAIN 即可，**不必**为本 Phase 加索引（D1）
  - 开工前：re-verify `highlight_pos.recon.ruleCode` 锚点（与 P2-T0 同源，在途 recon 改动风险）

  **验收：**
  - [ ] 单测：标题不含地址、但 `highlight_pos.recon.ruleCode=G-xxx` 且 recon/field 有数据 → `field_values` 或 `recon_results` 非空
  - [ ] 单测：故意制造子串误匹配地址 → 优先路径不被错误地址抢占
  - [ ] 单测或夹具：匹配行 >10 时 `recon_results` 长度 ≤10
  - [ ] `pytest tests/test_issue_triage_service.py -q --tb=short`

- [ ] **P3-T2: UFA failed 可排查入口**

  **Files:** triage 服务 + robot 编排；前端「问AI」按钮条件

  **What:**
  1. 确认 `data_validator` + 带 UFA/recon 元数据的 issue 走增强证据包（P3-T1）。
  2. 若产品需要独立 source：仅在落库确有该值时扩展 `TRIAGE_SUPPORTED_SOURCES` 与 `issuesViewTriage.ts`。
  3. 对「点名 rule_code、无 audit_issue」：返回诊断结论但 **不** 回写 `ai_suggestion`（无行可写）；SSE 说明「基于勾稽结果，未绑定问题单」。
  4. 明确拒绝文案更新：`ai_audit` / `channel_l` / manual → 「暂不支持该类排查」。

  **Must NOT:** 支持文本通道 C；自动改公式；触发主流水线。

  **验收：**
  - [ ] SSE/服务测：UFA failed 关联 issue → 诊断流有证据段落（recon 或 field）
  - [ ] 前端：unsupported source 按钮仍 disabled（`issuesViewTriage.spec.ts`）
  - [ ] **点名 rule_code、无 audit_issue → chunk 含诊断结论且含「未绑定问题单」；DB 中 `ai_suggestion` 无变化、无诊断上下文标记**（P3-T2.3 补验收行）
  - [ ] `pytest tests/test_robot_issue_triage_sse.py tests/test_issue_triage_service.py -q`

- [ ] **P3-T3: 文档冻结 Phase 3 边界**

  **Files:** `docs/agents/capability-modules.md` §7；可选 triage design 补丁段

  **What:** 写明支持源、证据优先级、明确非目标（文本/L/manual/修复闭环）。

  **验收：**
  - [ ] 文档与 `TRIAGE_SUPPORTED_SOURCES` 一致

**Phase 3 验收标准：** 用户可对 UFA/勾稽失败问题问机器人并得到带 rule_code/底稿值的结论；非子串胡拼。

---

## 4. 不做清单（YAGNI 汇总）

| 项 | 处理 |
|----|------|
| 对话触发主流水线 | 一期不做；话术引导工作台 |
| Redis 进度总线 | 不做 |
| 修复闭环 | 不做 |
| thinking 展示 | 默认不做（`audit.ts` 仍可丢弃） |
| 日记 fund scope | **默认 skip**（P1-T4 不阻塞 Phase 1） |
| data_query 今天/本周 | **默认 skip**（不阻塞 M5） |
| health queued-age | **默认 skip**（不阻塞 M1–M2；能力中心文案即可） |
| **孤儿 queued 自动清理** | **一期默认 skip（A2）**：`purge_old_runs` 只删终态、`recover_stale_runs` 只碰 lease 过期 running——从未认领的 queued 无出口。影响：同报告 `ChannelLConflict` 可能被残留 queued 堵住（用户可说「取消通道 L 运行」）。后续可选：worker tick 将超过 N 小时无人认领的 queued → `cancelled`。**禁止**在 P0-T3 文案推送后立刻 cancel（依赖 A1 复合判据未稳时会误杀）。 |
| 文本/L/manual 排查 | Phase 4+ |
| worker 心跳表 / 多副本调度 UI | 不做 |
| 像素级复刻 `buildAuditPanelModel` | 不做；A 仅为 actionable 近似 |
| SSE「未被认领」落库 / RunOut 新字段 | 不做（B2 已知局限） |
| 新 SSE 事件类型 | 优先复用 `channel_l_progress.message` + 最终 chunk |
| 本计划 DB 迁移 | **无**——不新增 Alembic 版本；计时戳用 JSON 字段即可 |

---

## 5. 测试计划

### 5.1 按 Phase

| Phase | 后端 | 前端 | 手工 / agent 验收 |
|-------|------|------|-------------------|
| 0 | `test_robot_channel_l_sse.py`（queued_stale；**有 running 不误报**；poll_timeout 仍可「仍在执行」）；`test_channel_l_worker.py` 回归 | `capabilityCenter.spec.ts` | 方式 A 启停 worker；PR-A 登记 SSE 断连局限 |
| 1 | `test_robot_channel_l_sse.py` 意图表；`test_robot_issue_triage_sse.py` 裸复核不进 L | `RobotChatPanel.spec.ts` chips | 点 chips 四条均落到合理路由 |
| 2 | `test_robot_report_issues.py` 面板优先 + **双路径**无面板 chunk 标注（B） | — | 同报告：开/关工作台各问一次「有什么问题」 |
| 3 | `test_issue_triage_service.py` 证据优先级；triage SSE | `issuesViewTriage.spec.ts` | 选一条 UFA failed 问题「问AI」 |

### 5.2 回归命令（每 PR 最少）

```bash
cd backend && pytest tests/test_robot_channel_l_sse.py tests/test_robot_issue_triage_sse.py tests/test_robot_report_issues.py tests/test_issue_triage_service.py tests/test_channel_l_worker.py tests/test_audit_channel_flags.py -q --tb=short

cd frontend && npx vitest run src/components/__tests__/RobotChatPanel.spec.ts src/views/__tests__/issuesViewTriage.spec.ts src/views/__tests__/capabilityCenter.spec.ts
```

上述路径已落在 `backend/tests/` / `frontend` Vitest 常规收集范围内；CI（`.github/workflows/ci.yml`）对 backend 跑整包 `pytest`、frontend 跑 `npm test`——**新增用例只要文件名符合既有约定即自动纳入**，无需改 workflow。本地也可只跑上表子集加速。

### 5.3 Evidence 约定

Agent 验收产物统一落到 **`tmp/evidence/`**（仓库外 / 已 gitignore；勿提交密钥日志）：
- `tmp/evidence/phase0-worker-ondemand.txt` — 含 run_id + 终态
- `tmp/evidence/phase0-queued-stale.txt` — 含「未被认领」文案
- `tmp/evidence/phase0-queued-busy.txt` — 有活 running 时不出现「请启动 worker」
- `tmp/evidence/phase1-intent-matrix.txt` — 表驱动结果
- `tmp/evidence/phase2-stats-compare.txt` — 面板 vs 无面板数字
- `tmp/evidence/phase3-ufa-triage.txt` — 证据包关键字段非空

---

## 6. 推荐落地顺序与 PR 切分

小 PR、可独立合并；**禁止**一个 PR 塞完 Phase 0–3。

| PR | 内容 | 依赖 | 建议标题 |
|----|------|------|----------|
| PR-A | Phase 0：compose profile + 文档 + `_poll_run`/`_flow_start_confirmed` 诚实失败（**复合 queued_stale** + progress/chunk + reason 契约）；PR 描述登记 SSE 断连局限 | 无 | `fix(robot): unblock local channel-l ondemand with worker hint` |
| PR-B | Phase 0 尾巴：能力中心提示（必做）；health 默认 skip；验收创建「badge 恒 running」跟踪 issue | A 或并行 | `chore(channel-l): surface ondemand worker dependency` |
| PR-C | Phase 1：chips + 意图收紧 + 空态文案 | 无（可与 A 并行） | `fix(robot): disambiguate review intent and chips` |
| PR-D | Phase 2：**默认 B 标注**（PR 描述写 `Phase2=B`）；仅 spike 后才含 A 近似 | 无 | `fix(robot): label report issue stats when panel missing` |
| PR-E | Phase 2 可选：data_query 今天/本周 | **默认不做** | `feat(robot): data_query today/week windows` |
| PR-F | Phase 3：证据匹配升级（`highlight_pos.recon.ruleCode` 优先） | 无 | `feat(triage): prefer recon ruleCode and ufa address evidence` |
| PR-G | Phase 3：UFA 排查入口 + 文档边界 | F | `feat(robot): triage ufa failed findings with recon evidence` |

**推荐顺序：** PR-A → PR-C（体验立即变好）→ PR-B（能力中心；health skip）→ PR-D（B）→ PR-F → PR-G。

**Commit 规范：** Conventional Commits；中文 subject 可接受（仓库既有风格）；body 写 why；最终合入可脚注 `Plan: docs/superpowers/plans/2026-08-07-robot-cardpoints-remediation.md`。

---

## 7. 成功指标

| 指标 | 度量 |
|------|------|
| 本地按需 L 能跑完 | 方式 A 启 worker 后 filter → 终态非 queued；停 worker → progress **与 chunk** 均诚实「未被认领」 |
| 忙时不误报 | 有存活 running/lease 时 queued 超时 **不**出现「请启动 worker」（`queued_busy` 或继续等） |
| 并发排队仍诚实 | N 并发排队时文案仍区分「无人认领」vs「前方排队」（与 A1 联动；不实现限流） |
| chips 不再误导 | UI 无「净值增长率是否异常？」「检查持仓披露合规性」 |
| 统计口径诚实 | **默认 B**：无面板文案强制标注不含 UFA 合成；若升 A：actionable 近似 + 免责，且 skip≠UFA skipped |
| 「复核」不误伤 | 意图表驱动全绿；裸「复核」不进 L |
| UFA 可问（Phase 3） | 至少 1 条路径证据含 `highlight_pos.recon.ruleCode` 或精确 address |
| 产品边界 | 代码与文档均无「对话触发 audit_pipeline」一期实现 |

---

## 8. Global Constraints（执行纪律）

- 通道 A（DSL / `@register_rule`）已退役——任何任务不得引用为审核路径。
- 按需执行只发生在 `channel_l_worker`；API/robot 只写台账 + 轮询。
- 权限继续 `require_report_access`；不放宽跨基金数据。
- 证据包不可控文本继续放在既有 triage prompt 的 EVIDENCE 分隔内（沿用 2026-08-02 plan）。
- 不覆盖 `backend/.env`；不修改已应用 Alembic 版本脚本；**本计划无 DB 迁移**。
- **不得调整 `robot.py` 意图路由优先级顺序**（L 判定相对 triage / 语义理解的先后）；如需调整须同步重审 P1-T2 意图矩阵（C2）。
- 本 plan **只指导实现**；planner 不写产品代码。

---

## 9. 最终验证波（全部 Phase 完成后）

- [ ] **F1 Plan compliance** — M1–M6 按已实施 Phase 勾选；未做 Phase 3 则 M6 标记 deferred
- [ ] **F2 Code quality** — 相关 pytest/vitest 绿；无死代码开关
- [ ] **F3 Real QA** — §5.3 evidence 齐
- [ ] **F4 Scope fidelity** — 无主流水线触发、无修复闭环、无文本排查扩源

全部 APPROVE 后，由 caller 明确 okay 再标完成。

---

## 10. 阶段摘要（给人看）

| Phase | 时长 | 一句话 |
|-------|------|--------|
| 0 | 0.5–1d | 方式 A worker + **复合** queued_stale（禁忙时误报）+ poll/chunk + 文档/能力中心 |
| 1 | 0.5–1d | chips / 「复核」消歧 / 非一键审核文案 |
| 2 | 0.5–1.5d | **默认 B 标注**；A 仅 spike（`created_at` + `scope:ruleCode`）后近似 |
| 3 | 2–4d | UFA 排查证据（ruleCode/address；recon_results≤10） |

**下一步：** 派 worker 从 **PR-A（Phase 0）** 开工；需要「对话触发审核」或「孤儿 queued 自动清理」时另开评估，勿塞进本 plan 默认范围。
