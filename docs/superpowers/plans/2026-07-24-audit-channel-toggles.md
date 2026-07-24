# 审核通道开关（U / B / C / L）实现计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 系统管理页新增「审核通道」标签页，用 4 个 system_config 开关控制 audit_pipeline 中通道 U / B / C / L 是否参与审核。

**Architecture:** 复用现有 `system_config` 键值表与 `GET/POST /admin/system-config` 接口（零新表、零迁移、零新路由）。`run_audit_pipeline` 启动时通过新辅助函数 `_read_channel_flags(db)` 读一次开关（快照语义），在各通道调用处按 flag 跳过。前端 AdminView.vue 按现有 Tab 模式新增一个标签页，复用 `getSystemConfig` / `updateSystemConfig`。

**Tech Stack:** FastAPI + SQLAlchemy（后端）、Vue 3 `<script setup lang="ts">`（前端）、pytest（后端测试，含源码级回归测试模式）、vitest + vue-tsc（前端验证）。

**Spec:** `docs/superpowers/specs/2026-07-24-audit-channel-toggles-design.md`

## Global Constraints

- 配置 key 固定为：`audit_channel_u_enabled` / `audit_channel_b_enabled` / `audit_channel_c_enabled` / `audit_channel_l_enabled`。
- 值约定：**只有值明确为 `"false"`（大小写不敏感、去空白）才关闭**；key 缺失或任何其他值一律视为开启（fail-open）。
- 配置读取异常时 fail-open 全开 + warning 日志，绝不阻塞审核。
- 通道 L 是全局总闸：`effective_llm_review = flags["l"] and llm_review`（AND 请求级参数）。
- 快照语义：开关在 pipeline 启动时读一次，进行中的任务不受后续修改影响。
- 不新增路由、模型、数据库迁移；不改 Rules 管理页 / UnifiedRule / dry-run API。
- 前端文案用中文，风格与现有 Tab（「⚙️ 全局配置」等）一致。
- 提交信息风格沿用仓库惯例：`feat(audit): ...` / `feat(frontend): ...`（参考 `git log --oneline -5`）。

---

### Task 1: `_read_channel_flags` 辅助函数（TDD）

**Files:**
- Modify: `backend/app/services/audit_pipeline.py`（在模块常量区之后新增模块级函数，约第 28 行 `_LLM_REVIEW_TIMEOUT_SEC` 之后）
- Test: `backend/tests/test_audit_channel_flags.py`（新建）

**Interfaces:**
- Produces: `_read_channel_flags(db) -> dict[str, bool]`，返回 `{"u": bool, "b": bool, "c": bool, "l": bool}`。Task 2 的 pipeline 改造依赖此函数名与返回结构。

- [ ] **Step 1: 写失败测试**

新建 `backend/tests/test_audit_channel_flags.py`：

```python
"""审核通道开关读取测试：_read_channel_flags"""

import pytest

from app.models.models import SystemConfig
from app.services.audit_pipeline import _read_channel_flags


class TestReadChannelFlags:
    """值约定：只有明确为 "false" 才关闭；缺失/其他值/读取异常一律开启。"""

    def test_default_all_enabled(self, db):
        flags = _read_channel_flags(db)
        assert flags == {"u": True, "b": True, "c": True, "l": True}

    def test_explicit_false_disables(self, db):
        db.add(SystemConfig(key="audit_channel_u_enabled", value="false"))
        db.add(SystemConfig(key="audit_channel_l_enabled", value="false"))
        db.commit()
        flags = _read_channel_flags(db)
        assert flags["u"] is False
        assert flags["l"] is False
        assert flags["b"] is True
        assert flags["c"] is True

    def test_false_case_insensitive_and_trimmed(self, db):
        db.add(SystemConfig(key="audit_channel_b_enabled", value="  False  "))
        db.commit()
        flags = _read_channel_flags(db)
        assert flags["b"] is False

    def test_non_false_values_stay_enabled(self, db):
        db.add(SystemConfig(key="audit_channel_b_enabled", value="true"))
        db.add(SystemConfig(key="audit_channel_c_enabled", value="0"))
        db.commit()
        flags = _read_channel_flags(db)
        assert flags["b"] is True
        assert flags["c"] is True

    def test_read_error_fails_open(self, db, monkeypatch):
        def _boom(*args, **kwargs):
            raise RuntimeError("db down")

        monkeypatch.setattr(db, "query", _boom)
        flags = _read_channel_flags(db)
        assert flags == {"u": True, "b": True, "c": True, "l": True}
```

- [ ] **Step 2: 运行测试确认失败**

Run: `cd backend && python -m pytest tests/test_audit_channel_flags.py -v`
Expected: FAIL，`ImportError: cannot import name '_read_channel_flags' from 'app.services.audit_pipeline'`

- [ ] **Step 3: 实现辅助函数**

在 `backend/app/services/audit_pipeline.py` 中，`_LLM_REVIEW_TIMEOUT_SEC` 常量定义之后（约第 28 行后）插入：

```python
# ---- 审核通道开关（system_config 键值，fail-open）----
_AUDIT_CHANNEL_FLAG_KEYS = {
    "u": "audit_channel_u_enabled",
    "b": "audit_channel_b_enabled",
    "c": "audit_channel_c_enabled",
    "l": "audit_channel_l_enabled",
}


def _read_channel_flags(db) -> dict[str, bool]:
    """读取审核通道开关。

    只有值明确为 "false"（大小写不敏感、去空白）才关闭；
    key 缺失、其他值或读取异常一律视为开启（fail-open，审核可用性优先）。
    """
    flags = {channel: True for channel in _AUDIT_CHANNEL_FLAG_KEYS}
    try:
        from ..models.models import SystemConfig

        rows = (
            db.query(SystemConfig)
            .filter(SystemConfig.key.in_(_AUDIT_CHANNEL_FLAG_KEYS.values()))
            .all()
        )
        values = {row.key: (row.value or "").strip().lower() for row in rows}
        for channel, key in _AUDIT_CHANNEL_FLAG_KEYS.items():
            if values.get(key) == "false":
                flags[channel] = False
    except Exception:
        logger.warning("[Pipeline] 读取审核通道开关失败，默认全部开启", exc_info=True)
    return flags
```

- [ ] **Step 4: 运行测试确认通过**

Run: `cd backend && python -m pytest tests/test_audit_channel_flags.py -v`
Expected: 5 passed

- [ ] **Step 5: 提交**

```bash
git add backend/tests/test_audit_channel_flags.py backend/app/services/audit_pipeline.py
git commit -m "feat(audit): add channel flag reader with fail-open defaults"
```

---

### Task 2: 管线接入通道开关（U / B / C / L）

**Files:**
- Modify: `backend/app/services/audit_pipeline.py`（6 处编辑，见下）
- Test: `backend/tests/test_audit_channel_flags.py`（追加源码级回归测试类）

**Interfaces:**
- Consumes: Task 1 的 `_read_channel_flags(db) -> dict[str, bool]`。
- Produces: `run_audit_pipeline` 内的局部变量 `channel_flags: dict[str, bool]` 与 `effective_llm_review: bool`（pipeline 内部使用，无外部调用方）。

说明：本项目的 pipeline 回归测试采用源码检查模式（参考 `backend/tests/test_audit_pipeline_file_path_scope.py` 用 `inspect.getsource` 验证关键结构），因为完整执行 pipeline 的 mock 成本过高。本任务沿用该模式。

- [ ] **Step 1: 追加失败测试**

在 `backend/tests/test_audit_channel_flags.py` 末尾追加：

```python
import inspect

from app.services.audit_pipeline import run_audit_pipeline


class TestChannelFlagWiring:
    """源码级回归：pipeline 必须读取 flags 并在四个通道处设卡。"""

    def test_flags_read_at_pipeline_start(self):
        source = inspect.getsource(run_audit_pipeline)
        assert "_read_channel_flags(db)" in source

    def test_channel_u_gated(self):
        source = inspect.getsource(run_audit_pipeline)
        assert 'channel_flags["u"]' in source

    def test_channel_b_gated(self):
        source = inspect.getsource(run_audit_pipeline)
        assert 'channel_flags["b"]' in source

    def test_channel_c_gated(self):
        source = inspect.getsource(run_audit_pipeline)
        assert 'channel_flags["c"]' in source

    def test_channel_l_master_switch(self):
        source = inspect.getsource(run_audit_pipeline)
        assert 'effective_llm_review = channel_flags["l"] and llm_review' in source
        # _batch_llm_review 必须收到 effective_llm_review 而不是原始 llm_review
        assert "call_llm_for_review, effective_llm_review," in source
```

- [ ] **Step 2: 运行测试确认失败**

Run: `cd backend && python -m pytest tests/test_audit_channel_flags.py::TestChannelFlagWiring -v`
Expected: 5 failed（`_read_channel_flags(db)` 只出现在辅助函数定义处，不在 `run_audit_pipeline` 源码内；4 个 gate 断言均失败）

- [ ] **Step 3: 编辑 1 — pipeline 启动时读取 flags**

在 `backend/app/services/audit_pipeline.py` 的 `run_audit_pipeline` 中，定位（约第 337-346 行）：

```python
        report = db.query(Report).filter(Report.id == report_id).first()
        if not report:
            fail_task(task_id, "报告不存在")
            _rollback_report_status()
            return


        skip_extraction = audit_only and bool(
```

替换为：

```python
        report = db.query(Report).filter(Report.id == report_id).first()
        if not report:
            fail_task(task_id, "报告不存在")
            _rollback_report_status()
            return

        channel_flags = _read_channel_flags(db)
        logger.info(
            "[Pipeline] 审核通道开关: U=%s B=%s C=%s L=%s",
            channel_flags["u"], channel_flags["b"], channel_flags["c"], channel_flags["l"],
        )

        skip_extraction = audit_only and bool(
```

- [ ] **Step 4: 编辑 2 — 修正过时注释**

定位 docstring 中（约第 296 行）：

```python
        3.5. 三通道审核（规则引擎 + DB验证 + 文字AI审核）
```

替换为：

```python
        3.5. 三通道审核（通道U UFA勾稽 + 通道B DB验证 + 通道C 文字AI审核，可经 system_config 开关禁用）
```

- [ ] **Step 5: 编辑 3 — 通道 U 设卡**

定位 `_run_numeric_subtask` 中（约第 703-726 行）整个通道 U 块：

```python
            # 通道 U: UFA 底稿提取与确定性数据稽核（DOCX only）
            try:
                from ..services.channel_u_service import run_channel_u

                channel_u = run_channel_u(
                    db=db,
                    report=report,
                    file_path=file_path_str,
                    disabled_rule_codes=disabled_codes,
                )
                if channel_u:
                    stamped_u = _stamp_issue_origin(
                        channel_u.issues,
                        issue_source="data_validator",
                        element_type="data",
                    )
                    numeric_issues.extend(stamped_u)
                    logger.info(
                        "[Pipeline] 通道U（UFA稽核）: %s issues, summary=%s",
                        len(channel_u.issues),
                        channel_u.summary,
                    )
            except Exception as e:
                logger.error(f"[Pipeline] 通道U异常（不阻塞）: {e}", exc_info=True)
```

替换为：

```python
            # 通道 U: UFA 底稿提取与确定性数据稽核（DOCX only）
            if channel_flags["u"]:
                try:
                    from ..services.channel_u_service import run_channel_u

                    channel_u = run_channel_u(
                        db=db,
                        report=report,
                        file_path=file_path_str,
                        disabled_rule_codes=disabled_codes,
                    )
                    if channel_u:
                        stamped_u = _stamp_issue_origin(
                            channel_u.issues,
                            issue_source="data_validator",
                            element_type="data",
                        )
                        numeric_issues.extend(stamped_u)
                        logger.info(
                            "[Pipeline] 通道U（UFA稽核）: %s issues, summary=%s",
                            len(channel_u.issues),
                            channel_u.summary,
                        )
                except Exception as e:
                    logger.error(f"[Pipeline] 通道U异常（不阻塞）: {e}", exc_info=True)
            else:
                logger.info("[Pipeline] 通道U已禁用（audit_channel_u_enabled=false），跳过")
```

- [ ] **Step 6: 编辑 4 — 通道 B 设卡**

定位（约第 728-729 行）：

```python
            # 通道 B: DB 验证
            if extracted_data:
```

替换为：

```python
            # 通道 B: DB 验证
            if not channel_flags["b"]:
                logger.info("[Pipeline] 通道B已禁用（audit_channel_b_enabled=false），跳过")
            elif extracted_data:
```

- [ ] **Step 7: 编辑 5 — 通道 C 设卡**

定位 `_run_text_subtask` 开头（约第 748-753 行）：

```python
        async def _run_text_subtask() -> list[IssueCandidate]:
            """文字类审核：LLM逐章节审核，含单章节重试"""
            text_issues: list[IssueCandidate] = []

            if not settings.LLM_API_KEY:
```

替换为：

```python
        async def _run_text_subtask() -> list[IssueCandidate]:
            """文字类审核：LLM逐章节审核，含单章节重试"""
            text_issues: list[IssueCandidate] = []

            if not channel_flags["c"]:
                logger.info("[Pipeline] 通道C已禁用（audit_channel_c_enabled=false），跳过文字类AI审核")
                update_task_progress(task_id, "parallel_audit", 0.7,
                                     extra={"subtask_text": {"status": "skipped", "issues": 0}})
                return text_issues

            if not settings.LLM_API_KEY:
```

- [ ] **Step 8: 编辑 6 — 通道 L 设卡（全局总闸）**

定位 Stage 4（约第 800-809 行）：

```python
        # ---- Stage 4: 问题入库 + LLM 并发复核 ----
        update_task_progress(task_id, "llm_review", 0.8)
        update_scan_log_stage(task_id, sub_stage="llm_review")

        rule_map = {r.code: r for r in db.query(Rule).all()}

        # 批量并发 LLM 复核
        review_results = await _batch_llm_review(
            issue_candidates, structured, rule_map, call_llm_for_review, llm_review,
        )
```

替换为：

```python
        # ---- Stage 4: 问题入库 + LLM 并发复核（通道 L，全局总闸 AND 请求级参数）----
        effective_llm_review = channel_flags["l"] and llm_review
        if not channel_flags["l"]:
            logger.info("[Pipeline] 通道L已禁用（audit_channel_l_enabled=false），跳过 LLM 复核")
        update_task_progress(task_id, "llm_review", 0.8)
        update_scan_log_stage(task_id, sub_stage="llm_review")

        rule_map = {r.code: r for r in db.query(Rule).all()}

        # 批量并发 LLM 复核
        review_results = await _batch_llm_review(
            issue_candidates, structured, rule_map, call_llm_for_review, effective_llm_review,
        )
```

- [ ] **Step 9: 运行测试确认通过**

Run: `cd backend && python -m pytest tests/test_audit_channel_flags.py -v`
Expected: 10 passed（5 个辅助函数测试 + 5 个源码级回归测试）

- [ ] **Step 10: 跑 pipeline 相关回归子集**

Run: `cd backend && python -m pytest tests/test_audit_pipeline_units.py tests/test_audit_pipeline_file_path_scope.py tests/test_channel_a_removed_from_pipeline.py tests/test_channel_u_service.py tests/test_channel_u_single_channel.py -v`
Expected: 全部 PASS（默认全开，行为不变）

- [ ] **Step 11: 提交**

```bash
git add backend/app/services/audit_pipeline.py backend/tests/test_audit_channel_flags.py
git commit -m "feat(audit): gate channels U/B/C/L via system_config flags"
```

---

### Task 3: 前端「审核通道」标签页

**Files:**
- Modify: `frontend/src/views/AdminView.vue`（5 处编辑，见下）

**Interfaces:**
- Consumes: 现有 `@/api/admin` 的 `getSystemConfig(key?: string)`（返回 `{ items: [{key, value, description}] }`）与 `updateSystemConfig(configs: { key: string; value: string; description?: string }[])`。
- Produces: 新 Tab `activeTab === 'channels'`，写入 Task 1/2 读取的 4 个 system_config key。

说明：AdminView 无单测惯例（项目前端测试集中在 audit-workbench 逻辑），本任务按 spec 以 `npm run build`（含 vue-tsc 类型检查）+ 手动验证为准。

- [ ] **Step 1: 添加状态**

在 `frontend/src/views/AdminView.vue` 中定位（约第 70-74 行）：

```ts
// 系统配置
const ufaTolerance = ref('0.01')
const analyticsManualHours = ref('1.54')
const analyticsHourlyRate = ref('550')
const configLoading = ref(false)
```

在其后插入：

```ts
// 审核通道开关
const channelU = ref(true)
const channelB = ref(true)
const channelC = ref(true)
const channelL = ref(true)
const channelLoading = ref(false)
```

- [ ] **Step 2: 添加加载/保存函数**

定位 `handleSaveConfig` 函数的结束位置（约第 188-190 行）：

```ts
  } catch (e) {
    toast?.error?.('保存配置失败')
  } finally {
    configLoading.value = false
  }
}
```

在其后插入：

```ts
async function loadChannelConfig() {
  channelLoading.value = true
  try {
    const data = await getSystemConfig()
    const map = Object.fromEntries(
      ((data.items as { key: string; value: string }[]) || []).map((i) => [i.key, i.value]),
    )
    channelU.value = map.audit_channel_u_enabled !== 'false'
    channelB.value = map.audit_channel_b_enabled !== 'false'
    channelC.value = map.audit_channel_c_enabled !== 'false'
    channelL.value = map.audit_channel_l_enabled !== 'false'
  } catch (e) {
    console.error('加载审核通道配置失败', e)
  } finally {
    channelLoading.value = false
  }
}

async function handleSaveChannels() {
  channelLoading.value = true
  try {
    await updateSystemConfig([
      { key: 'audit_channel_u_enabled', value: String(channelU.value), description: '审核通道U：UFA 底稿勾稽（仅 DOCX）' },
      { key: 'audit_channel_b_enabled', value: String(channelB.value), description: '审核通道B：DB 数值验证' },
      { key: 'audit_channel_c_enabled', value: String(channelC.value), description: '审核通道C：文字 AI 审核' },
      { key: 'audit_channel_l_enabled', value: String(channelL.value), description: '审核通道L：LLM 并发复核（全局总闸）' },
    ])
    toast?.success?.('审核通道配置已保存，下次审核生效')
  } catch (e) {
    toast?.error?.('保存通道配置失败')
  } finally {
    channelLoading.value = false
  }
}
```

- [ ] **Step 3: watch 中加载**

定位（约第 432-438 行）：

```ts
watch(activeTab, (tab) => {
  if (tab === 'users' && users.value.length === 0) loadUsers()
  if (tab === 'logs' && auditLogs.value.length === 0) loadAuditLogs()
  if (tab === 'scanner') loadScannerStatus()
  if (tab === 'sysconfig') loadSystemConfig()
  if (tab === 'pageconfig' && pageModules.value.length === 0) loadPageModules()
```

在 `if (tab === 'sysconfig') loadSystemConfig()` 一行之后插入：

```ts
  if (tab === 'channels') loadChannelConfig()
```

- [ ] **Step 4: tab-bar 新增标签**

定位（约第 668 行）：

```html
      <span class="tab-item" :class="{ active: activeTab === 'pageconfig' }" @click="activeTab = 'pageconfig'">🛠️ 页面配置管理</span>
```

在其后插入：

```html
      <span class="tab-item" :class="{ active: activeTab === 'channels' }" @click="activeTab = 'channels'">🚦 审核通道</span>
```

- [ ] **Step 5: 新增 Tab 内容卡片**

定位「全局配置」卡片的结束与「新增用户弹窗」注释之间（约第 889-891 行）：

```html
        <div style="margin-top: 16px;">
          <button class="btn btn-primary" :disabled="configLoading" @click="handleSaveConfig">{{ configLoading ? '保存中...' : '保存' }}</button>
        </div>
      </div>
    </div>

    <!-- 新增用户弹窗 -->
```

在 `</div>`（卡片结束）与 `<!-- 新增用户弹窗 -->` 之间插入：

```html
    <!-- 审核通道 -->
    <div v-if="activeTab === 'channels'" class="card">
      <div class="card-header">
        <span class="card-title">审核通道</span>
      </div>
      <div class="form-container" style="padding: 20px;">
        <div class="form-group" style="max-width: 560px;">
          <label style="display: flex; align-items: center; gap: 8px;">
            <input type="checkbox" v-model="channelU"> 通道 U · UFA 底稿勾稽
          </label>
          <div style="font-size: 12px; color: var(--text-sub); margin-top: 4px;">仅 DOCX；提取 UFA 底稿并做确定性数值勾稽，不依赖 LLM。</div>
        </div>
        <div class="form-group" style="max-width: 560px; margin-top: 16px;">
          <label style="display: flex; align-items: center; gap: 8px;">
            <input type="checkbox" v-model="channelB"> 通道 B · DB 数值验证
          </label>
          <div style="font-size: 12px; color: var(--text-sub); margin-top: 4px;">提取数据与库内数据比对，不依赖 LLM。</div>
        </div>
        <div class="form-group" style="max-width: 560px; margin-top: 16px;">
          <label style="display: flex; align-items: center; gap: 8px;">
            <input type="checkbox" v-model="channelC"> 通道 C · 文字 AI 审核
          </label>
          <div style="font-size: 12px; color: var(--text-sub); margin-top: 4px;">LLM 逐章节审查文字表述；未配置 LLM_API_KEY 时自动跳过。</div>
        </div>
        <div class="form-group" style="max-width: 560px; margin-top: 16px;">
          <label style="display: flex; align-items: center; gap: 8px;">
            <input type="checkbox" v-model="channelL"> 通道 L · LLM 并发复核
          </label>
          <div style="font-size: 12px; color: var(--text-sub); margin-top: 4px;">对已发现问题做 LLM 二次复核（并发 ≤5、超时 5 分钟）。全局总闸：关闭时任何审核都不做 LLM 复核。</div>
        </div>
        <div style="margin-top: 16px;">
          <button class="btn btn-primary" :disabled="channelLoading" @click="handleSaveChannels">{{ channelLoading ? '保存中...' : '保存' }}</button>
        </div>
        <div style="font-size: 12px; color: var(--text-sub); margin-top: 8px;">开关保存后对下一次审核生效（批量管线与手动触发均受控）；进行中的任务不受影响。</div>
      </div>
    </div>
```

- [ ] **Step 6: 类型检查 + 构建验证**

Run: `cd frontend && npm run build`
Expected: vue-tsc 无类型错误，vite build 成功

- [ ] **Step 7: 提交**

```bash
git add frontend/src/views/AdminView.vue
git commit -m "feat(frontend): add audit channel toggles tab in admin view"
```

---

### Task 4: 全量回归验证

**Files:** 无改动，仅验证。

- [ ] **Step 1: 后端全量测试**

Run: `cd backend && python -m pytest tests/ -q`
Expected: 全部 PASS（默认全开，现有行为不变）。若有与本改动无关的既有失败，先确认该失败在 main 分支改动前就存在（`git stash` 后重跑该用例对比），再决定是否阻塞。

- [ ] **Step 2: 前端测试 + 构建**

Run: `cd frontend && npm run test && npm run build`
Expected: vitest 全部 PASS，构建成功

- [ ] **Step 3: 手动验证（需起本地服务）**

1. 启动后端与前端，登录管理员账号进入「系统管理 → 🚦 审核通道」。
2. 确认 4 个开关默认全开；关闭通道 L 并保存，刷新页面确认保持关闭。
3. 触发一次手动审核，确认后端日志出现 `审核通道开关: U=True B=True C=True L=False` 与 `通道L已禁用（audit_channel_l_enabled=false），跳过 LLM 复核`，且审核正常完成。
4. 重新打开通道 L 并保存。

---

## Self-Review 记录

- Spec 覆盖：配置 key 约定（Task 1）、fail-open（Task 1）、U/B/C/L 设卡与 L 总闸（Task 2）、过时注释修正（Task 2 Step 4）、前端 Tab（Task 3）、后端单测与回归（Task 1/2/4）、前端手动验证（Task 4 Step 3）。无遗漏。
- 占位符扫描：无 TBD/TODO；所有代码步骤均含完整代码。
- 类型一致性：`_read_channel_flags(db) -> dict[str, bool]` 在 Task 1 定义、Task 2 消费，键 `"u"/"b"/"c"/"l"` 一致；`effective_llm_review` 变量名在测试断言与实现中一致；前端读写 key 与后端 `_AUDIT_CHANNEL_FLAG_KEYS` 一致。
