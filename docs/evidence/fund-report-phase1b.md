# 定期报告基金 · Phase 1b 验证证据（集成网关与审核工作台）

- **分支**：`feat/fund-report-phase1b-integration-workbench`
- **代码验证 HEAD**：`dc960956ea5db78e5f260eb0efc1653cc881fcda`（`dc96095 fix: guard overlapping workbench report opens`，Task 0–9 全部提交）
- **证据定稿提交**：本文件由紧随其后的证据提交（`test: verify integration gateway and workbench`）定稿；该提交 SHA 不等同于被验证代码 HEAD
- **验证日期**：2026-12-14（CST / UTC+8）
- **机器**：macOS 27.0.1（Darwin 27.0.1），arm64；后端 Python 3.12.12（`backend/.venv`），pytest 9.1.1；Node v22.23.2 / npm 10.9.8
- **数据库 / 缓存**：Docker `audit-postgres`（PostgreSQL 16，localhost:5432）、`audit-redis`（localhost:6379，`redis-cli ping` → PONG）；dev `auditdb` 已升级至 `a5c2d8e4f701 (head)`；独立验收库 `phase1b_acceptance`
- **后端运行形态**：`cd backend && SERVER_ZERO_LLM_MODE=true .venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000`（进程环境变量覆盖，零 LLM 确定性管线）；`INTEGRATION_WEB_BASE_URL` 未设置，`APP_DEBUG=true` → `workbench_url` 回退 `http://localhost:5173`；`GET /api/health` 显示 `"llm_mode":"zero_llm"`
- **前端运行形态**：`cd frontend && npm run dev`（Vite 8.0.10，http://localhost:5173，`/api` 代理至 localhost:8000）
- **产物目录**：`/tmp/fund-report-phase1b/`（原始响应体、probe 记录、脚本、pytest/前端日志、浏览器截图与快照）
- **凭据卫生**：验收期间生成的 JWT（`ADMIN_JWT`）与 API Key（`INTEGRATION_KEY`、受限 MCP Key）仅存在于验收脚本的 shell 变量中；本文件、任务报告与 git 中均不包含任何 raw key / JWT。`key-create.json` 在提取后立即 `rm`；Key 在验收末尾吊销（DB `revoked_at IS NOT NULL`）并实测 401。本文件仅记录非敏感的 Key ID 与 `haw_ak_` 前缀长度。

## 1. 后端完整门禁

执行目录：`backend/`；`backend/.env` 未修改。

### 1.1 双排除门禁（exit-0 门禁）

```bash
.venv/bin/python -m pytest -k "not test_reports_router_line_count_reduced and not test_detail_followup_without_marker_falls_through" --tb=short -q
```

- 退出码：**0**
- 摘要：`1956 passed, 16 skipped, 2 deselected, 4 warnings in 325.58s (0:05:25)`
- 原始日志：`/tmp/fund-report-phase1b/pytest-dual-exclusion.txt`

### 1.2 未排除全量 pytest（如实登记既有基线失败）

```bash
.venv/bin/python -m pytest --tb=short -q
```

- 退出码：**1**
- 摘要：`2 failed, 1956 passed, 16 skipped, 4 warnings in 323.96s (0:05:23)`
- 失败项（既有基线，未修改任何测试）：
  1. `tests/test_h1_h2_fix.py::TestH1_ArchitectureRefactor::test_reports_router_line_count_reduced`
  2. `tests/test_robot_channel_l_sse.py::test_detail_followup_without_marker_falls_through`
- 1956 passed / 16 skipped 与 §1.1 完全一致（差集恰为 2 条既有失败）⇒ 除两条已登记基线失败外零新增回归。
- 原始日志：`/tmp/fund-report-phase1b/pytest-full.txt`

### 1.3 迁移往返（真实 PostgreSQL）

说明：本机 `.venv/bin/alembic` 直接入口报 `ModuleNotFoundError: No module named 'app'`，改用等价入口 `.venv/bin/python -m alembic`（cwd 仍为 `backend/`）。

| # | 目标库 | 命令 | 退出码 | 输出要点 |
| --- | --- | --- | --- | --- |
| 1 | dev `auditdb` | `.venv/bin/python -m alembic upgrade head` | 0 | `Running upgrade f4a1c2e8b901 -> a5c2d8e4f701, add integration upload idempotency`；`alembic current` = `a5c2d8e4f701 (head)` |
| 2 | `phase1b_acceptance` | `DATABASE_URL=<dsn> .venv/bin/python -m alembic upgrade head` | 0 | 已在 head（无变更） |
| 3 | `phase1b_acceptance` | `DATABASE_URL=<dsn> .venv/bin/python -m alembic downgrade f4a1c2e8b901` | 0 | `Running downgrade a5c2d8e4f701 -> f4a1c2e8b901, add integration upload idempotency`；`alembic current` = `f4a1c2e8b901` |
| 4 | `phase1b_acceptance` | `DATABASE_URL=<dsn> .venv/bin/python -m alembic upgrade head` | 0 | `Running upgrade f4a1c2e8b901 -> a5c2d8e4f701, add integration upload idempotency`；`alembic current` = `a5c2d8e4f701 (head)` |

DSN：`postgresql://audit:auditpwd123@localhost:5432/phase1b_acceptance`。原始输出：`/tmp/fund-report-phase1b/migrations.txt`。`phase1b_acceptance` 除本往返与 §1.4 行锁测试外未作他用。

### 1.4 真实 PG 行锁单飞测试（I-11 真实锁门禁）

```bash
TEST_PG_DATABASE_URL=postgresql://audit:***@localhost:5432/phase1b_acceptance \
  .venv/bin/python -m pytest tests/test_phase1b_pg_singleflight.py -v
```

- 退出码：**0**
- 摘要：`2 passed, 4 warnings in 0.55s`（两条参数化用例均 PASS，**未 skip**）
- 历史日志说明：原 `/tmp/fund-report-phase1b/pg-singleflight.txt` 仅有 pytest 摘要行、缺失显式 `exit=` 行；复审修复收尾阶段已在最终代码 HEAD `db9f8f4` 现场重跑并直取退出码，持久回执落盘至 [`docs/evidence/receipts/pg-singleflight-rerun.txt`](receipts/pg-singleflight-rerun.txt)（`2 passed, 0 skipped, EXIT=0`）。

## 2. 真实 HTTP 验收（13 端点）

- 运行实例：`SERVER_ZERO_LLM_MODE=true` uvicorn（`/api/health`：`llm_mode=zero_llm`，`rules_loaded=true`，`reconciliation_current=837`，`extraction_tables=115`，`fund_count=285`）
- 一次性 Key 签发：`POST /api/admin/api-keys` HTTP 200；Key ID `5d836618-11ef-4a97-b307-f5f24564de16`；6 个 Scope：`metrics:read`、`reports:audit`、`reports:read`、`evidence:read`、`issues:write_external`、`memory:read`；`expires_in_days=1`；`raw_key` 仅读入 shell 变量（前缀 `haw_ak_`，长度 50），未打印、未落盘
- 合成文件：`/tmp/fund-report-phase1b/合成年报.docx`（python-docx 生成，37,650 字节，sha256 `8178e00dfe36ba727df616e8cf092e6ac0ccd9f40824507d70c42737aade59ab`），含确定性禁用词「保证」两处（「…及董事保证本报告…」、「本基金保证收益…」）→ 实际产出 1 条 `banned_word` danger 问题（`id=323ed41c-5f9c-411a-9454-5c89d0c68912`，`title=禁用词：保证`，`section=sec2`，`highlight_pos={"type":"text","quote":"及董事保证本报告","nodeId":"sec2","startOffset":9,"endOffset":17}`）
- `probe` 与下表的原始响应体字节均取自 `wc -c < <body file>`（未经 JSON 重序列化）；原始响应体位于 `/tmp/fund-report-phase1b/<name>.json`

| # | 端点（probe 名） | 请求 | HTTP | 原始响应体字节 | 结果要点 |
| --- | --- | --- | --- | --- | --- |
| 1 | `01-health` `GET /api/v1/integration/health` | — | 200 | 189 | `llm_mode=zero_llm`、`ufa_rules_count=2504`、`ruleset_revision=33`、`banned_words_count=2`、`banned_words_enabled=true`、`scanner_configured=true`、`scanner_running=true` |
| 2 | `02-upload` `POST /api/v1/integration/reports/upload-and-audit` | multipart：`file=@合成年报.docx`、`idempotency_key=phase1b-real-v1` + `fund_code=000312`、`report_type=annual`、`period_end=2025-12-31` | 200 | 254 | `REPORT_ID=9ea07f16-7ca0-4a80-a1d3-cd666e851003`、`TASK_ID=c21428b7-44c2-4c6e-8889-5a41ead8abcd`、`state=待提取`、`workbench_url=http://localhost:5173/audit/9ea07f16-…`、`idempotency_persisted=true` |
| 2b | `02-upload-replay` 同请求重放（同 `idempotency_key`） | 同上 | 200 | 254 | `report_id`/`task_id` 与首次完全相同（assert 通过，exit 0），`state=待复核`；PSQL 身份行/报告行计数 `1|1` |
| 4 | `04-task` `GET /api/v1/integration/tasks/<TASK_ID>` | — | 200 | 233 | 轮询第 1 次即 `state=completed`、`current_stage=done`、`progress_pct=100`、`issues_found=32`、`error=null` |
| 3 | `03-audit` `POST /api/v1/integration/reports/<REPORT_ID>/audit` | `{"force_rerun":false}` | 200 | 142 | 在 #4 完成之后执行，非 409：返回新 `task_id=7e13869f-49d5-42a3-a7e6-fd8de5049c25`、`state=审核中` |
| 5 | `05-reports` `GET /api/v1/integration/reports?limit=20` | — | 200 | 6,823 | 20 项，`total=107`，`next_cursor` 存在，`truncated=false`；每项含 `workbench_url=http://localhost:5173/audit/<report_id>` |
| 6 | `06-summary` `GET …/reports/<REPORT_ID>/summary` | — | 200 | 702 | `issue_counts={"danger":1,"warning":31,"info":0,"total":32}`，`issues_by_source={"banned_word":{"danger":1},"data_validator":{"warning":31}}`，`workbench_url` 正确 |
| 7 | `07-sections-toc` `GET …/reports/<REPORT_ID>/sections?mode=toc` | — | 200 | 831 | 7 个章节（sec1..sec7），`mode=toc` |
| 7b | `07-sections-content` `GET …/reports/<REPORT_ID>/sections?mode=content&offset=0` | — | 200 | 2,300 | 7 个章节正文切片，`offset_encoding=unicode_codepoint`，`next_offset` 字段存在且为 `null`（`truncated=false`，整页返回）；body ≤ 24,576 B |
| 8 | `08-issues` `GET …/reports/<REPORT_ID>/issues?limit=20` | — | 200 | 16,526 | 首页 20 项，`total=32`，`truncated=false`；`ISSUE_ID=fbf3dc26-2734-4cde-bc60-475ae396f90f`（`data_validator`/warning，[提取缺失] 7.4.7.7 实收基金（份额二））；条目含 `issue_id`、`workbench_issue_url=…/audit/<REPORT_ID>?issueId=<issue_id>`；body ≤ 24,576 B |
| 9 | `09-ufa` `GET …/reports/<REPORT_ID>/ufa-summary` | — | 200 | 247 | `available=true`、`rules_total=499`、`rules_passed=0`、`rules_failed=0`、`rules_skipped=499`、`status_counts={"skipped":499}` |
| 10 | `10-evidence` `POST /api/v1/integration/evidence-pack` | `{"report_id":"<REPORT_ID>","issue_id":"<ISSUE_ID>"}` | 200 | 540 | `issue.issue_source=data_validator`、`missing=["rule","field_values","recon_results"]`、`truncated=false` |
| 11 | `11-external` `POST …/reports/<REPORT_ID>/external-issues` | `{"issue_source":"huaanwork_compliance","sync_mode":"diff","scanned_section_ids":[],"issues":[]}` | 200 | 122 | `created=0,updated=0,reopened=0,preserved_handled=0,eliminated=0,issues=[],rejected=[]` |
| 12 | `12-brief` `GET /api/v1/integration/brief/daily` | — | 200 | 1,339 | 键：`disclosure_window`、`generated_at`、`high_risk_pending`（3 项）、`recent_audit_quality`、`scanner`、`truncated=false` |
| 13 | `13-memory` `GET /api/v1/integration/memory/export` | 历史首次探针未传分页参数 | 200 | 10,792（首次 bare list）；BE-4 改造后 10,849 B（分页包络 `total=2`） | 2 条 confirmed 记忆（`name/metadata/title/content/content_sha256/updated_at`）。**复审 BE-4（`db9f8f4`）已将该端点及 MCP 同名工具统一改为游标分页对象 `{items, total, next_cursor, truncated}`**，按 `(updated_at, name)` 升序并受 24,576 B 包络守卫（单条超限返 500 `MEMORY_ITEM_TOO_LARGE` 不截断原文）；**Phase 2 消费方 `export-kb-corpus.mjs` 必须按 `next_cursor` 翻页读取** |

24 KiB（24,576 B）核对：全部端点原始响应体均 ≤ 24,576 B；最大为 #8 `issues` 的 16,526 B；#7 `toc` 831 B、`content` 2,300 B。

**#2 字面命令适配说明（如实记录）**：brief 字面的 `-F file=@…/合成年报.docx -F idempotency_key=phase1b-real-v1`（不附基金字段）实测返回 **HTTP 422 `{"ok":false,"code":"FUND_REQUIRED","error":"缺少有效的 fund_code，且无法从文件名推断"}`（101 B，`02-upload-literal.json`）**——文件名 `合成年报.docx` 仅能推断 `report_type=annual`（`parse_upload_filename` 实测 `{'fund_code': None, 'report_type': 'annual', 'period_end': '2026-12-31'}`）。为完成真实上传，同一请求追加表单字段 `fund_code=000312`、`report_type=annual`、`period_end=2025-12-31`（文件名保持 `合成年报.docx` 不变，与文档内「2025 年年度报告」一致），其上表 #2 与重放、并行上传均使用该表单；此为对字面命令的最小适配。

## 3. 真实 PG 并行上传（同 key 并发收敛）

- 两个并行 `curl`（`idempotency_key=phase1b-parallel-v1`）→ 均 HTTP 200（`parallel-1.json` 254 B、`parallel-2.json` 254 B）
- Python 断言（exit 0）：`report_id` 相同（`439929a6-d715-4ddb-b8d0-dea0c0e4a145`）、`task_id` 相同（`31e7202a-86d8-446d-bb9e-d9b54438374d`）
- psql 计数（`docker exec audit-postgres psql -U audit -d auditdb -Atc "SELECT (SELECT count(*) FROM integration_upload_idempotency WHERE idempotency_key='phase1b-parallel-v1'), (SELECT count(*) FROM report r JOIN integration_upload_idempotency i ON i.report_id=r.id WHERE i.idempotency_key='phase1b-parallel-v1')"`）→ **`1|1`**
- 同口径复核 `phase1b-real-v1` → **`1|1`**
- 口径声明：此处只证明真实数据库身份行与报告行收敛（1 条幂等行 / 1 份报告），不把 spy 调度次数结论伪装成生产日志证据。

## 4. 吊销与 401

- `revoke_key`（`POST /api/admin/api-keys/<INTEGRATION_KEY_ID>/revoke`）→ HTTP 200；`trap - EXIT`；受限 MCP Key 吊销 → HTTP 200；DB 查询两 Key `revoked_at IS NOT NULL` 均为 `t`
- 用已吊销 Key 请求 #1 → **HTTP 401**，74 B：`{"ok":false,"code":"INVALID_API_KEY","error":"API Key 无效或已失效"}`（`01-health-revoked.json`）
- 验收脚本结尾 `unset INTEGRATION_KEY INTEGRATION_KEY_ID ADMIN_JWT MCP_RESTRICTED_KEY MCP_RESTRICTED_KEY_ID`

## 5. MCP 真实握手和权限（真实 HTTP，POST /mcp）

受限于权限测试的第二个 Key：`scopes=["reports:read"]`，Key ID `31b7e4e7-90c3-4945-9271-b5a704a2aacf`（验收末尾已吊销）。所有请求均带 `Authorization: Bearer <key>`、`Content-Type: application/json`；受测 `/mcp` 响应头中**从未出现 `Mcp-Session-Id`**。

| 请求（JSON-RPC method） | HTTP | 响应体字节 | 结果摘要 |
| --- | --- | --- | --- |
| `initialize`（params.protocolVersion=2024-11-05） | 200 | 160 | `protocolVersion=2024-11-05`、`serverInfo={"name":"fund-report-integration","version":"1.0.0"}`、`capabilities=["tools"]` |
| `notifications/initialized`（notification，无 id） | **202** | **0** | 空响应体 |
| `ping` | 200 | 36 | `result={}` |
| `ping` + 伪造头 `Mcp-Session-Id: bogus-session-should-be-ignored` | 200 | 37 | `result={}`（无状态，不依赖会话头） |
| `tools/list`（6-Scope Key） | 200 | 7,416 | 14 个工具：`get_integration_health`、`upload_and_audit`、`trigger_audit`、`get_audit_status`、`list_reports`、`get_report_summary`、`get_sections_toc`、`get_sections_text`、`query_audit_issues`、`get_ufa_summary`、`get_evidence_pack`、`write_external_issues`、`get_daily_brief`、`export_confirmed_memory` |
| `tools/call get_integration_health` | 200 | 257 | `isError=false`，`content[0].text` UTF-8 168 B |
| `tools/call list_reports {limit:20}` | 200 | 7,647 | `isError=false`，`content[0].text` UTF-8 6,804 B |
| `tools/call export_confirmed_memory`（6-Scope Key） | 200 | 11,114 | `isError=false`，`content[0].text` UTF-8 10,781 B（历史 `{items:[…]}`；BE-4 `db9f8f4` 后统一为分页对象 `{"items":[...],"total":2,"next_cursor":null,"truncated":false}`，10,828 B） |
| **越权**：受限 Key（仅 `reports:read`）`tools/call export_confirmed_memory` | 200 | 132 | JSON-RPC error `{"code":-32602,"message":"缺少所需集成权限: memory:read","data":{"code":"FORBIDDEN_SCOPE"}}`，越权检查先于 Schema/业务层 |
| `tools/list`（受限 Key） | 200 | 3,727 | 7 个工具：`get_audit_status`、`list_reports`、`get_report_summary`、`get_sections_toc`、`get_sections_text`、`query_audit_issues`、`get_ufa_summary` |
| `POST /api/mcp`（带 6-Scope Key，initialize 载荷） | **404** | 22 | `{"detail":"Not Found"}`（`/api/mcp` 保持 404） |

- MCP `content[].text` 最大 UTF-8 字节数：**10,781 B ≤ 24,576 B**；MCP 原始响应体最大 11,114 B。
- 原始响应与响应头：`/tmp/fund-report-phase1b/mcp-*.json`、`/tmp/fund-report-phase1b/mcp-*.headers`。

## 6. 前端完整门禁

执行目录：`frontend/`。

| 命令 | 退出码 | 摘要 |
| --- | --- | --- |
| `npm test`（`vitest run`） | **0** | `Test Files 43 passed (43)`，`Tests 423 passed (423)`，4.16s |
| `npm run build`（`vue-tsc -b && vite build`） | **0** | 类型检查 + 构建成功，`✓ built in 651ms`（仅既有 chunk-size 提示） |

日志：`/tmp/fund-report-phase1b/frontend-test.txt`、`/tmp/fund-report-phase1b/frontend-build.txt`。`frontend/dist` 为 .gitignore 忽略项，未暂存。

## 7. 真实浏览器路径（Playwright 驱动的 Chromium，非 jsdom）

环境说明：`frontend/` 项目内未安装 Playwright（`npx playwright --version` 报缺包）；本次使用本机提供的 **Playwright MCP** 浏览器自动化驱动真实 Chromium 访问 `http://localhost:5173`（Vite dev server）+ `http://127.0.0.1:8000`（zero-LLM uvicorn）。未使用 jsdom 结果替代真实浏览器。

测试对象：`REPORT_ID=9ea07f16-7ca0-4a80-a1d3-cd666e851003`；禁用词问题 `323ed41c-5f9c-411a-9454-5c89d0c68912`（`highlight_pos.quote="及董事保证本报告"`，`nodeId=sec2`）。截图目录：`/tmp/fund-report-phase1b/screens/`（自 Playwright MCP 输出目录复制）；页面快照与 console 日志：`/tmp/fund-report-phase1b/playwright-artifacts/`。

| 步骤 | 操作（真实浏览器） | 观察结果 | 截图 |
| --- | --- | --- | --- |
| 1 | 未登录访问 `/audit/9ea07f16-…?issueId=323ed41c-…` | 被路由守卫重定向到 `/login?redirect=/audit/9ea07f16-…?issueId=323ed41c-…`（完整 fullPath 保留在 redirect） | `phase1b-01-unauth-deeplink-redirect-login.png` |
| 2 | 在登录页点击「登 录」（dev 预填 admin/admin123；`/api/auth/login` 成功） | 回到完全相同的报告与问题深链接 `/audit/9ea07f16-…?issueId=323ed41c-…`；自动切到「报告原文」视图（`报告原文` 按钮为 `btn-primary` 激活态）；`<mark class="agent-quote-mark">及董事保证本报告</mark>` 命中 1 处且位于视口内；无告警 toast | `phase1b-02-post-login-deeplink-original-mark.png` |
| 3 | 跨 `<span>` quote 高亮：浏览器专用夹具问题（`id=aaaa1111-…`，`highlight_pos.quote="二 重要提示 基金管理人的董事会"`，`nodeId=sec2`，其中「二」位于 `<span class="docx-list-number">` 内） | 打开 `?issueId=aaaa1111-…` 后出现 3 个 `mark.agent-quote-mark`：「二」在 `SPAN.docx-list-number` 内（`<span class="docx-list-number"><mark …>二</mark></span>`）、「 重要提示」在 `H1` 文本节点、「基金管理人的董事会」在 `P` 文本节点；全部位于视口内；无 toast | `phase1b-03-cross-node-span-quote-marks.png` |
| 4 | 未命中 quote：夹具问题（`id=bbbb1111-…`，`highlight_pos.quote="此句并未出现在年报原文中"`，`nodeId=sec2`） | 非阻塞 toast「未精确定位到原句，已定位至所属章节」；`mark` 数 0；仍定位到所属章节 `div[data-node-id="sec2"]`；页面可继续操作；**注：该 toast 在 3 秒后自动消失，下方两张保存的 PNG 截图中均未捕获到可见 toast**；controller 于 2026-12-14 用 Playwright MCP 在 3 秒窗口内通过 DOM `waitForFunction` 实测捕获 `.toast-item` 文本 | [`phase1b-04-quote-not-found-nonblocking-toast.png`](receipts/screens/phase1b-04-quote-not-found-nonblocking-toast.png) / [`phase1b-04b-quote-not-found-toast-live-controller.png`](receipts/screens/phase1b-04b-quote-not-found-toast-live-controller.png)（均含图注说明） |
| 5 | 恶意 redirect：退出登录后访问 `/login?redirect=<enc>` 并点击登录：`//evil.com`（`%2F%2Fevil.com`）、`/\evil.com`（`%2F%5Cevil.com`）、`/a/..//evil.com`（`%2Fa%2F..%2F%2Fevil.com`）；另测已登录访问 `/login?redirect=%2F%2Fevil.com` | 四次均落在 `http://localhost:5173/dashboard`，未跳转任何外部 origin | `phase1b-05-malicious-redirect-lands-dashboard.png` |
| 6 | 整个浏览器会话的 console 汇总（`all=true`） | 保留的 console 日志 13 条（4 error + 9 warning）；MCP 会话报告共 31 条，其余 18 条未落盘。4 条 error = `favicon.ico` 404 ×2（Vite dev 无 favicon）+ 登出态 `/login` 发起的 `/api/scanner/status` 与 `/api/reports?status=…` 两个 401；9 条 warning = `[Vue warn]: injection "toast" not found (at <App>)`（App 级既有 dev 告警）；**无 XSS、无未处理 Promise 拒绝** | — |

**步骤 4 现场复验与图注说明（controller，2026-12-14，真实 Chromium via Playwright MCP）**：新夹具 `id=bbbb1111-0000-4000-8000-000000000001` 插入 dev `auditdb`；登录态访问深链接 `/audit/9ea07f16-7ca0-4a80-a1d3-cd666e851003?issueId=bbbb1111-0000-4000-8000-000000000001`；在 3 秒窗口内通过同脚本 `waitForFunction` 捕获 DOM `.toast-item` 文案 = `⚠未精确定位到原句，已定位至所属章节✕`；`mark.agent-quote-mark` 计数 = 0；`[data-node-id="sec2"]` 存在；「报告原文」tab 为激活态（`btn-primary`）。**图注（如实披露）**：两张耐久存档 PNG（[`docs/evidence/receipts/screens/phase1b-04-quote-not-found-nonblocking-toast.png`](receipts/screens/phase1b-04-quote-not-found-nonblocking-toast.png) 与 [`docs/evidence/receipts/screens/phase1b-04b-quote-not-found-toast-live-controller.png`](receipts/screens/phase1b-04b-quote-not-found-toast-live-controller.png)）经人工视觉检查确认 **toast 在截图中不可见**（因 3 秒自动消失、截图动作落在了消失之后），不得声称图中可见；复验完成后已删除夹具（`DELETE 1`），该报告 `audit_issue` 计数恢复为 32，夹具 id `aaaa1111*`/`bbbb1111*` 计数 = 0。

步骤 3 / 4 夹具说明（如实披露）：合成 DOCX 的 `content_html` 仅在标题中渲染 `<span class="docx-list-number">`（段落无内联 `<b>/<span>`），且外部回写 Quote Gate 要求 quote 是章节 `full_text`（不含标题）的连续子串，故跨 `<span>` 夹具无法经公开回写 API 创建；这两个浏览器专用问题行直接插入 dev `auditdb` 的 `audit_issue`（`issue_source=huaanwork_compliance`，`status=待处理`），浏览器验证完成后已 `DELETE`（该报告 `audit_issue` 恢复为 32 条、夹具 0 条）。

夹具删除回执：SQL `DELETE FROM audit_issue WHERE id IN (…aaaa1111…, …bbbb1111…)` 已执行；删除后计数：报告 `9ea07f16-…` 的 `audit_issue` = 32，夹具 id 行数 = 0（controller 于 2026-12-14 在其现场复验之后再次核对：`DELETE 1` → count 32）。

## 8. BLOCKED 项

- 无。13 个端点的真实 HTTP 调用、独立验收 PG 迁移往返与真实行锁测试（2 passed，未 skip）、MCP 真实握手/越权、前端 `npm test`/`npm run build`、6 项真实浏览器步骤均已实际执行并记录；无任何以自动测试代替真实请求的项目。

## 9. 最终卫生检查

- `git diff --check`：退出码 0（无 whitespace 错误）
- `git status --short`：仅 4 个既有 PDF 删除（`docs/knowledge_base/report_template/…`，未被触碰）+ 新增的 `docs/evidence/fund-report-phase1b.md`；无构建产物（`frontend/dist` 已 gitignore）、无 `.env`、无 Key/JWT
- 本文件按 per-file `git add docs/evidence/fund-report-phase1b.md` 单独提交；未 push、未创建 PR
- 验收启动的 uvicorn（127.0.0.1:8000）与 `npm run dev`（localhost:5173）已在验收完成后停止，端口 8000 / 5173 无监听进程

## 10. 数据影响（dev `auditdb`）

- 迁移 `a5c2d8e4f701` 已应用到 dev `auditdb`（新增 `integration_upload_idempotency`，与 Phase 1a 既有迁移同口径）
- 真实 HTTP 验收新建 2 份报告：`9ea07f16-…`（`phase1b-real-v1`，32 条问题：1 banned_word + 31 data_validator）与 `439929a6-…`（`phase1b-parallel-v1`）；对应 2 条 `integration_upload_idempotency` 行
- 2 个一次性 API Key（主 Key `phase1b-acceptance`：`5d836618-…`；受限 MCP Key `phase1b-mcp-restricted`：`31b7e4e7-…`）均已吊销；浏览器夹具问题已删除；无其他 dev 数据改动

## 11. FR-M 逐项关闭提交索引（Task 0 / §五.1 闭环）

依据计划文档 `docs/superpowers/plans/2026-12-13-fund-report-phase1b-integration-workbench.md` Task 0 判据，对 Phase 1a 延期的 10 项（含 FR-M17 拆分的 a/b）逐项核验 `git show <sha>` 与承重源码/测试（注：`0726c3c` 关闭的是 `AGENTS.md` 债 #8，不属于 FR-M 项）：

| 项 | 关闭提交 SHA（含本轮终态） | 承重代码位置 `file:line` | 钉住该行为的测试 | Task 0 判据要点 |
| --- | --- | --- | --- | --- |
| FR-M2 | `9f018cc` | `backend/app/services/api_key_service.py:64-150`（统一无参 `_invalid_api_key()`；日志只记 `key_prefix` 与内部 reason） | `backend/tests/test_phase1a_api_keys.py::test_revoked_and_expired_keys_share_uniform_401_and_structured_log` | revoked 与 expired 401 status/body 逐字节一致，日志含原因且不泄 raw key |
| FR-M6 | `fa01e77` | `backend/app/services/channel_l_runtime.py:565-570, 823, 1040, 1597`、`backend/app/workers/channel_l_worker.py:144`（服务/Worker 入口 `SERVER_ZERO_LLM_MODE is True` 守卫） | `test_channel_l_runtime_filter.py::test_start_run_zero_llm_rejected_without_queued_side_effect`、`test_execute_filter_run_zero_llm_fails_before_item_loop`、`test_channel_l_runtime_discover.py::test_discover_zero_llm_fails_without_llm_error`、`test_channel_l_worker.py::test_claim_zero_llm_fails_before_running` | 服务/Worker 直调零 LLM 阻断且零排队副作用 |
| FR-M7 | `fa01e77` | `backend/app/services/audit_pipeline.py:653-735`、`backend/app/services/extraction_pipeline.py:333-336` | `test_phase1a_zero_llm_pipeline.py::test_zero_llm_pipeline_skips_llm_and_content_extraction_stage_signals` | 零 LLM 下不发 `llm_extraction` / `content_extraction` 进度与子阶段 |
| FR-M8 | `06910a2` | `backend/app/services/memory_service.py:391-405`（`propose_from_chat` 入口即调 `assert_llm_mode_allowed()`，先于锁与 DB） | `test_phase1b_memory_export.py::test_propose_from_chat_zero_llm_guard_precedes_lock_and_db` | 零 LLM 阻塞先于 `_PROPOSE_IN_FLIGHT` 与 `SessionLocal()` |
| FR-M9 | `9f018cc` → `6c596f4`（最终 M6 cjson 版） | `backend/app/routers/tasks.py:32-59, 185-219` | `test_phase1a_integration_audit.py::test_init_task_backfill_never_overwrites_newer_snapshot_and_keeps_ttl`、`test_phase1b_redis_lua_backfill.py::test_real_redis_lua_backfill_handles_all_variants_and_keeps_ttl` | Lua `cjson` 原子回填 + `KEEPTTL`，不覆写已有值、不产生重复键、`stages:[]` 保留 |
| FR-M12 | `b0ef175` | `backend/app/services/result_aggregator.py`（已整函移除死函数 `merge_issues_to_task` 及其专属 import） | `backend/tests/test_persist_pipeline_issues.py`（全组现役持久化回归） | 零调用死函数清理 + 现役持久化回归全绿 |
| FR-M13 | `b0ef175` | `backend/app/services/result_aggregator.py:118-177`（允许 NULL-source 同键更新、禁止 NULL 被 diff/replace 删、拒绝外来来源、`saved_count` 仅计入库） | `test_persist_pipeline_issues.py::{test_null_source_payload_updates_null_row_in_place, test_foreign_source_payload_rejected_before_any_mutation, test_saved_count_counts_only_actual_creates_and_updates}` | NULL-source 保护、外来来源零写入拒单与 `saved_count` 精确计数 |
| FR-M17a | `fa01e77` | `backend/app/services/external_issue_writer.py:295-300, 500-520`（删除 `auto_commit` 参数，写入/审计/commit 全在 Redis 锁内完成） | `test_phase1a_external_issue_writer.py::{test_commit_happens_before_lock_release, test_audit_log_failure_rolls_back_and_releases_lock}` | `commit` 必然先于 Redis 锁释放，无提前放锁路径 |
| FR-M17b | `dc96847` | `backend/app/services/text_quote_gate.py`（移除零引用 `QUOTE_REJECT_REASONS`）→ `backend/tests/test_phase1a_quote_gate.py:43` | `test_phase1a_quote_gate.py::{test_quote_reject_reasons_frozen_seven, test_external_quote_reject_reasons}` | YAGNI 清理测试期常量，7 项（BE-2 后扩展为 8 项写拒绝语义）仍受行为测试锁定 |
| FR-M19 | `fa01e77` + `e12e82e` | `backend/app/services/extraction_pipeline.py:156-175, 415-445`（零 LLM 跳过 `persist_extracted_data`，简化 `if settings.SERVER_ZERO_LLM_MODE:`） | `test_phase1a_zero_llm_pipeline.py::{test_zero_llm_extraction_preserves_existing_extracted_rows, test_zero_llm_extraction_preserves_llm_extraction_artifacts, test_zero_llm_fresh_parse_preserves_llm_extraction_artifacts}` | 零 LLM 保留历史提取产物；标准模式空结果仍落库 |

## 12. 复审后修复波与最终门禁回执（代码最终 HEAD：`bea938b`）

### 12.1 本轮修复提交序列

1. `4fd1a9f` `fix: preserve report polling and errors across store resets`（前端 Wave 0：修复 `resetState()`/`pollGeneration` 僵尸轮询、`superseded()` 停摆、`stages:[]` NaN、`loadContent` 409 误降级离线演示、空白 `quote` 提前终止循环）
2. `3ff5607` `fix: harden report leases and atomic pipeline slots`（BE-1：`clear_all_reports_and_issues` 单连接多租约防连接池耗尽、原子槽位占用、异常 `invalidate()` 与 PG 租约负例）
3. `53fdf1b` `fix: enforce 24 KiB write reject and map list cap overflow to 500`（BE-2 I3：写入超限 `payload_too_large` 拒单、`cap_paginated_payload` 单行超限转 HTTP 500 `RESPONSE_TOO_LARGE`）
4. `8b2e84c` `fix: validate upload report_type and clean up files on all upload failures`（BE-2 I4：集成与老上传端点落盘前校验 `report_type`、`save_upload_file` 半截残文件清理、全 DB/审计失败删文件；真实 PG 验证非 skip 通过）
5. `4bdc826` `fix: bound evidence pack text fields and unify upload size limit and 413 code`（BE-2 M4+M7：证据包 `issue`/`rule` 自由文本收敛＋终态 500 守卫、`MAX_UPLOAD_SIZE_MB` 单一来源与统一 413 `FILE_TOO_LARGE`）
6. `2bc0004` `fix: persist terminal pipeline failures with monotonic task status and bounded retry`（BE-3 I7：新增迁移 `c7e3b9a1d402`、持久 `pipeline_error`/`pipeline_failed_at`、严格单调状态、租约内有限瞬时重试；真实 PG 验证通过）
7. `6c596f4` `fix: rewrite task report_id Lua backfill using cjson and verify on real Redis`（BE-3 M6：实测 Redis 7.4.9 `cjson` 缺 `encode_empty_table_as_object` 后改用 `cjson.decode/encode` + `stages:[]` 保形 + `KEEPTTL`，消除 `"report_id": null` 重复键）
8. `db9f8f4` `fix: paginate confirmed memory export with 24 KiB envelope guard`（BE-4 I8：`#13` 与 MCP 统一分页 `{items, total, next_cursor, truncated}`、`(updated_at, name)` 复合全序、24 KiB 守卫与 `MEMORY_ITEM_TOO_LARGE` 明确报错；实测当前库 N=2 原文 10,849 B HTTP / 10,828 B MCP、模拟 N=5 未分页 26,797 B HTTP / 26,776 B MCP 越限而首页 `truncated=true` 收敛为 21,526 B HTTP / 21,505 B MCP、单条 9,000 中文 27,302 B 触发 `MEMORY_ITEM_TOO_LARGE`）
9. `376e298` `fix: close phase1b review findings I9-I13`
10. `1d87412` `fix(frontend): prevent admin cold-load redirect loop and handle base64url jwt`
11. `4ec8089` `fix(integration): enforce 24 KiB budget on external issue write results`
12. `63e88bd` `fix(pipeline): unify early-return failure persistence and degrade redis progress writes`
13. `4ac8a6a` `fix(integration): harden idempotency lifecycle, wire budgets, mcp errors, and task store`
14. `fc0a2c0` `fix(workbench): isolate per-report audit progress and harden polling lifecycle`
15. `bea938b` `fix: close phase1b review findings I14-I16`（P1B-I14 工作台 `task_id` 绑定会话主键、`/tasks/{id}/progress` Redis 命中/缺失双路径 `AuditSession` 终态对齐与写路径防读错覆盖；P1B-I15 启动恢复跳过已写 `pipeline_failed_at`/`pipeline_error` 的会话；P1B-I16 幂等重连重设 `idle_in_transaction_session_timeout = 0`、已完成会话绝不 `fail_task` 并以新事务收口 `done`）

### 12.2 最终代码 HEAD（`bea938b`）全量自动化门禁结果

| 门禁 | 目标 / 范围 | 结果与退出码 | 说明 |
| --- | --- | --- | --- |
| Alembic 往返（`phase1b_acceptance`） | `upgrade head` → `downgrade a5c2d8e4f701` → `upgrade head`（`./.venv/bin/python -m alembic`） | **EXIT=0 / 0 / 0** | 上次实跑于 `db9f8f4`（及 `376e298` 工作树阶段）；`bea938b` 本轮未重跑真实 PG/Redis 专项 |
| 真实 PG 4 组门禁（`phase1b_acceptance`） | `pg_singleflight` + `pg_report_lease` + `pg_upload_validation` + `pg_pipeline_failure` | **`19 passed, 0 skipped, EXIT=0`** | 上次实跑于 `db9f8f4`（及 `376e298` 工作树阶段）；`bea938b` 本轮未重跑真实 PG/Redis 专项；`pg_singleflight` 含耐久回执 `docs/evidence/receipts/pg-singleflight-rerun.txt` |
| 真实 Redis Lua EVAL（`audit-redis` 7.4.9） | `test_phase1b_redis_lua_backfill.py` | **`1 passed, 0 skipped, EXIT=0`** | 上次实跑于 `db9f8f4`（及 `376e298` 工作树阶段）；`bea938b` 本轮未重跑真实 PG/Redis 专项 |
| 后端全量双排除门禁 | `pytest -k "not test_reports_router_line_count_reduced and not test_detail_followup_without_marker_falls_through"` | **`2029 passed, 33 skipped, 2 deselected, EXIT=0`** | 在 `bea938b` 等价代码树上启动 `audit-postgres`/`audit-redis` 实跑，跑完已恢复 `Exited`；33 skipped = 16 条基线跳过 + 17 条需 `TEST_PG_DATABASE_URL` 的 PG 用例 |
| 无 PG/Redis 定向回归 | `test_phase1b_{tasks,pipeline_failure,report_lease_mutex,upload_audit}` + `test_resume_pending_extractions` + `test_persist_pipeline_issues` + `test_phase1a_integration_audit` | **`119 passed, EXIT=0`** | `audit-postgres`/`audit-redis` 停止状态实跑，覆盖 I14–I16 新增 6 条回归 |
| 前端全量单测 | `npx vitest run` | **`46 files / 484 passed, EXIT=0`** | Wave 0 对 `AGENTS.md` 债 #8 与轮询竞态回归全绿 |
| 前端类型检查与构建 | `npm run build`（`vue-tsc -b && vite build`） | **`EXIT=0`（built in 479ms）** | `AGENTS.md` 债 #8 已验证关闭 |

> **2026-12-16 合并质量评审补验（控制器亲跑）**：已在代码 HEAD `bea938b` 重跑真实 PG 4 组（`19 passed, 0 skipped, EXIT=0`）与真实 Redis Lua（`1 passed, EXIT=0`），闭合上表「未重跑专项」缺口；并复现全量双排除 `2029/33/2 EXIT=0`（容器运行态，350.40s）与前端 `46 文件 / 484 passed` + build `EXIT=0`。定向变异反证 7 组：6 组精确转红、1 组存活（claim 分支 `:774` 额外防御层，测试锁 `_consume` 路径，下游吸收）。容器停止态全量出现的 12 条失败经 base `88277c1` 隔离 worktree 对照实证为**既有环境依赖**（需活 PG + 种子数据，本支相关面零差异），非本支回归。耐久回执：[`receipts/merge-review-2026-12-16.txt`](receipts/merge-review-2026-12-16.txt)；判决与校准见文档仓评审 §十四。

### 12.3 明确延期与本次范围外项（不隐匿）

1. **真实 Chromium 浏览器重验（`browser-recheck-brief.md`）**与 **独立 worktree 变异反证复验（`reverify-mutation-brief.md`）**：按 2026-12-15 用户范围确认，本轮不执行真机浏览器重跑与独立变异反证，已登记为后续延期验证项。
2. **`P1B-M1` 高亮跨节点偏移重排**（真因：`docx_preprocessor` 表格 Markdown 追加尾部及空白/表头归一化导致 `d < 0` 可能发生）：2026-12-14 Owner 裁定延期。
3. **`P1B-M7` 上传读取 `async def` 改线程池**（校准实测 50 MiB 为毫秒级 + 生产 4 worker）：2026-12-14 Owner 裁定重构延期，本轮仅完成 `MAX_UPLOAD_SIZE_MB` 单一配置源与 413 `FILE_TOO_LARGE` 统一。
4. **`P1B-M9` 幂等重放元数据冲突校验**：2026-12-14 Owner 裁定不改代码、保留哈希身份并写明「元数据以首次建档为准」。
5. **`auditError` 结论面板渲染**（FE 轻微 UX，非阻断）与 **Phase 2 消费方 `export-kb-corpus.mjs` 适配 #13 分页契约**：已登记至 [`AGENTS.md`](../../AGENTS.md#L946-L970)。
