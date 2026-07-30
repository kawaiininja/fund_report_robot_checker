# 通道 C（文字 AI 审核）规则与提示词可配置化 — 设计文档

- 日期：2026-07-30
- 状态：已确认（方案 A：专用通道C配置表）
- 前置调研：`text_auditor.py` 现状梳理（5 维度、7 条章节规则、TEXT-CROSS-001、执行参数硬编码）

## 1. 背景与目标

通道 C 的校验规则目前全部硬编码在 `backend/app/services/text_auditor.py`（`AUDIT_DIMENSIONS`、`_TEXT_AUDIT_PROMPT`、`_SECTION_AUDIT_RULES`）和 `audit_pipeline.py`（置信度降级阈值 0.6）中，未接入统一规则表族，改规则必须改代码发版。

**目标**：通道 C 的所有规则条目、提示词片段、执行参数在前端页面可见、可配置，保存即生效（热重载），支持按报告类型覆盖。

**已确认的决策**：

| 决策点 | 结论 |
|---|---|
| 配置粒度 | 全局默认 + 按报告类型（annual/semi/quarterly）覆盖 |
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

代码内保留一份内置默认值作为兜底快照：配置表为空或快照加载失败时回落，保证现网行为不劣化。

## 3. 数据模型

一个 Alembic 迁移新增 3 张表（不修改已应用的迁移）。

### 3.1 `text_audit_rule` — 规则条目

维度定义、章节专项要求、禁用词统一为一张表，`rule_type` 区分。

| 字段 | 类型 | 说明 |
|---|---|---|
| id | UUID PK | |
| rule_type | String(30) | `dimension` / `section_requirement` / `banned_word` |
| code | String(50) | 如 `disclosure_completeness`、`sec4`、`保证`；(rule_type, code, report_type) 唯一 |
| name | String(200) | 显示名 |
| content | Text | 规则文本（维度描述 / 章节要求 / 禁用词及理由） |
| default_severity | String(10) | danger/warning/info，默认 warning |
| report_type | String(20) | `''`=全局默认；annual/semi/quarterly=类型覆盖 |
| enabled | Boolean | 默认 true；类型行 enabled=false 可压掉全局行 |
| sort_order | Integer | prompt 内排序 |
| created_at / updated_at | DateTime | |

注：全局行 `report_type` 存空字符串 `''` 而非 NULL（Postgres 唯一索引中 NULL 互不相等，会导致全局行唯一约束失效）；查询全局行用 `report_type = ''`。3.2、3.3 同理。

### 3.2 `text_audit_prompt_segment` — prompt 片段

安全约束和输出 JSON schema 不入库，代码锁定。

| 字段 | 类型 | 说明 |
|---|---|---|
| id | UUID PK | |
| segment_key | String(50) | `role_instruction`（角色与总纲）/ `cross_check_instruction`（交叉审核引导）/ `dimension_extra`（维度补充说明，配合 `dimension_code`） |
| dimension_code | String(50) NULL | 仅 `dimension_extra` 使用，标记补充说明挂到哪个维度 |
| template_text | Text | 片段文本，支持白名单占位符（`{section_title}`、`{section_text}`、`{relevant_rules}` 等） |
| report_type | String(20) | 同 3.1 覆盖机制；(segment_key, dimension_code, report_type) 唯一 |
| enabled | Boolean | 默认 true |
| version | Integer | 展示用递增号，每次保存 +1 |
| created_at / updated_at | DateTime | |

### 3.3 `text_audit_config` — 执行参数 KV

| key | 默认值 | 说明 |
|---|---|---|
| confidence_downgrade_threshold | 0.6 | 低于此值的 danger/warning 降级为 info |
| section_max_chars | 6000 | 单章节送审截断长度 |
| section_timeout_sec | 120 | 单章节 LLM 调用超时 |
| section_max_retries | 1 | 单章节最大重试次数 |
| cross_check_max_sections | 10 | 交叉审核最多章节数 |
| cross_check_excerpt_chars | 500 | 交叉审核每章节摘要长度 |

每 key 一行，字段：key / value(Text，按 key 白名单做类型解析) / report_type(`''`=全局) / description / updated_at。

### 3.4 覆盖合并规则

运行时按 `report_type` 查询：同 code / segment_key / key 存在类型行则用类型行，否则用全局行；类型行 `enabled=false` 可压掉（禁用）对应全局行。

## 4. 后端组件

### 4.1 `services/text_audit_config_service.py`（新增）

- `get_snapshot(report_type) -> TextAuditSnapshot`：按覆盖规则合并全局+类型行，返回不可变快照（dimensions / section_requirements / banned_words / prompt_segments / exec_params）
- 进程内缓存 `{report_type: (revision, snapshot)}`，读时比对 `ruleset_revision`，一致则命中缓存，审核热路径零 DB 开销
- `invalidate()`：bump `ruleset_revision` + `broadcast_reload()`；worker 端 `_do_reload` 钩子中增加清理通道 C 缓存
- 兜底：`get_snapshot` 异常或维度为空 → 返回代码内置默认快照（当前线上行为的快照化），记 warning 日志

### 4.2 `services/prompt_assembler.py`（新增，纯函数，可独立单测）

```
build_section_prompt(snapshot, section_id, title, text) -> str
build_cross_check_prompt(snapshot, summaries) -> str
```

- 骨架（安全约束 + 输出 JSON schema + 占位符）代码锁定
- 从快照注入：启用的维度清单（名称+描述+severity）、该章节命中的专项要求、禁用词清单、prompt 片段
- 占位符渲染用白名单逐项替换，不用 `str.format` 全文渲染（避免片段文本中的 `{` 破坏渲染）

### 4.3 `services/text_auditor.py`（改造）

- 删除 `AUDIT_DIMENSIONS` / `_TEXT_AUDIT_PROMPT` / `_SECTION_AUDIT_RULES` 常量，改为调用 assembler
- 截断长度、超时、重试次数从快照 `exec_params` 读
- `run_text_audit` 签名增加 `report_type` 参数用于选快照

### 4.4 `services/audit_pipeline.py`（小改）

- 置信度降级阈值 0.6 改为从快照 `exec_params.confidence_downgrade_threshold` 读
- 调用 `run_text_audit` 时传入 `report.report_type`

## 5. 数据流（一次审核）

```
pipeline(report_type="annual")
  → snapshot = config_service.get_snapshot("annual")     # 缓存命中则零查询
  → 每章节: prompt = assembler.build_section_prompt(snapshot, ...)
  → LLM 调用（超时/重试参数来自 snapshot.exec_params）
  → pipeline 按 snapshot 的 confidence_threshold 做降级
  → 产出 IssueCandidate(issue_source="ai_audit")          # 不变
```

## 6. REST API

`routers/text_audit_config.py`，挂在 `/api/text-audit-config`，复用现有 admin 鉴权 + `rule_admin` 角色。所有写操作成功后统一 `invalidate()`。

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/rules?report_type=` | 规则条目列表（全局+类型行，带生效标记） |
| POST | `/rules` | 新增规则条目 |
| PUT | `/rules/{id}` | 修改规则条目 |
| DELETE | `/rules/{id}` | 删除；仅允许删类型覆盖行，全局行走 enabled=false |
| GET | `/prompt-segments?report_type=` | prompt 片段列表 |
| PUT | `/prompt-segments/{id}` | 片段编辑（占位符白名单校验，非法 400） |
| GET | `/exec-params?report_type=` | 执行参数读取 |
| PUT | `/exec-params` | 执行参数修改（Pydantic 范围校验） |
| GET | `/preview-prompt?report_type=&section_id=` | 拼装预览：返回该章节最终 prompt 全文 |
| POST | `/reload` | 手动触发全 worker 刷新（调试用） |

## 7. 前端页面

`RulesView.vue`（`/rules` 规则引擎页，现有 tab-bar 结构：classification / fundInfo / extraction / reconciliation / accountExtraction / formulaEditor）新增 `textAudit` Tab「文字审核」。

顶部报告类型切换（全局默认 / 年报 / 半年报 / 季报），下方四个分区：

1. **审核维度** — 表格：名称、描述、默认级别（下拉）、启停开关、排序；行内编辑
2. **章节专项要求** — 表格：章节（sec1-7 下拉）、要求文本、启停
3. **禁用词库** — 词条 + 理由 + 级别；支持批量导入（粘贴换行文本）
4. **提示词与参数** — 左侧片段编辑器（textarea + 占位符提示），右侧实时预览面板调 `/preview-prompt`；下方执行参数表单（数字输入带 min/max）

类型覆盖交互：类型 Tab 下展示"继承自全局"的灰色行，点击"覆盖"生成类型行副本后可改；类型行可"恢复继承"（删除覆盖行）。

## 8. 错误处理

| 场景 | 行为 |
|---|---|
| 配置表为空（新部署） | 迁移 seed 内置默认值；seed 缺失时回落代码兜底快照 |
| 片段含非法占位符 | 保存时 API 校验拒绝（400 + 白名单提示） |
| 执行参数越界（如 timeout<1） | 保存时 Pydantic 范围校验拒绝 |
| 快照加载异常（DB 抖动） | 用上次内存快照；首次启动失败用代码兜底快照 |
| LLM 超时/429 | 沿用现有重试逻辑，仅参数来源变化 |

## 9. 测试策略

| 层 | 内容 |
|---|---|
| 单测 | `prompt_assembler`：维度/章节/禁用词注入、覆盖合并、占位符渲染、禁用行压掉全局行；`config_service`：缓存命中/失效、兜底快照 |
| API 测试 | CRUD 全路径、占位符/参数校验 400、全局行禁止 DELETE、保存后 revision 递增 |
| 集成 | 改配置 → 不重启进程 → 下一次 `run_text_audit` 用新 prompt（mock LLM 断言 prompt 内容含新禁用词） |
| 回归 | 现有 `text_auditor` 相关测试保持绿；兜底快照与当前线上 prompt 等价（快照对比测试） |

## 10. 实施范围外（YAGNI）

- 草稿/发布版本流与历史回滚（本期不做，表上 `version` 字段仅展示）
- 接入统一规则表族 UnifiedRule（治理统一性由前端规则中心入口收敛弥补）
- 交叉审核 prompt 的章节摘要截取策略可配置化（参数已入库，算法不变）
