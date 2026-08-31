# 审核 Inbox 节奏 + 文字证据/判决链 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 一批多份审核时，每进程同时只跑一份通道 C、C 结束后立刻把名额让给下一份，整份 U/B+C+L 结束后才进工作台 Inbox；文字问题必须带得上正文的 quote，且（L 开启时）只有 L `confirmed=true` 才入库。

**Architecture:** 在 `run_audit_pipeline` 内拆数值锁（并发 3）与 C 锁（并发 1），去掉提取链上「整段 pipeline」的 `_audit_semaphore`。C 产出经纯函数原文闸门后再进管线 L；`_compute_one` 对无 `Rule` 行的 C 候选也调用 LLM。工作台 `current-auditing` 只取最老的「待复核」，并返回在审/待复核计数。第 2 期把 C 从自由发现改为清单是/否 + 禁用词正则。

**Tech Stack:** FastAPI + SQLAlchemy、pytest-asyncio、Vue 3 `<script setup lang="ts">`、Vitest。

**Spec:** `docs/superpowers/specs/2026-08-29-audit-inbox-cadence-and-text-verdict-design.md`

## Global Constraints

- 零新表、零迁移。`asyncio.Semaphore` 只保证**每进程** C=1；生产 4 worker ⇒ 全局最多 4。
- 不改 L 的 `_LLM_REVIEW_CONCURRENCY` / `_LLM_REVIEW_TIMEOUT_SEC` / 单项超时；不对 L 候选做去重截断。
- 管线只改 `trigger=pipeline` 的 C 入库；按需 L 的「疑似误报」前缀与不改 status 维持现状。
- B / UFA：UFA 继续绕过 L；B 无 Rule 行仍「不复核、保留」；`data_validator` 的 `confirmed=null` 仍入库。
- L 关闭：C 只过 quote 闸门后入库。L 开启：C 仅 `confirmed=true` 入库；`false` / `unreviewed` / `null` 不入库。
- Inbox 排序有意 `created_at.asc()`，不要改回 `desc()`。
- 不做记忆回流、章级并发、全局外锁、quote 两阶段上线。
- 提交信息：`feat(audit): ...` / `feat(frontend): ...` / `test(audit): ...`。
- 后端测试：`cd backend && pytest <file> -v`（`conftest.py` 已注入 PYTHONPATH）。前端：`cd frontend && npx vitest run <file>`。

## File map

| 文件 | 职责 |
|------|------|
| `backend/app/services/text_quote_gate.py` | 新建。规范化、抽 quote、是否保留、丢弃日志字段 |
| `backend/app/services/pipeline_c_l.py` | 新建。C 候选判定、L 后是否入库、verdict 文案 |
| `backend/app/services/channel_l_runtime.py` | `_compute_one`：C 无 Rule 也复核 |
| `backend/app/services/audit_pipeline.py` | 两把锁、闸门、persist 过滤、写 `robot_verdict` |
| `backend/app/services/extraction_pipeline.py` | `run_audit_with_limit` 不再包整段 pipeline |
| `backend/app/schemas/report.py` | `ReportOut.audit_verdict`；**新建** `CurrentAuditingOut`（现端点返回裸 dict，见 `routers/reports.py` 的 `return {"report_id": ...}`） |
| `backend/app/services/report_helpers.py` | `report_to_out` 填 `audit_verdict` |
| `backend/app/routers/reports.py` | `GET /reports/current-auditing` |
| `frontend/src/views/audit-workbench/issueStatusMap.ts` | 新建。`已采纳`/`已拒绝` → `已确认`/`已驳回` |
| `frontend/src/api/report.ts` | `mapReport` / `getCurrentAuditingReport` |
| `frontend/src/views/audit-workbench/useAuditWorkbench.ts` | 下一份 Inbox、空态在审提示 |
| `frontend/src/views/AuditWorkbenchView.vue` | 横幅、空态文案 |
| `frontend/src/views/CapabilityCenterView.vue` | 关 L 时只剩 quote 闸门的说明 |
| 第 2 期：`text_auditor.py` / `prompt_assembler.py` | 清单是/否 + 禁用词正则 |

第 1 期 = Task 1–6（规格 §9 期 1）。第 2 期 = Task 7–8。第 1 期结束后即可开 C+L 进 Inbox。

---

## Phase 1

### Task 1: 原文闸门纯函数

**Files:**
- Create: `backend/app/services/text_quote_gate.py`
- Test: `backend/tests/test_text_quote_gate.py`

**Interfaces:**
- Produces:
  - `QUOTE_MIN_CHARS = 8`
  - `QUOTE_LOG_MAX_CHARS = 200`
  - `normalize_quote_text(text: str) -> str` — Unicode 空白折叠为单空格、去首尾
  - `extract_quote(issue: dict) -> str` — 优先 `issue["quote"]`，否则 description 里 `原文引用:` 后缀
  - `quote_gate(issue: dict, section_full_text: str) -> tuple[bool, str | None]` — `(keep, drop_reason)`；`drop_reason` 为 `dropped_no_quote` / `dropped_quote_mismatch` / `None`
  - `quote_drop_log_fields(issue: dict, reason: str, section_id: str) -> dict`

- [ ] **Step 1: 写失败测试**

```python
from app.services.text_quote_gate import (
    extract_quote,
    normalize_quote_text,
    quote_drop_log_fields,
    quote_gate,
)


def test_normalize_folds_whitespace():
    assert normalize_quote_text("甲\u3000乙\n丙") == "甲 乙 丙"


def test_extract_from_json_field():
    assert extract_quote({"quote": "净值收益率", "description": "x"}) == "净值收益率"


def test_extract_from_description_suffix():
    desc = "问题说明\n原文引用: 本基金份额净值"
    assert extract_quote({"description": desc}) == "本基金份额净值"


def test_drop_empty_and_short():
    body = "abcdefghij" * 10
    keep, reason = quote_gate({"quote": ""}, body)
    assert keep is False and reason == "dropped_no_quote"
    keep, reason = quote_gate({"quote": "短"}, body)
    assert keep is False and reason == "dropped_no_quote"


def test_drop_mismatch():
    keep, reason = quote_gate({"quote": "这段话不在正文里啊啊"}, "完全不同的章节正文内容足够长")
    assert keep is False and reason == "dropped_quote_mismatch"


def test_keep_substring_after_normalize():
    body = "本期  净值收益率 为 3%"
    keep, reason = quote_gate({"quote": "本期净值收益率"}, body)
    assert keep is True and reason is None


def test_drop_log_keeps_raw_quote_and_section():
    fields = quote_drop_log_fields(
        {"quote": "原始quote"}, "dropped_quote_mismatch", "sec4"
    )
    assert fields["reason"] == "dropped_quote_mismatch"
    assert fields["section_id"] == "sec4"
    assert "原始quote" in fields["quote"]
```

- [ ] **Step 2: 跑测试确认失败**

Run: `cd backend && pytest tests/test_text_quote_gate.py -v`

Expected: FAIL `ModuleNotFoundError: text_quote_gate`

- [ ] **Step 3: 实现**

`text_quote_gate.py`：用 `re.sub(r"\s+", " ", text, flags=re.UNICODE).strip()` 做规范化。`原文引用:` / `原文引用：` 均识别，取最后一个冒号后文本 strip。长度按规范化后的 quote 计。命中：规范化 quote 是规范化章节正文的连续子串。日志 quote 截到 `QUOTE_LOG_MAX_CHARS`。

- [ ] **Step 4: 跑测试确认通过**

Run: `cd backend && pytest tests/test_text_quote_gate.py -v`

Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add backend/app/services/text_quote_gate.py backend/tests/test_text_quote_gate.py
git commit -m "feat(audit): add channel-C quote gate helper"
```

---

### Task 2: C 候选判定、L 开庭、入库过滤

**Files:**
- Create: `backend/app/services/pipeline_c_l.py`
- Modify: `backend/app/services/channel_l_runtime.py`（`_review_candidates` 内 `_compute_one`，约 437–478 行）
- Modify: `backend/app/services/rule_models.py` — `IssueCandidate` 增加可选 `l_rule_description: str | None = None`（第 2 期用，第 1 期可空）
- Test: `backend/tests/test_pipeline_c_l.py`
- Test: `backend/tests/test_channel_l_runtime_filter.py`（追加）

**Interfaces:**
- Produces:
  - `is_channel_c_candidate(candidate) -> bool`：`issue_source == "ai_audit"` 或 `rule_code` 以 `TEXT-` 开头
  - `c_rule_description(candidate) -> str`：优先 `l_rule_description`，否则 `title + "\n" + description`，截断 **1000 字**（对齐 `_llm_review_item` 现有 prompt 预算 `_sanitize_untrusted_text(rule_description, 1000)`，见 `channel_l_runtime.py:353`；规格 §5.2 要求「截断到现有 filter prompt 预算内」）
  - `should_persist_after_review(*, candidate, review_result, llm_review_enabled: bool) -> tuple[bool, str]`：`skip_reason` 为 `""` / `"l_false"` / `"l_unreviewed"`
  - `compose_audit_verdict(*, saved_count: int, text_failed: bool, llm_failed: bool, unreviewed_c: int) -> str`（优先级：文字审核未完成 > LLM 复核未完成 > `{m} 条未获复核` > 正常句）
- `_compute_one`：C 且无 `rule_obj` 时仍调 `_llm_review_item`，`rule_description=c_rule_description(candidate)`；C 路径 `TimeoutError` 与 `Exception` 返回 `unreviewed=True`（非 C 的 Exception 保持今日「保留且无建议」）
- 不修改按需 filter 路径（约 1071 行一带）

- [ ] **Step 1: 写失败测试**

`backend/tests/test_pipeline_c_l.py`：

```python
from types import SimpleNamespace

from app.services.pipeline_c_l import (
    compose_audit_verdict,
    is_channel_c_candidate,
    should_persist_after_review,
)


def test_is_c_by_source_or_text_prefix():
    assert is_channel_c_candidate(SimpleNamespace(issue_source="ai_audit", rule_code="X"))
    assert is_channel_c_candidate(SimpleNamespace(issue_source=None, rule_code="TEXT-DIS-sec1"))
    assert not is_channel_c_candidate(SimpleNamespace(issue_source="data_validator", rule_code="DB-COMPLETE-001"))


def test_c_true_persists_when_l_on():
    c = SimpleNamespace(issue_source="ai_audit", rule_code="TEXT-A")
    persist, reason = should_persist_after_review(
        candidate=c, review_result={"ai_suggestion": "ok", "skip": False}, llm_review_enabled=True
    )
    assert persist is True and reason == ""


def test_c_false_and_unreviewed_drop_when_l_on():
    c = SimpleNamespace(issue_source="ai_audit", rule_code="TEXT-A")
    persist, reason = should_persist_after_review(
        candidate=c, review_result=None, llm_review_enabled=True
    )
    assert persist is False and reason == "l_false"
    persist, reason = should_persist_after_review(
        candidate=c,
        review_result={"unreviewed": True, "ai_suggestion": "[未复核] x", "skip": False},
        llm_review_enabled=True,
    )
    assert persist is False and reason == "l_unreviewed"


def test_b_unreviewed_still_persists():
    b = SimpleNamespace(issue_source="data_validator", rule_code="DB-COMPLETE-001")
    persist, reason = should_persist_after_review(
        candidate=b,
        review_result={"unreviewed": True, "skip": False},
        llm_review_enabled=True,
    )
    assert persist is True


def test_c_persists_when_l_off():
    c = SimpleNamespace(issue_source="ai_audit", rule_code="TEXT-A")
    persist, reason = should_persist_after_review(
        candidate=c, review_result={"ai_suggestion": None, "skip": False}, llm_review_enabled=False
    )
    assert persist is True


def test_verdict_priority():
    assert "文字审核未完成" in compose_audit_verdict(
        saved_count=3, text_failed=True, llm_failed=True, unreviewed_c=2
    )
    assert "LLM 复核未完成" in compose_audit_verdict(
        saved_count=3, text_failed=False, llm_failed=True, unreviewed_c=2
    )
    assert "2 条文字问题未获复核" in compose_audit_verdict(
        saved_count=3, text_failed=False, llm_failed=False, unreviewed_c=2
    )
    assert compose_audit_verdict(
        saved_count=3, text_failed=False, llm_failed=False, unreviewed_c=0
    ) == "审文完成，待人工复核，发现 3 个问题"
```

在 `test_channel_l_runtime_filter.py` 追加（沿用该文件现有 mock `call_llm_for_review` 与 candidate 工厂）：构造 `issue_source="ai_audit"`、`rule_code="TEXT-DIS-sec1"`、`rule_map={}` 的候选，断言 mock LLM **被调用**；`confirmed=True` 返回非 None。再测 `data_validator` + 无 Rule：**不**调用 LLM，返回保留。

- [ ] **Step 2: 跑测试确认失败**

Run: `cd backend && pytest tests/test_pipeline_c_l.py tests/test_channel_l_runtime_filter.py -v -k "TEXT-DIS or test_is_c or test_c_"`

Expected: FAIL 缺模块 / 无 Rule 的 C 仍不调 LLM

- [ ] **Step 3: 实现**

`pipeline_c_l.py` 按 Interfaces。verdict 文案必须与规格 §6.3 字面一致：

- 文字失败：`审文完成，待人工复核；文字审核未完成，发现 {n} 个问题`
- LLM 失败：`审文完成，待人工复核；LLM 复核未完成，文字问题未纳入待办，发现 {n} 个问题`
- `m>0`：`审文完成，待人工复核；{m} 条文字问题未获复核未纳入待办，发现 {n} 个问题`
- 正常：`审文完成，待人工复核，发现 {n} 个问题`

`_compute_one`：在 `if not rule_obj` 分支改为：若 `is_channel_c_candidate` 则继续 LLM（`rule_description=c_rule_description(candidate)`），否则维持原 return 保留。C 的 timeout/exception → `unreviewed=True`。

- [ ] **Step 4: 跑测试确认通过**

Run: `cd backend && pytest tests/test_pipeline_c_l.py tests/test_channel_l_runtime_filter.py -v`

Expected: PASS（含原 filter 回归）

- [ ] **Step 5: Commit**

```bash
git add backend/app/services/pipeline_c_l.py backend/app/services/channel_l_runtime.py backend/app/services/rule_models.py backend/tests/test_pipeline_c_l.py backend/tests/test_channel_l_runtime_filter.py
git commit -m "feat(audit): review channel-C candidates in pipeline L without Rule rows"
```

---

### Task 3: 拆数值锁与 C 锁

**Files:**
- Modify: `backend/app/services/audit_pipeline.py`（模块级 semaphore + 两个子任务持有区间）
- Modify: `backend/app/services/extraction_pipeline.py`（`run_audit_with_limit` 去掉 `async with _audit_semaphore`；可删除 `_MAX_CONCURRENT_AUDITS` / `_audit_semaphore`）
- Test: `backend/tests/test_audit_channel_semaphores.py`

**Interfaces:**
- Produces: `audit_pipeline._NUMERIC_SEMAPHORE = asyncio.Semaphore(3)`、`audit_pipeline._CHANNEL_C_SEMAPHORE = asyncio.Semaphore(1)`
- `_run_numeric_subtask` 整段 `async with _NUMERIC_SEMAPHORE`
- `_run_text_subtask`：**仅**在真正 `await run_text_audit(...)` 外包 `async with _CHANNEL_C_SEMAPHORE`；C 关 / 无 LLM key 的 skipped 路径不 acquire
- C 异常必须释放锁（`async with` 即可）
- `run_audit_with_limit` 变为直接 `await run_audit_pipeline(...)`，与手动 `POST /audit` 共用 pipeline 内锁

- [ ] **Step 1: 写失败测试**

用 `monkeypatch` 把 `run_text_audit` 换成带计数的 coroutine：进入时 `in_flight += 1`、`max_in_flight = max(...)`、`await asyncio.Event` 等到测试放行。并行启动 3 个只跑文字子任务的包装（可测 `audit_pipeline._CHANNEL_C_SEMAPHORE` 本身 + 一个薄封装 `async def run_c(): async with _CHANNEL_C_SEMAPHORE: await fake_c()`）。

```python
import asyncio
import pytest
from app.services import audit_pipeline as ap


@pytest.mark.asyncio
async def test_channel_c_semaphore_is_one():
    current = 0
    peak = 0
    async def holder():
        nonlocal current, peak
        async with ap._CHANNEL_C_SEMAPHORE:
            current += 1
            peak = max(peak, current)
            await asyncio.sleep(0.05)
            current -= 1
    await asyncio.gather(holder(), holder(), holder())
    assert peak == 1
```

另测 C skipped 不占锁：对 `_CHANNEL_C_SEMAPHORE.locked()` 在 skipped 路径后为 False（实现后在 pipeline 单测里补，本任务至少有 semaphore=1）。

再补 §8 用例 3（两入口共用同一把 C 锁）：用 conftest `db` 造两份报告 + 两个任务，通道开关关掉 U/B 与 L 以收窄 mock 面，`monkeypatch` `text_auditor.run_text_audit` 为计数 fake（`in_flight` / `peak` + `await asyncio.sleep(0.05)`），然后 `asyncio.gather(run_audit_pipeline(...), run_audit_with_limit(...))` 交错启动——前者正是 `POST /reports/{id}/audit` BackgroundTasks 的目标函数。断言 `peak == 1` 且两份均落 `待复核`。实现后 `run_audit_with_limit` 函数体内不得再出现 `_audit_semaphore`（可用源码断言或 review 确认）。

- [ ] **Step 2: 跑测试确认失败**

Run: `cd backend && pytest tests/test_audit_channel_semaphores.py -v`

Expected: FAIL 属性不存在，或现有 `_audit_semaphore=3` 使 peak>1（若你先测错对象）

- [ ] **Step 3: 实现**

`audit_pipeline.py` 模块顶部：

```python
_NUMERIC_SEMAPHORE = asyncio.Semaphore(3)
_CHANNEL_C_SEMAPHORE = asyncio.Semaphore(1)
```

在 `_run_numeric_subtask` / `_run_text_subtask` 按 Interfaces 包锁。`extraction_pipeline.run_audit_with_limit` 删除外层 audit semaphore。

- [ ] **Step 4: 跑测试确认通过**

Run: `cd backend && pytest tests/test_audit_channel_semaphores.py tests/test_audit_channel_flags.py -v`

Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add backend/app/services/audit_pipeline.py backend/app/services/extraction_pipeline.py backend/tests/test_audit_channel_semaphores.py
git commit -m "feat(audit): split numeric and channel-C semaphores inside the pipeline"
```

---

### Task 4: 管线接线（闸门 → L → persist → verdict）

**Files:**
- Modify: `backend/app/services/audit_pipeline.py`（gather 之后、persist 循环、`robot_verdict`）
- Test: `backend/tests/test_audit_pipeline_c_gate.py`

**Interfaces:**
- Consumes: Task 1 `quote_gate` / `quote_drop_log_fields`；Task 2 `should_persist_after_review` / `compose_audit_verdict` / `is_channel_c_candidate`
- C 子任务返回的 `IssueCandidate` 已带 `issue_source="ai_audit"`（现有构造，勿丢掉）
- 在 `issue_candidates = numeric + text` 之后、调用 L **之前**：对 C 候选用 `_get_sections_dict()` 里对应 `full_text` 跑闸门；丢弃的 `logger.info("quote_gate dropped %s", quote_drop_log_fields(...))`；非 C 不过闸门
- 注意数据形态：管线内候选是 `IssueCandidate`（pydantic，**无 `quote` 字段**；quote 现只写在 `description` 的 `原文引用:` 后缀，`text_auditor.py:265`）。`apply_quote_gate` 内部用 `candidate.model_dump()` 适配 Task 1 的 dict 接口，或显式读 `candidate.description` 交给 `extract_quote`
- persist 循环：`persist, skip_reason = should_persist_after_review(...)`；`skip_reason == "l_unreviewed"` 则 `unreviewed_c += 1`；`l_false` 不计入 `m`
- `text_failed`：C 开启且 `run_text_audit` 抛错（现有 except 已吞，需设标志）
- `llm_failed`：`effective_llm_review` 为真且 `run_filter_for_pipeline` 抛错（应用 try/except 包住，不 fail pipeline）
- 进度 extra（规格 §7）：C 抛错分支的 `subtask_text` extra 改写 `{"status": "failed", ...}`——现码异常后仍无条件写 `completed`（`audit_pipeline.py:815` 一带）；`run_filter_for_pipeline` 抛错时 `llm_review` extra 写 `status: failed`。计数类 extra（闸门丢弃数、`m`）规格 §7 用「可写」、决策 13 标注**可选**——本计划明确不写，工作台权威为 `robot_verdict`
- `session.robot_verdict = compose_audit_verdict(...)`
- 仍只在末尾一次 `persist_pipeline_issues`；`status="待复核"`

- [ ] **Step 1: 写失败测试**

用现有 `IssueCandidate` + 直接测一段可抽出的过滤函数更稳。若你把「对 list 做闸门」做成 `filter_text_candidates_by_quote(candidates, sections_by_id) -> list` 放在 `text_quote_gate.py` 或 `pipeline_c_l.py`，本任务测该函数 + persist 过滤（已在 Task 2）。

补充集成向测试（mock `run_text_audit` / `run_filter_for_pipeline` / 数值子任务）：

1. quote 不在正文的 C 候选不出现在传给 `run_filter_for_pipeline` 的 `candidates`
2. L 返回 `unreviewed` 的 C 不入库；`robot_verdict` 含 `1 条文字问题未获复核`
3. L 关闭时有合法 quote 的 C 入库
4. §8 用例 4 回归（中途不得见半包）：mock `run_text_audit` 阻塞在 `asyncio.Event` 上；启动 pipeline 后、放行前查库——该报告 `AuditIssue` 数为 0 且 `status != "待复核"`；放行并 await 结束后，问题与 `待复核` 同时出现

可用 `monkeypatch` 替换 `channel_l_runtime.run_filter_for_pipeline`。不必启动完整提取；优先测抽出的 `apply_quote_gate(candidates, sections) -> list`（放 `pipeline_c_l.py`）。

```python
def apply_quote_gate(candidates: list, sections_by_id: dict[str, str]) -> list:
    """C 候选过闸门；非 C 原样保留。丢弃打 info 日志。"""
```

- [ ] **Step 2: 跑测试确认失败**

Run: `cd backend && pytest tests/test_audit_pipeline_c_gate.py -v`

Expected: FAIL

- [ ] **Step 3: 实现接线**

实现 `apply_quote_gate`，在 pipeline 调用 L 前使用。persist 循环改用 `should_persist_after_review`。写 verdict。C 子任务 except 里设 `text_subtask_failed = True`（用 list/nonlocal 盒子，因 nested def）。

- [ ] **Step 4: 跑测试确认通过**

Run: `cd backend && pytest tests/test_audit_pipeline_c_gate.py tests/test_pipeline_c_l.py tests/test_text_quote_gate.py -v`

Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add backend/app/services/audit_pipeline.py backend/app/services/pipeline_c_l.py backend/tests/test_audit_pipeline_c_gate.py
git commit -m "feat(audit): gate C quotes and persist only L-confirmed text issues"
```

---

### Task 5: Inbox API + `audit_verdict`

**Files:**
- Modify: `backend/app/schemas/report.py`
- Modify: `backend/app/services/report_helpers.py`
- Modify: `backend/app/routers/reports.py`（`get_current_auditing_report`）
- Modify: `backend/tests/test_issues_data_access_api.py`（`test_current_auditing_skips_foreign_fund_report`：种子改为 `待复核`，否则新语义下 `report_id` 为 null）
- Test: `backend/tests/test_current_auditing_inbox.py`

**Interfaces:**
- `CurrentAuditingOut`: `report_id: str | None`、`in_progress_count: int = 0`、`pending_review_count: int = 0`
- `ReportOut.audit_verdict: str | None = None`
- `report_to_out(r, issue_counts=None, audit_verdict=None)`
- `GET /reports/{id}`：最近一次 `AuditSession` 按 `started_at.desc()` 取 `robot_verdict`
- `GET /reports/current-auditing`：权限内 `待复核` `order_by(created_at.asc()).first()`；**不**回退审核中；两个 count 用同一 `filter_reports_query`

- [ ] **Step 1: 写失败测试**

```python
# test_current_auditing_inbox.py
import uuid
from datetime import date, datetime, timedelta, timezone

from app.models.models import AuditSession, Fund, Report


def _fund_report(db, status, created_delta_days, code="000001"):
    fund = db.query(Fund).filter(Fund.code == code).first()
    if not fund:
        fund = Fund(id=uuid.uuid4(), code=code, name="测")
        db.add(fund)
        db.flush()
    r = Report(
        id=uuid.uuid4(),
        fund_id=fund.id,
        report_type="年报",
        period_end=date(2025, 12, 31),
        status=status,
        created_at=datetime.now(timezone.utc) - timedelta(days=created_delta_days),
    )
    db.add(r)
    db.commit()
    return r


def test_prefers_oldest_pending_review_not_auditing(client, db):
    auditing = _fund_report(db, "审核中", 0)
    older = _fund_report(db, "待复核", 5)
    newer = _fund_report(db, "待复核", 1)
    res = client.get("/api/reports/current-auditing")
    body = res.json()
    assert body["report_id"] == str(older.id)
    assert body["pending_review_count"] == 2
    assert body["in_progress_count"] == 1
    assert body["report_id"] != str(auditing.id)
    assert body["report_id"] != str(newer.id)


def test_empty_inbox_still_returns_in_progress(client, db):
    _fund_report(db, "审核中", 0)
    res = client.get("/api/reports/current-auditing")
    assert res.json()["report_id"] is None
    assert res.json()["in_progress_count"] == 1
    assert res.json()["pending_review_count"] == 0
```

`test_issues_data_access_api.py` 里受限用户用例：把两份报告 status 改成 `待复核`，仍断言只返回可见基金。

`audit_verdict`：给报告建两条 `AuditSession`，旧的 verdict=`旧`，新的 `新`，`GET /api/reports/{id}` 的 `audit_verdict == "新"`。

- [ ] **Step 2: 跑测试确认失败**

Run: `cd backend && pytest tests/test_current_auditing_inbox.py tests/test_issues_data_access_api.py::test_current_auditing_skips_foreign_fund_report -v`

Expected: FAIL 仍优先审核中 / 无 count 字段

- [ ] **Step 3: 实现**

注意 `created_at` 若服务端默认 now，测试里赋值后 `db.commit()`。SQLite 测试的 `DateTime` 与 conftest 一致。`get_report` 查 session：

```python
session = (
    db.query(AuditSession)
    .filter(AuditSession.report_id == r.id)
    .order_by(AuditSession.started_at.desc())
    .first()
)
verdict = session.robot_verdict if session else None
return report_to_out(r, issue_counts, audit_verdict=verdict)
```

- [ ] **Step 4: 跑测试确认通过**

Run: `cd backend && pytest tests/test_current_auditing_inbox.py tests/test_issues_data_access_api.py::test_current_auditing_skips_foreign_fund_report tests/test_reports.py -v`

Expected: PASS（`test_reports.py` 若构造 `ReportOut` 需兼容新可选字段）

- [ ] **Step 5: Commit**

```bash
git add backend/app/schemas/report.py backend/app/services/report_helpers.py backend/app/routers/reports.py backend/tests/test_current_auditing_inbox.py backend/tests/test_issues_data_access_api.py
git commit -m "feat(audit): serve workbench Inbox as oldest pending-review report"
```

---

### Task 6: 工作台 Inbox、按钮映射、横幅

**Files:**
- Create: `frontend/src/views/audit-workbench/issueStatusMap.ts`
- Create: `frontend/src/views/audit-workbench/__tests__/issueStatusMap.spec.ts`
- Create: `frontend/src/views/audit-workbench/__tests__/useAuditWorkbench.inbox.spec.ts`（规格前端用例 2/3/4：提交跳下一份、空态在审提示、横幅条件）
- Create: `frontend/src/api/__tests__/reportInbox.spec.ts`（测 map 函数；把 `mapReport` / `getCurrentAuditingReport` 的映射抽成可测函数，或直接测纯 map）
- Modify: `frontend/src/api/report.ts` — `Report.auditVerdict`；`mapReport`；`getCurrentAuditingReport` 返回 `{ reportId, inProgressCount, pendingReviewCount }`
- Modify: `frontend/src/views/audit-workbench/useAuditWorkbench.ts` — `handleIssueAction` 先 `mapWorkbenchIssueStatus`；`handleSubmitReview` 成功后拉 Inbox；`onMounted` 空 Inbox + `inProgressCount>0` 的文案状态
- Modify: `frontend/src/views/AuditWorkbenchView.vue` — `auditVerdict` 横幅；空态「还有 N 份在审核中」；recent-banner 文案不要再写「无审核中」当完成
- Modify: `frontend/src/views/CapabilityCenterView.vue` — 通道 L 说明改为含「关闭时管线文字项只过原文闸门、不做 LLM 复核」
- Test: 扩展 `frontend/src/views/capability-center/__tests__/MemoryPanel.spec.ts` **不要**；通道文案若已有 Capability 测试则改 assertion，否则只改 Vue 文案

**Interfaces:**
- `mapWorkbenchIssueStatus(status: string): string` — `已采纳`→`已确认`，`已拒绝`→`已驳回`，其余原样
- `getCurrentAuditingReport(): Promise<{ reportId: string | null; inProgressCount: number; pendingReviewCount: number }>`

- [ ] **Step 1: 写失败测试**

```typescript
import { mapWorkbenchIssueStatus } from '../issueStatusMap'

describe('mapWorkbenchIssueStatus', () => {
  it('maps AI action labels to backend statuses', () => {
    expect(mapWorkbenchIssueStatus('已采纳')).toBe('已确认')
    expect(mapWorkbenchIssueStatus('已拒绝')).toBe('已驳回')
    expect(mapWorkbenchIssueStatus('已忽略')).toBe('已忽略')
  })
})
```

`reportInbox.spec.ts`：

```typescript
function mapCurrentAuditing(data: any) {
  return {
    reportId: data.report_id ?? null,
    inProgressCount: data.in_progress_count ?? 0,
    pendingReviewCount: data.pending_review_count ?? 0,
  }
}

it('maps inbox counts', () => {
  expect(mapCurrentAuditing({ report_id: null, in_progress_count: 2, pending_review_count: 0 }))
    .toEqual({ reportId: null, inProgressCount: 2, pendingReviewCount: 0 })
})
```

把 `mapCurrentAuditing` 放到 `report.ts` 并 export（或与 `getCurrentAuditingReport` 共用）。`mapReport` 增加 `auditVerdict: data.audit_verdict ?? null`。

`useAuditWorkbench.inbox.spec.ts`（规格前端用例 2/3/4；composable 在 setup 内调用 `useRoute/useRouter`，见 `useAuditWorkbench.ts:54`，须先 `vi.mock('vue-router')` 再 import；API mock 模式参照 `views/__tests__/capabilityCenter.spec.ts`）：

```typescript
const pushSpy = vi.fn()
vi.mock('vue-router', () => ({
  useRouter: () => ({ push: pushSpy }),
  useRoute: () => ({ query: {} }),
}))
vi.mock('@/api/report', () => ({
  getCurrentAuditingReport: vi.fn(),
  // …其余 composable 用到的 API 同法 mock
}))

// 用例 2a：提交复核成功且 getCurrentAuditingReport 返回新 reportId
//   → pushSpy 被调，目标 /audit?reportId=<next>
// 用例 2b：返回 reportId=null → 不 push；toast 文案含「Inbox 已空」，
//   inProgressCount>0 时含「还有 N 份在审核中」
// 用例 4：初始化加载时 reportId=null 且 inProgressCount=2
//   → composable 暴露的 inboxWaiting 状态为 2（模板据此显示「还有 2 份在审核中」）
// 用例 3：store.report.auditVerdict 非空 → 横幅渲染条件为真。
//   整页 mount AuditWorkbenchView 成本高；可 shallowMount + global.stubs，
//   或把横幅条件收敛为对 auditStore.report?.auditVerdict 的断言（store 级）
```

- [ ] **Step 2: 跑测试确认失败**

Run: `cd frontend && npx vitest run src/views/audit-workbench/__tests__/issueStatusMap.spec.ts src/api/__tests__/reportInbox.spec.ts src/views/audit-workbench/__tests__/useAuditWorkbench.inbox.spec.ts`

Expected: FAIL 模块不存在 / 跳转与空态逻辑未实现

- [ ] **Step 3: 实现**

`handleIssueAction`：

```typescript
async function handleIssueAction(issueId: string, status: string) {
  await auditStore.handleIssue(issueId, mapWorkbenchIssueStatus(status))
}
```

`handleSubmitReview` 成功后：

```typescript
const next = await getCurrentAuditingReport()
if (next.reportId && next.reportId !== reportId.value) {
  await router.push({ path: '/audit', query: { reportId: next.reportId } })
  toastFn?.success?.('提交复核成功，已打开下一份')
} else {
  const extra = next.inProgressCount > 0 ? `还有 ${next.inProgressCount} 份在审核中` : 'Inbox 已空'
  toastFn?.success?.(`提交复核成功。${extra}`)
}
```

`onMounted`：`getCurrentAuditingReport` 无 `reportId` 时若 `inProgressCount>0`，设 `inboxWaitingCount`（新 ref），模板显示「还有 N 份在审核中」，**不要** `getCurrentAuditing` 去打开审核中报告。

横幅：`v-if="auditStore.report?.auditVerdict"` 展示 `auditVerdict`（已有 `mapReport`）。

CapabilityCenter 保存 description 与 checkbox 旁说明同步改一句。

- [ ] **Step 4: 跑测试确认通过**

Run: `cd frontend && npx vitest run src/views/audit-workbench/__tests__/issueStatusMap.spec.ts src/api/__tests__/reportInbox.spec.ts src/views/audit-workbench/__tests__/useAuditWorkbench.inbox.spec.ts`

Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add frontend/src/views/audit-workbench/issueStatusMap.ts frontend/src/views/audit-workbench/__tests__/issueStatusMap.spec.ts frontend/src/views/audit-workbench/__tests__/useAuditWorkbench.inbox.spec.ts frontend/src/api/report.ts frontend/src/api/__tests__/reportInbox.spec.ts frontend/src/views/audit-workbench/useAuditWorkbench.ts frontend/src/views/AuditWorkbenchView.vue frontend/src/views/CapabilityCenterView.vue
git commit -m "feat(frontend): Inbox FIFO, issue-action mapping, and audit verdict banner"
```

第 1 期完成标准：规格 §8 用例 1–11、13–14 及前端 1–5。用 Task 3 的 gather 重叠测用例 2：mock C 结束后立刻释放锁、L sleep，同时另一份 acquire C。可在 `test_audit_channel_semaphores.py` 补：

```python
@pytest.mark.asyncio
async def test_c_release_allows_overlap_with_l():
    order = []
    async def report1():
        async with ap._CHANNEL_C_SEMAPHORE:
            order.append("c1")
        order.append("l1_start")
        await asyncio.sleep(0.05)
        order.append("l1_end")
    async def report2():
        await asyncio.sleep(0.01)
        async with ap._CHANNEL_C_SEMAPHORE:
            order.append("c2")
    await asyncio.gather(report1(), report2())
    assert order.index("c2") < order.index("l1_end")
```

若尚未添加，本 Task 结束前补上并提交同一逻辑或 amend 不允许则新 commit `test(audit): assert C slot releases before L finishes`。

---

## Phase 2

### Task 7: 禁用词正则证据（不经 C 的章节 LLM）

**Files:**
- Create: `backend/app/services/text_banned_word_hits.py`
- Modify: `backend/app/services/text_auditor.py` — `run_text_audit` 在逐章 LLM **之前**用快照 `banned_words` 扫章节正文，生成 `IssueCandidate`（`rule_code=word.code`，`issue_source` 仍由 pipeline 标 `ai_audit`；本函数 dict 带 `quote`/`rule_code`/`section_id`）
- Modify: `backend/app/services/prompt_assembler.py` — `build_section_prompt` **不再**注入禁用词列表（第 2 期清单 LLM 不审禁用词）
- Test: `backend/tests/test_text_banned_word_hits.py`

**Interfaces:**
- `iter_banned_word_hits(normalized_text: str, original_text: str, words: tuple[BannedWordItem, ...]) -> list[dict]`
  - 对每个 word：先 `re.compile(word.code)`，`re.error` 则 `re.escape(word.name or word.code)`
  - 在**规范化正文**上 `finditer`；多次命中合并为一条，`quote` 取**原文**中第一处命中（用规范化映射困难时：quote 用匹配串本身，长度≥8 或允许闸门对禁用词放宽——**不放宽闸门**；若匹配串短于 8，quote 向左右扩展规范化正文直到 ≥8 或到边界）
  - `description` 含禁用原因与命中次数
- `run_text_audit` 返回 = 正则命中 + 章节 LLM 清单项 + 交叉审核；章节 LLM 输入**不含** banned_words

- [ ] **Step 1: 写失败测试**

```python
from app.services.prompt_assembler import BannedWordItem
from app.services.text_banned_word_hits import iter_banned_word_hits

def test_literal_hit_merged():
    words = (BannedWordItem(code="保本", name="保本", content="禁用承诺", sort_order=0),)
    hits = iter_banned_word_hits("本产品保本保本", "本产品保本保本", words)
    assert len(hits) == 1
    assert hits[0]["rule_code"] == "保本"
    assert hits[0]["quote"]
    assert "2" in hits[0]["description"]
```

再测 `build_section_prompt` 输出不含 `BANNED_WORD_LIST_TITLE`（可改现有 `tests/test_prompt_assembler.py` 若有）。

- [ ] **Step 2–4:** 实现、跑 `pytest tests/test_text_banned_word_hits.py tests/test_prompt_assembler.py -v`、commit `feat(audit): emit banned-word hits without chapter LLM`

---

### Task 8: 章节清单是/否 + L 使用清单 content

**Files:**
- Modify: `backend/app/services/prompt_assembler.py` — 新增 `build_checklist_section_prompt(snapshot, section_id, title, text) -> str`；JSON schema 为 `{ "items": [ { "code", "violated", "quote", "confidence" } ] }`；清单 = `section_requirements` 中 `code == section_id` 的条目；**不要**再列出 dimensions 当自由发现入口
- Modify: `backend/app/services/text_auditor.py` — 章节循环改走 checklist prompt；只把 `violated=true` 且 `code` 落在本章清单 code 集合内的项变成 issue dict；`rule_code=code`；带 `quote`；`l_rule_description` 在 pipeline 组装 IssueCandidate 时填该行 `content`（text_auditor 可在 dict 里放 `l_rule_description`）
- Modify: `backend/app/services/audit_pipeline.py` — 构造 `IssueCandidate(..., l_rule_description=ti.get("l_rule_description"))`
- 交叉审核：输出必须有 quote，code 固定 `TEXT-CROSS-001` 或快照交叉码；未知 code 丢弃
- Test: `backend/tests/test_text_audit_checklist.py`

**Interfaces:**
- 无匹配 `section_requirement` 的章节：**跳过章节 LLM**（仍跑禁用词正则）
- `c_rule_description` 已优先 `l_rule_description`（Task 2）

- [ ] **Step 1: 写失败测试**

```python
def test_unknown_code_dropped():
    # 调用一个纯函数 parse_checklist_items(raw_items, allowed_codes) 
    from app.services.text_auditor import parse_checklist_items
    allowed = {"sec4-risk"}
    out = parse_checklist_items(
        [{"code": "sec4-risk", "violated": True, "quote": "风险提示见本节" * 2, "confidence": 0.9},
         {"code": "not-in-list", "violated": True, "quote": "风险提示见本节" * 2, "confidence": 0.9}],
        allowed,
    )
    assert [x["rule_code"] for x in out] == ["sec4-risk"]


def test_false_violated_not_emitted():
    from app.services.text_auditor import parse_checklist_items
    out = parse_checklist_items(
        [{"code": "sec4-risk", "violated": False, "quote": "xxxxxxxx", "confidence": 1}],
        {"sec4-risk"},
    )
    assert out == []
```

`build_checklist_section_prompt`：断言不含「列出本章所有问题」、含清单 `content`、含 JSON `violated`。

- [ ] **Step 2–4:** 实现 `parse_checklist_items` 与 prompt；`run_text_audit` 改用它们；pytest；commit `feat(audit): run channel C as checklist yes/no per section`

---

## Self-review (spec coverage)

| 规格 | Task |
|------|------|
| §4.1 每进程 C=1、数值 3、禁止嵌套、C 关不占锁、去掉整段 audit semaphore | 3 |
| §8.3 两入口（POST /audit 与 run_audit_with_limit）交错共用 C 锁 | 3 新增交错测试 |
| §4.1 L 与下一份 C 重叠 | 3 补充测试 + 4 不把 L 放进 C 锁 |
| §7 进度 extra `status: failed`（计数类 extra 规格标可选，本计划不写） | 4 |
| §5.1 quote 闸门与日志 | 1、4 |
| §5.2 L 复核无 Rule 的 C；true 入库；false/null 不入库；B null 仍入库 | 2、4 |
| §5.2 `m` 进 verdict | 2 `compose_audit_verdict`、4 接线 |
| §4.3 / §5.2 L 关 C 过闸门入库 | 2 `llm_review_enabled=False`、4 |
| §8.4 中途查询不得见半包 C 问题 | 4 新增回归测试 |
| §6.1–6.2 Inbox FIFO + counts | 5、6 |
| §6.3 audit_verdict 横幅与文案优先级 | 2、5、6 |
| §6.4 按钮映射 | 6 |
| §8.13–14 | 6、4 |
| §8 前端用例 2/3/4（跳下一份、横幅、空态在审提示） | 6 `useAuditWorkbench.inbox.spec.ts` |
| §10 关 L 说明 | 6 CapabilityCenter |
| §5.3 清单 + 禁用词正则 | 7、8 |
| 按需 L 不改 | 2 明确不改 1071 路径 |
| 非目标：全局锁、章级并发、记忆、调 L 超时 | 无对应实现任务 |

无 TBD/TODO 占位。Task 2 的 `l_rule_description` 与 Task 8 写入字段同名。
