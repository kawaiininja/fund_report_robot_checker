# 定期报告基金 · Phase 1a 验证证据（确定性核心）

- **分支 / 代码验证 HEAD（主运行）**：`feat/fund-report-integration` @ `5a50bcf3a385f2530cba4bea8a2820a06e01623b`（迁移往返、50 页基线、§3.1–§3.2 全量 pytest 的实际运行代码 HEAD）
- **fix 轮运行 HEAD**：§3.3 双排除命令与 §3.4 基点/HEAD 对照的运行发生在 `b85fcf1`（Task 8 fix 轮提交，晚于主运行 HEAD `5a50bcf3`）
- **证据定稿提交**：本文件由后续 docs/证据提交定稿（`b85fcf1` 之后的证据提交及本 final-review fix 轮的证据提交）；证据提交 SHA 不等同于被验证代码 HEAD
- **验证日期**：2026-12-13（CST / UTC+8）
- **机器**：macOS Darwin 27.0.1，arm64；后端 Python 3.12.12（`backend/.venv`），pytest 9.1.1
- **数据库 / 缓存**：Docker `audit-postgres`（PostgreSQL 16.13）；`audit-redis`（redis:7-alpine，server v7.4.9）
- **执行目录**：`backend/`；`backend/.env` 未修改
- **零外发前置**：基线命令显式覆盖 `SERVER_ZERO_LLM_MODE=true LLM_API_KEY="" LLM_CHAT_API_KEY=""`（`.env` 中既有非空 LLM Key，一律被显式空串覆盖）
- **`channel_l_worker` 未启动**（本证据全部运行期间；进程检查无该 worker）

## 1. 迁移往返（真实 PostgreSQL）

初始状态：`alembic current` = `70ee48107e18`，`integration_api_keys` 不存在。

| 时刻 | report 行数 | audit_issue 行数 | integration_api_keys |
| --- | --- | --- | --- |
| 往返前 | 104 | 9 | 不存在（`to_regclass` 为 NULL） |
| `upgrade head` 后 | 104 | 9 | 存在 |
| `downgrade -1` 后 | 104 | 9 | 不存在 |
| 再次 `upgrade head` 后 | 104 | 9 | 存在 |

命令与退出码（均在 `backend/` 下执行）：

| # | 命令 | 退出码 | 输出要点 |
| --- | --- | --- | --- |
| 1 | `.venv/bin/python -m alembic upgrade head` | 0 | `Running upgrade 70ee48107e18 -> f4a1c2e8b901, add integration api keys` |
| 2 | `.venv/bin/python -m alembic downgrade -1` | 0 | `Running downgrade f4a1c2e8b901 -> 70ee48107e18, add integration api keys` |
| 3 | `.venv/bin/python -m alembic upgrade head` | 0 | `Running upgrade 70ee48107e18 -> f4a1c2e8b901, add integration api keys` |
| 4 | `.venv/bin/python -m alembic heads` | 0 | `f4a1c2e8b901 (head)`（唯一 head） |

最终 `alembic current` = `f4a1c2e8b901 (head)`。全程 `report` 与 `audit_issue` 行数不变，证明该迁移只新增/删除 `integration_api_keys`。

## 2. 50 页零 LLM 基线（真实 DB 规则 + 真实 Pipeline）

命令（backend/ 下）：

```bash
SERVER_ZERO_LLM_MODE=true LLM_API_KEY="" LLM_CHAT_API_KEY="" \
  .venv/bin/python scripts/verify_zero_llm_baseline.py --docx "$HOME/.audit-uploads/baseline-50.docx" --fund-code 000312 --generate
```

退出码：**0**。

脚本输出 JSON（原样）：

```json
{"report_id": "0ee29ffb-5a17-4cbc-8ded-a9e071c7f469", "seconds": 0.661, "status": "待复核", "issues_found": 32, "sections": 50, "rules_loaded": true, "warnings": [], "reconciliation_current": 837, "reconciliation_cross": 602, "llm_mode": "zero_llm"}
```

- 文档：`$HOME/.audit-uploads/baseline-50.docx`（脚本生成，37,618 字节；50 节，每节含 1 张两行表）
- 断言核对：`status="待复核"` ✓；`sections=50 > 0` ✓；`rules_loaded=true` ✓；`warnings=[]` ✓；`seconds=0.661 < 30` ✓
- 真实依赖：真实 `SessionLocal`、真实 DB UFA 规则（`load_at_startup()` 加载，`reconciliation_current=837`、`reconciliation_cross=602`，与本地库 `recon_current_rule=837`、`recon_cross_rule=602` 一致）、真实 `run_audit_pipeline`（无 mock 解析/通道 U/禁用词）
- 产物核对：`ufa_extraction_run` 新增 1 行；32 条问题 = 31 条通道 U（`data_validator`，UFA 提取缺失类）+ 1 条禁用词（`banned_word`）；`sections=50`、`source_format=docx` 已落库
- 零外发：零 LLM 门禁跳过 Stage 2.5 LLM 提取、Stage 3 调度、通道 B/C/L；运行日志中 LLM/HTTP 外发标记计数为 0
- 数据影响：只新增 1 个 `Report` 与 1 个 `AuditSession`（report 104→105，audit_issue 9→41），未删除任何数据

## 3. 全量 pytest

环境：`backend/.env` 存在且未修改（其 LLM Key 为既有本地配置，测试命令未额外覆盖）。

> **零外发口径范围**：§2 的零外发结论仅适用于基线脚本命令（显式 `SERVER_ZERO_LLM_MODE=true` 且清空两个 LLM Key）。全量 pytest 中个别未 patch LLM Key 的既有测试（如 §3.1 失败的 robot SSE 用例）会真实外发并收到 401，属既有测试夹具缺陷；这不改变基线脚本零外发的结论，也不代表全量测试套件零外发。

### 3.1 全量

```bash
.venv/bin/python -m pytest --tb=short -q
```

退出码：**1**

`2 failed, 1807 passed, 14 skipped, 4 warnings in 274.78s (0:04:34)`

失败项：

1. **既有基线失败（任务书已登记）**：`tests/test_h1_h2_fix.py::TestH1_ArchitectureRefactor::test_reports_router_line_count_reduced` —— `reports.py 仍有 870 行，预期 < 800 行`（当前 `app/routers/reports.py` 实测 870 行 ≥ 800）。
2. **既有、非 Phase 1a 引入**：`tests/test_robot_channel_l_sse.py::test_detail_followup_without_marker_falls_through` —— 该测试由 `4655925`（2026-08-31，早于 Phase 1a）引入，缺少同文件相邻用例的 `patch("app.routers.robot.SessionLocal", _TestingSessionLocal)` 与 LLM Key patch；fall-through 进入普通对话后，`app/routers/robot.py` 用真实 `SessionLocal` 向 PostgreSQL 写入仅存在于测试用户中的 `user_id`，触发 `fk_robot_chat_message_user_id` 外键冲突（users 表无该用户），SSE 流 500。已在 Phase 1a 起点 `a03563a` 的临时 worktree 上复跑该单测，同样失败（exit 1，复现 receipt 见 §3.4），证明与 Phase 1a 改动无关。未修改任何测试。

### 3.2 排除既有行数基线失败

```bash
.venv/bin/python -m pytest -k "not test_reports_router_line_count_reduced" --tb=short -q
```

退出码：**1**（任务书预期 0；实际因上述既有 robot SSE 测试失败而未达 0，如实记录，未掩盖、未改测试）

`1 failed, 1807 passed, 14 skipped, 1 deselected, 4 warnings in 279.72s (0:04:39)`

唯一失败仍为 `tests/test_robot_channel_l_sse.py::test_detail_followup_without_marker_falls_through`（既有缺陷，非新增回归）。除该既有失败外，零新增失败：1807 通过、14 跳过与全量一致。该命令退出码 1 按任务书原样保留；按控制器裁定，exit-0 门禁证明改用同时排除两条已知既有失败的命令（§3.3），未修改测试、未放宽断言。

### 3.3 同时排除两条已知既有失败（控制器裁定后的 exit-0 门禁）

```bash
.venv/bin/python -m pytest -k "not test_reports_router_line_count_reduced and not test_detail_followup_without_marker_falls_through" --tb=short -q
```

退出码：**0**

`1807 passed, 14 skipped, 2 deselected, 4 warnings in 265.70s (0:04:25)`

- 2 deselected 恰为上述两条既有失败（行数基线 `test_reports_router_line_count_reduced` + robot SSE `test_detail_followup_without_marker_falls_through`）
- 1807 passed / 14 skipped 与 §3.1 全量运行完全一致 ⇒ 除两条已登记既有失败外，零新增回归
- 说明：任务书字面命令（§3.2，仅排除行数基线）实测退出码 1，如实保留；按控制器裁定，exit-0 证明以本条双排除命令为准

### 3.4 robot SSE 既有失败在基点的复现 receipt

基点为 Phase 1a 起点 `a03563a0eab6a0c08ea3d0a917cb5e2411950a4d`（早于分支全部 Phase 1a 提交）。在仓根执行：

```bash
git worktree add --detach /tmp/phase1a-base-a03563a a03563a0eab6a0c08ea3d0a917cb5e2411950a4d
ln -s "<主检出的 backend/.env>" /tmp/phase1a-base-a03563a/backend/.env    # 仅符号链接；未复制、未打印任何内容
cd /tmp/phase1a-base-a03563a/backend
/Users/amonmiao/Downloads/cursor/智能办公平台/数字员工/backend/.venv/bin/python -m pytest \
  tests/test_robot_channel_l_sse.py::test_detail_followup_without_marker_falls_through -q
```

基点结果：退出码 **1**，`1 failed, 4 warnings in 1.51s`。
失败位置：`tests/test_robot_channel_l_sse.py:766`（进入 `_post_chat`，其 `tests/test_robot_channel_l_sse.py:48` 的 SSE 请求在进入流阶段即抛错）。
失败机制（traceback 摘录；请求参数中的消息内容已省略）：

```
E   psycopg2.errors.ForeignKeyViolation: insert or update on table "robot_chat_message"
    violates foreign key constraint "fk_robot_chat_message_user_id"
E   DETAIL:  Key (user_id)=(e7f1c5bc-ef82-4c04-81fe-6bdefacc6511) is not present in table "users".
E   [SQL: INSERT INTO robot_chat_message (id, session_id, user_id, role, content) VALUES (...) RETURNING robot_chat_message.created_at]
```

HEAD `b85fcf1`（含全部 Phase 1a 提交）同一条命令：退出码 **1**，`1 failed, 4 warnings in 1.41s`；失败位置（`:766` → `_post_chat`）与 `fk_robot_chat_message_user_id` 冲突机制与基点完全一致 ⇒ 该失败为既有缺陷，与 Phase 1a 改动无关。

清理确认：删除 worktree 内 `.env` 符号链接 → `git worktree remove --force /tmp/phase1a-base-a03563a`；`git worktree list` 中无该 worktree 残留，目录已不存在；主工作区除四个既有 PDF 删除外无变化。

## 4. 工作区核对

```bash
git diff --check   # 退出码 0，无 whitespace 错误
git status --short # 四个既有 PDF 删除保持未暂存/未提交
```

四个 `docs/knowledge_base/report_template/*.pdf` 删除未进入本功能提交；本任务仅新增 `backend/scripts/verify_zero_llm_baseline.py`、`docs/evidence/fund-report-phase1a.md` 并在 `backend/.env.example` 追加三行（`SERVER_ZERO_LLM_MODE=false`、`INTEGRATION_WEB_BASE_URL=`、`ALLOW_SELF_SERVICE_API_KEYS=false`）。

## 5. 未执行项

无。本任务书要求的迁移往返、50 页基线、两条 pytest、证据与工作区核对均在上述真实环境中执行完毕。

## 修订记录

- 2026-12-13（fix 轮 1，evidence-only，未改产品代码与测试）：按控制器裁定登记第二条既有基线失败（robot SSE），新增 §3.3 双排除 exit-0 命令与 §3.4 基点 `a03563a` 复现 receipt（含 HEAD 同命令对照与 worktree 清理确认）；§3 开头补充零外发口径范围说明；头部区分代码验证 HEAD `5a50bcf3` 与证据定稿提交。
- 2026-12-13（final-review fix 轮）：见 §6。修复代码+测试提交 `324fec0`；本证据定稿为紧随其后的独立 docs 提交（Git 提交 SHA 由内容寻址得出，同一文件无法声明其自身所在提交的 SHA）。

## 6. Final-review fix wave（最终评审修复轮）

final fix HEAD: `324fec053748538eb19b88ec4008c81e5d025be0`（修复代码+新增测试提交；§6 全部计数均在此 HEAD 产出。证据定稿为紧随其后的独立 docs 提交，与上一轮 `b85fcf1` → `c28a28a` 的既有惯例一致。）

- 改动范围：
  - Finding 1（零 LLM 模式保留既有 LLM 提取产物）：`app/services/extraction_pipeline.py` 在零 LLM 且无新提取结果时跳过 `persist_extracted_data`（该函数会先删后插五张 `extracted_*` 表）；`app/services/audit_pipeline.py` 全量重解析重建 `parsed_structure` 时，零 LLM 下沿用既有 `extracted_data` / `extraction_output`。标准模式与非空提取行为不变。
  - Finding 2（调度失败不得卡死「审核中」）：`app/routers/integration.py` 端点 #3 包裹 `schedule_audit_pipeline`，异常时 best-effort `fail_task` 并回退报告状态「待审核」，再抛 500 由 `IntegrationAPIRoute` 包络为 `SCHEDULE_FAILED`。
  - Finding 3（文档对齐）：本文件头部 HEAD 口径修订；`app/services/channel_u_service.py` merge key 说明改为与本函数实际 key 一致，并注明与 `persist_pipeline_issues` 的 `(issue_source, ...)` key 在 Phase 1a 后刻意不同。
- 新增行为测试 3 条（`tests/test_phase1a_zero_llm_pipeline.py` 2 条：提取表保留、全量重解析产物沿用；`tests/test_phase1a_integration_audit.py` 1 条：调度失败回退）。修复前 RED（既有提取行被删 `ObjectDeletedError`；新 `parsed_structure` 缺失 `KeyError: 'extracted_data'`；端点无调度失败保护路径），修复后 GREEN。
- 聚焦套件（fix HEAD）：
  `.venv/bin/python -m pytest tests/test_phase1a_zero_llm_pipeline.py tests/test_phase1a_integration_audit.py tests/test_extraction_pipeline.py tests/test_audit_pipeline_c_gate.py tests/test_persist_pipeline_issues.py -q`
  → 退出码 **0**，`53 passed`。
- 50 页零 LLM 基线（同 §2 命令与零外发覆盖环境变量 `SERVER_ZERO_LLM_MODE=true LLM_API_KEY="" LLM_CHAT_API_KEY=""`，在 fix HEAD 复跑）：退出码 **0**，脚本输出 JSON（原样）：

```json
{"report_id": "ebb8a3e1-1f43-42d3-a964-b16c19fc3777", "seconds": 0.635, "status": "待复核", "issues_found": 32, "sections": 50, "rules_loaded": true, "warnings": [], "reconciliation_current": 837, "reconciliation_cross": 602, "llm_mode": "zero_llm"}
```

- 全量双排除（同 §3.3 命令，在 fix HEAD 复跑）：退出码 **0**，`1810 passed, 14 skipped, 2 deselected, 4 warnings in 280.91s (0:04:40)`。1810 = 原 1807 + 本轮新增 3 条；2 deselected 仍为两条已登记既有失败（未修改）。

## 7. 独立评审修复波（2026-12-14）

- **触发**：Owner 要求对整支做独立对抗性评审（评审稿：文档仓 `HuaAnWork-Desktop/docs/superpowers/plans/2026-12-14-fund-report-phase1a-code-review.md`，判 `With fixes` 0 Critical / 7 Important / 19 Minor）。Kimi 据评审修订，控制器独立复核后 Owner 裁定：① 提交修复波 ② FR-I7 源码包纳管 ③ 集成方式待定（**未授权 push/PR/合并**）。
- **修复提交**：`852c77e`（`fix: address phase1a independent code review findings`，20 文件 +475/−24：产品 + 测试 + AGENTS.md 债 #6）；**FR-I7 纳管提交**：`6f73ffe`（`fix: track fund_extractor output source package`，5 文件 +676：`.gitignore` 负向模式 + `backend/src/fund_extractor/output/` 四个源码模块）。证据定稿为本独立 docs 提交（Git SHA 内容寻址，同一文件无法声明自身所在提交 SHA，沿用 §6 拆分惯例）。
- **回归锚定**：下列回执运行于修复工作树，其内容与 `852c77e` + `6f73ffe` 合树逐字节一致（源码包测试时已在盘、彼时未跟踪，现纳管于 `6f73ffe`）；4 个既有 PDF 删除全程未暂存/未提交。

### 7.1 发现处置

| 编号 | 处置 |
| --- | --- |
| FR-I1（限流 Lua 真实执行覆盖） | **Owner 裁定延后**（AGENTS.md 债 #6：无新增依赖、纯 Python fake；不用源码文本断言冒充验证）。`test_auth.py` 未碰 |
| FR-I2（禁用词偏移） | 已修：偏移往返 / 守卫失败省略 / 50 字边界参数化 + 置信度断言 |
| FR-I3（孤儿 AuditSession） | 已修：`integration.py` except 分支 `db.delete(session)` + 测试 `count()==0` |
| FR-I4（包络） | 已修：`integration_http.py` catch-all → `INTERNAL_ERROR`，测试断言不泄漏敏感 detail |
| FR-I5（双计） | 已修：`resolved_row_ids` 去重 + 新建行登记双索引；keyed/unkeyed twin 测试 |
| FR-I6（提取路径 JSON carry-over） | 已修：`extraction_pipeline.py` 镜像 3 键 carry-over + 提取路径 JSON 保留测试（此前缺失覆盖） |
| FR-I7（gitignore 误忽略源码包） | 已修：负向模式 + 四源码模块纳管（`git ls-files` 由 0 → 4） |
| Minor | 10 项已修（M1/M3/M4/M5/M10/M11/M14/M15/M16/M18）；9 项延 Phase 1b（M2/M6/M7/M8/M9/M12/M13/M17/M19，低影响/防御性/既有/死代码） |

### 7.2 回归回执（控制器亲跑，`backend/` 下）

- 聚焦 13 文件（全部 touched + 相邻 `test_extraction_pipeline`/`test_audit_pipeline_c_gate`/`test_persist_pipeline_issues`/`test_text_auditor_snapshot`/`test_channel_l_runtime_filter`）：

```bash
.venv/bin/python -m pytest tests/test_phase1a_api_keys.py tests/test_phase1a_api_key_model.py \
  tests/test_phase1a_config.py tests/test_phase1a_banned_words.py tests/test_phase1a_integration_audit.py \
  tests/test_phase1a_external_issue_writer.py tests/test_phase1a_quote_gate.py tests/test_phase1a_zero_llm_pipeline.py \
  tests/test_channel_l_runtime_filter.py tests/test_extraction_pipeline.py tests/test_audit_pipeline_c_gate.py \
  tests/test_persist_pipeline_issues.py tests/test_text_auditor_snapshot.py -q --tb=short
```

退出码 **0**，`241 passed, 4 warnings in 44.25s`。

- 全量双排除（同 §3.3 命令）：

```bash
.venv/bin/python -m pytest -k "not test_reports_router_line_count_reduced and not test_detail_followup_without_marker_falls_through" -q --tb=short
```

退出码 **0**，`1839 passed, 14 skipped, 2 deselected, 4 warnings in 278.87s (0:04:38)`。`1810 → 1839 = +29` 新测试，**0 新增回归**；2 deselected 仍为两条已登记既有失败（未修改、未 patch）。跨切面 config bool 由"未知→False"改"未知→raise"未破坏任何套件。4 warnings 为既有项目警告（httpx/crypt/Pydantic v2 deprecation）。

### 7.3 边界

- 未跑真机 50 页基线 / 真 PG `FOR UPDATE` 互斥（本轮纯回归；沿用 §2/§6 既有真机回执，延 Phase 1b）。
- 未对 Kimi 新测试做变异复跑（§6 修复波 3 测试已由独立评审 E 席变异证实非空泛）；本轮以"读逐条断言 + 全量绿"为据。
- 本节记录裁定前状态；最终裁定与本地集成回执见 §7.4。

### 7.4 Owner 最终裁定与本地集成（2026-12-14）

- **R-4＝①本地快进合并**：先提交 `c38bba2`（`docs: register phase1a deferred review findings`），再在父分支 `feat/recon-attribution-and-robot-triage` 执行 `git merge --ff-only feat/fund-report-integration`；实际结果 `a03563a → c38bba2`，**Fast-forward**，无 merge commit。自合并基共 15 个提交；未 push、未建 PR、未发布。功能分支保留给 Phase 1b，并在本证据提交后与父分支对齐至同一 HEAD。
- **R-5＝保留既有 LLM 抽取产物**：零 LLM 无法重建，保留 `extracted_data` / `extraction_output` / `extraction_warnings` 与 `extracted_*` 表；它们仅作历史/跨期产物，不得冒充本轮新提取，通道 B 仍强制跳过。实现沿用 `324fec0` 与 `852c77e` 的既有修复，本裁定不新增产品代码；文档仓规格 D1 已回写该边界。
- **9 个原始 Minor＝有条件延 Phase 1b**：AGENTS.md 债 #7 与 Phase 1b Task 0 已逐项承接 FR-M2、FR-M6、FR-M7、FR-M8、FR-M9、FR-M12、FR-M13、FR-M17、FR-M19，延期不销账。FR-M6/FR-M7/FR-M17a 为 Task 0 首批；FR-M17 拆为锁边界 a 与 test-only 枚举 b；普通组在 Phase 1b 全量门禁前关闭或由 Owner 再次显式延期。FR-M17a 未关闭前禁止新增 `auto_commit=False` 生产调用方。
- **文档纳管**：文档仓同一链路的规格、规格评审、Phase 1a/1b/2 计划与 Phase 1a 独立评审共 6 份文件一并纳管，避免相互引用断链；提交仅在文档仓本地。
- **合并前补充门禁**：后端全量双排除（命令同 §7.2）退出码 **0**，`1839 passed, 14 skipped, 2 deselected, 4 warnings in 268.60s`；前端 `npm run test` 退出码 **0**，`38 files / 354 tests passed`。额外 `npm run build` 退出码 **2**，`vue-tsc -b` 报 3 处 TS2352 + 1 处 TS2322；本支与父分支 `frontend/` 零差异，已登记 AGENTS.md 债 #8，**不得称前端构建通过**。
- **合并后复验（父分支 `c38bba2`）**：后端同一全量双排除命令退出码 **0**，`1839 passed, 14 skipped, 2 deselected, 4 warnings in 268.75s`；前端 `npm run test` 退出码 **0**，`38 files / 354 tests passed`。本证据提交仅改文档，不改变上述产品/测试代码树。
- **卫生**：4 个既有知识库 PDF 删除在 switch/merge 全程保留且未暂存、未提交；`backend/.env` 未改；远端零操作。
