# 定期报告基金 · Phase 1a 验证证据（确定性核心）

- **分支 / HEAD**：`feat/fund-report-integration` @ `5a50bcf3a385f2530cba4bea8a2820a06e01623b`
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

### 3.1 全量

```bash
.venv/bin/python -m pytest --tb=short -q
```

退出码：**1**

`2 failed, 1807 passed, 14 skipped, 4 warnings in 274.78s (0:04:34)`

失败项：

1. **既有基线失败（任务书已登记）**：`tests/test_h1_h2_fix.py::TestH1_ArchitectureRefactor::test_reports_router_line_count_reduced` —— `reports.py 仍有 870 行，预期 < 800 行`（当前 `app/routers/reports.py` 实测 870 行 ≥ 800）。
2. **既有、非 Phase 1a 引入**：`tests/test_robot_channel_l_sse.py::test_detail_followup_without_marker_falls_through` —— 该测试由 `4655925`（2026-08-31，早于 Phase 1a）引入，缺少同文件相邻用例的 `patch("app.routers.robot.SessionLocal", _TestingSessionLocal)` 与 LLM Key patch；fall-through 进入普通对话后，`app/routers/robot.py` 用真实 `SessionLocal` 向 PostgreSQL 写入仅存在于测试用户中的 `user_id`，触发 `fk_robot_chat_message_user_id` 外键冲突（users 表无该用户），SSE 流 500。已在 Phase 1a 起点 `a03563a` 的临时 worktree 上复跑该单测，同样失败（exit 1），证明与 Phase 1a 改动无关。未修改任何测试。

### 3.2 排除既有行数基线失败

```bash
.venv/bin/python -m pytest -k "not test_reports_router_line_count_reduced" --tb=short -q
```

退出码：**1**（任务书预期 0；实际因上述既有 robot SSE 测试失败而未达 0，如实记录，未掩盖、未改测试）

`1 failed, 1807 passed, 14 skipped, 1 deselected, 4 warnings in 279.72s (0:04:39)`

唯一失败仍为 `tests/test_robot_channel_l_sse.py::test_detail_followup_without_marker_falls_through`（既有缺陷，非新增回归）。除该既有失败外，零新增失败：1807 通过、14 跳过与全量一致。

## 4. 工作区核对

```bash
git diff --check   # 退出码 0，无 whitespace 错误
git status --short # 四个既有 PDF 删除保持未暂存/未提交
```

四个 `docs/knowledge_base/report_template/*.pdf` 删除未进入本功能提交；本任务仅新增 `backend/scripts/verify_zero_llm_baseline.py`、`docs/evidence/fund-report-phase1a.md` 并在 `backend/.env.example` 追加三行（`SERVER_ZERO_LLM_MODE=false`、`INTEGRATION_WEB_BASE_URL=`、`ALLOW_SELF_SERVICE_API_KEYS=false`）。

## 5. 未执行项

无。本任务书要求的迁移往返、50 页基线、两条 pytest、证据与工作区核对均在上述真实环境中执行完毕。
