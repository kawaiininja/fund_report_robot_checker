# 审核通道开关（U / B / C / L）设计

- 日期：2026-07-24
- 状态：已确认（方案 A）
- 涉及页面：系统管理（AdminView）
- 涉及管线：`audit_pipeline.run_audit_pipeline`（批量自动处理与手动触发审核共用）

## 背景与目标

批量处理流程的"审文审核"阶段目前固定执行三个审核通道：

| 通道 | 职责 | 实现位置 |
|---|---|---|
| U | UFA 底稿提取与确定性数据稽核（仅 DOCX） | `channel_u_service.run_channel_u` |
| B | DB 数值验证 | `db_validator.run_db_validation` |
| C | 文字类 AI 审核（LLM 逐章节） | `text_auditor.run_text_audit` |

此外还有一步 LLM 并发复核（`_batch_llm_review`，并发 ≤5、超时 5 分钟），本次将其定义为**通道 L**。

目标：在"系统管理"页面新增一个标签页，用 4 个独立开关控制 U / B / C / L 是否参与文档审核；批量管线和手动触发审核同时受控。

## 已确认的决策

1. **通道 L 与请求级 `llm_review` 的关系**：全局开关为总闸。全局关闭 L 时任何审核都不做 LLM 复核；全局开启时才看请求里的 `llm_review` 参数（现有行为）。
2. **作用范围**：批量自动处理管线和审核工作台手动触发审核两者都受控（两者都汇聚到 `run_audit_pipeline`）。
3. **方案**：复用 `system_config` 键值表与现有 `GET/POST /admin/system-config` 接口，不新建表、不加迁移、不加新路由。

## 架构

```
AdminView 新 Tab「🚦 审核通道」
   → POST /admin/system-config（现有接口，4 个新 key）
   → system_config 表（现有表，零迁移）
   → run_audit_pipeline 启动时读一次（快照语义）
   → 各通道执行处按 flag 跳过
```

配置 key（缺失时默认开启，保持现状行为）：

- `audit_channel_u_enabled`
- `audit_channel_b_enabled`
- `audit_channel_c_enabled`
- `audit_channel_l_enabled`

值约定：只有明确为 `"false"` 才关闭，其余（缺失、`"true"`、其他任意值）一律视为开启（fail-open，审核可用性优先）。

## 后端改动（仅 `backend/app/services/audit_pipeline.py`）

1. 新增 `_read_channel_flags(db) -> dict[str, bool]`：一次性查询 4 个 key，按上述值约定解析；查询异常时 fail-open 全开并记 warning 日志，不阻塞审核。
2. `run_audit_pipeline` 开头读取 flags 并打 info 日志（记录本次各通道启停状态）。
3. `_run_numeric_subtask`：
   - U 关闭 → 跳过 `run_channel_u`，记 info 日志；
   - B 关闭 → 跳过 `run_db_validation`，记 info 日志。
4. `_run_text_subtask`：C 关闭 → 走与"未配置 LLM_API_KEY"相同的 skipped 路径（进度标记 `skipped`，返回空列表）。
5. 通道 L（Stage 4）：计算 `effective_llm_review = flags["l"] and llm_review`，传给 `_batch_llm_review`。L 关闭时复用现有 `llm_review=False` 路径：所有 issue 保留、标记未复核，完全不发起 LLM 调用。
6. 同时修正文件头部过时注释（第 296 行"三通道审核（规则引擎 + DB验证 + 文字AI审核）"），更新为 U / B / C 的实际描述。

无新路由、无新模型、无数据库迁移。

## 前端改动（仅 `frontend/src/views/AdminView.vue`）

1. tab-bar 新增 `🚦 审核通道`（`activeTab = 'channels'`）；`watch(activeTab)` 中加载通道配置。
2. 新 card：4 个开关（checkbox），每个带名称与一句话说明：
   - 通道 U：UFA 底稿勾稽（仅 DOCX，确定性数值稽核）
   - 通道 B：DB 数值验证（提取数据与库内数据比对）
   - 通道 C：文字 AI 审核（LLM 逐章节审查文字表述）
   - 通道 L：LLM 并发复核（对已发现问题做二次复核，全局总闸）
3. 底部保存按钮；读写复用现有 `getSystemConfig` / `updateSystemConfig`（与"全局配置"Tab 同一套 API），缺省值 `true`。

## 数据流与边界

- 管理员保存 → 写入 DB → **下一次**审核生效；进行中的任务不受影响（快照语义）。
- U / B / C 全关 → issue 为空，管线正常完成，报告显示"未发现问题"。
- L 关闭 → 前端审核进度中"LLM 复核"步骤仍会出现但不发起实际 LLM 调用；实现时核对进度展示，必要时标记跳过。
- 配置读取异常 → fail-open 全开 + warning 日志，不阻塞审核。

## 测试

- 后端单测：
  - `_read_channel_flags`：缺省全开 / 显式 `"false"` / 读取异常 fail-open。
  - pipeline 级：mock 四个通道函数（`run_channel_u`、`run_db_validation`、`run_text_audit`、`_batch_llm_review`），分别验证 U / B / C 关闭时不被调用；L 关闭时 `_batch_llm_review` 收到 `llm_review=False` 且不发起 LLM 调用。
- 回归：现有测试默认全开，行为不变，全部通过。
- 前端：手动验证 Tab 读写、保存后刷新保持、开关对审核行为生效。

## 非目标（YAGNI）

- 不做 per-channel 参数配置（如 L 的并发数 / 超时时间）。
- 不做请求级覆盖全局开关的 UI。
- 不改动 Rules 管理页 / UnifiedRule / dry-run API。
