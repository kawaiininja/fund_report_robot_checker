# 记忆模块设计（能力中心「我的记忆」）

- 日期：2026-08-04
- 状态：已确认（brainstorm 六节设计逐节通过）
- 范围：能力中心新增记忆 tab；记忆由 LLM 提议、人确认，生效后回流注入机器人对话 / 通道 C / 通道 L

## 1. 背景与目标

系统积累两类高价值经验：① 用户与审文机器人对话中的反馈与共识；② LLM 审核文档时问题处理的解决方案。当前这些经验随会话/问题流转即消散。本模块将其沉淀为**记忆文件**（Markdown），在能力中心提供「🧠 我的记忆」tab 做列表与治理，并将生效记忆**回流注入**后续 LLM 场景，指导其行为（类似 Claude Code auto-memory 的产品化形态）。

### 已确认的关键决策

| 决策点 | 结论 |
|---|---|
| 记忆用途 | 沉淀 + 回流给 LLM（影响后续对话/审核行为） |
| 生成方式 | LLM 提议 + 人确认（pending 队列，rule_admin+ 确认后生效） |
| 存储形态 | 文件系统 Markdown（复用 issue_library 模式，Git 可追踪） |
| 作用范围 | 全局共享，frontmatter 记录来源溯源 |
| 注入场景 | 机器人对话、通道 C 文字审核、通道 L 技能审核（全量注入，预留检索升级） |
| 触发方式 | 事件驱动提炼（问题解决 / 会话结束），不依赖 LLM 自觉 |

## 2. 目录结构与记忆文件格式

```
docs/knowledge_base/memory/
├── pending/                    # LLM 提议、待人确认
├── confirmed/                  # 已生效，会被注入 LLM
│   └── MEMORY_INDEX.md         # 索引：每行一条（标题 + 文件名 + 场景标签）
└── archived/                   # 废弃保留区（删除时移入而非物理删除）
```

记忆文件格式（一个记忆一个 md，YAML frontmatter + 正文）：

```markdown
---
name: 2026-08-04-净值披露口径混淆
title: 季报净值披露口径必须与管理人报告一致
tags: [净值披露, 口径一致性]
scopes: [chat, text_audit, channel_l]   # 注入到哪些场景
source:
  type: issue_resolution                # issue_resolution | chat_feedback | manual
  ref: report_id/issue_id 或 session_id  # 溯源
created_at: 2026-08-04T10:23:00+08:00
confirmed_by: zhangsan                   # 确认人（pending 时为空）
---

（正文：经验内容，Markdown）
```

要点：

- 文件名即 `name`，日期前缀，全局唯一；`MEMORY_INDEX.md` 由后端在确认/编辑/废弃时自动重建，是注入时的加载入口，也供人浏览与长度控制。
- `scopes` 控制注入场景，默认三个场景全选；`source.type` 增加 `manual` 枚举（手动新建）。
- 存储复用 `issue_library.py` 的文件系统模式：`_safe_resolve` 防路径穿越、`.md` 扩展名白名单。

## 3. 提议流水线（事件驱动提炼）

两个事件触发点，均在后端异步执行，不阻塞主流程：

**触发点 1：审核问题标记「已解决」**
- 钩子位置：`PATCH /issues/{id}/status` 转换到已解决态（`routers/issues.py`），提交后触发后台任务。
- 提炼输入：问题标题/描述、`ai_suggestion`、章节、处理结果、报告类型。

**触发点 2：机器人对话会话结束**
- 钩子位置：`robot_service` 会话结束/超时归档时。
- 提炼输入：整段 `RobotChatMessage` 对话记录（用户反馈与共识/纠正）。

公共提炼服务 `services/memory_service.py`：

```
propose_from_issue(issue, db) / propose_from_chat(session_id, db)
    → 构造提炼 prompt（附带已有 confirmed + pending 标题索引，供 LLM 去重参考）
    → LLM 返回 JSON：{ memorable: bool, title, tags, scopes, content }
    → memorable=true 时写 pending/<date>-<slug>.md
```

- **去重**：提炼 prompt 附带现有标题索引，LLM 判断重复时返回 `memorable: false`；一期不做向量去重。
- **失败降级**：提炼 LLM 调用失败仅记日志，绝不影响问题状态流转或对话流程。
- **并发安全**：文件名冲突追加 4 位随机后缀；写文件走临时文件 + 原子 rename。

## 4. API 与权限

新增 `routers/memory.py`（挂载 `/api/memory`），结构与 `issue_library.py` 同构：

| 方法 | 路径 | 说明 | 权限 |
|---|---|---|---|
| GET | `/api/memory` | 列表，query: `state=pending\|confirmed\|archived`；返回 name/title/tags/scopes/source/更新时间/确认人 | 登录可读 |
| GET | `/api/memory/{name}` | 读取单个记忆全文（frontmatter + 正文） | 登录可读 |
| POST | `/api/memory` | 手动新建（直接进 confirmed） | rule_admin+ |
| PUT | `/api/memory/{name}` | 编辑标题/标签/scopes/正文 | rule_admin+ |
| POST | `/api/memory/{name}/confirm` | pending → confirmed（记录 confirmed_by，重建索引） | rule_admin+ |
| POST | `/api/memory/{name}/archive` | pending/confirmed → archived | rule_admin+ |
| DELETE | `/api/memory/{name}` | 物理删除（限 archived 内文件） | rule_admin+ |

- 权限沿用能力中心文字审核惯例：所有登录角色可读，`rule_admin` 及以上可写；后端 `require_role` 为最终防线。
- 确认/废弃即文件移动 + 原子重建 `MEMORY_INDEX.md`；索引重建失败不影响文件状态（下次操作自愈重建）。
- 所有写操作记 `AuditLog`（`log_action`，old_value/new_value 记 frontmatter 差异）。

## 5. 前端「我的记忆」tab

`CapabilityCenterView.vue` 新增第 4 个 tab：`🧠 我的记忆`（key: `memory`，加入 `VALID_TABS` 支持 `?tab=memory` 深链；切到才加载，与现有 tab 一致）。

布局：

```
┌────────────────────────────────────────────────────┐
│ [待确认(3)] [已生效(12)] [已归档]      [+ 手动新建] │ ← 状态 chip 行 + 新建按钮(可写角色可见)
├────────────────────────────────────────────────────┤
│ ● 季报净值披露口径必须与管理人报告一致               │
│   标签: 净值披露/口径   场景: 全部   来源: 问题处理  │
│   2026-08-04 10:23                                  │
└────────────────────────────────────────────────────┘
点击条目 → 展开详情：markdown 正文 + frontmatter 信息
待确认条目操作: [✓ 确认生效] [✗ 废弃] [编辑]
已生效条目操作: [编辑] [归档]
```

- 列表项显示 title、tags、scopes（图标化：💬对话/✍️文字审核/🤖技能）、source.type 徽标、时间。
- 详情正文一期用纯文本 pre 渲染，不引入新 markdown 依赖。
- 编辑/新建弹窗：title、tags（逗号分隔）、scopes（多选 checkbox）、正文 textarea；frontmatter 由后端组装，前端不直接编辑 YAML。
- 来源跳转：source 为 issue_resolution 时显示「查看来源问题」链接（跳审核工作台对应 issue）；chat_feedback 仅展示 session 标识。
- 权限按 `canEditTextAudit` 同款计算属性（rule_admin+）控制按钮显隐；待确认数量在 tab 名挂角标。
- 新增 `frontend/src/api/memory.ts` 封装接口；toast 复用现有 inject。

## 6. 注入逻辑（记忆回流到 LLM）

公共入口（`services/memory_service.py`）：

```python
def load_memory_block(scope: str, max_chars: int = 6000) -> str:
    """读取 confirmed/ 中 scopes 含该场景的记忆，拼成 prompt 片段。
    无记忆或目录为空时返回空串（调用方跳过注入，不改变现有行为）。"""
```

- **拼接格式**：每条记忆为 `### <title>\n<正文>`，按确认时间倒序；头部加引导语（"以下为你过往积累的工作记忆，请在审核/回答时遵循："）。
- **长度控制**：超限按时间从新到旧截断（新记忆优先），尾部注明"另有 N 条记忆未加载"。`max_chars` 默认 6000，做成 `SystemConfig` 可调配（`memory_inject_max_chars`）。
- **三个注入点**：
  1. 机器人对话（`robot_service`）：调 LLM 前把 `load_memory_block('chat')` 附加到 system prompt 末尾。
  2. 通道 C 文字审核（`text_auditor`）：拼接维度 prompt 时注入 `load_memory_block('text_audit')`，放在角色指令之后。
  3. 通道 L 技能审核（`channel_l_runtime`）：构造技能执行 prompt 时注入 `load_memory_block('channel_l')`。
- **降级**：目录不存在/读取失败 → 返回空串并记日志，审核/对话不因记忆模块出错而失败。
- **缓存**：confirmed 内容按 scope 做进程内 60s TTL 缓存；确认/编辑/归档主动失效缓存。
- **暂不做**：相关性检索、向量匹配（tags/scopes 已预留，可平滑升级）。

## 7. 错误处理

| 场景 | 行为 |
|---|---|
| 提炼 LLM 调用失败/超时 | 记 warning 日志，主流程不受影响；不重试 |
| 提炼返回非法 JSON / 缺字段 | 记日志丢弃，不写 pending |
| pending 写入文件名冲突 | 追加 4 位随机后缀；磁盘写失败记 error 日志 |
| confirmed 目录不存在/索引损坏 | `load_memory_block` 返回空串；索引下次写操作自愈重建 |
| 并发确认同一 pending 文件 | 第二个请求得 404/409，前端 toast 提示刷新 |
| 非法文件名/路径穿越 | 400（`_safe_resolve` 模式） |
| 越权写操作 | 403（`require_role`） |

## 8. 测试策略

- **后端单测**（pytest，`backend/tests/`）：
  - `memory_service`：propose 写 pending（mock LLM 返回 memorable true/false）、去重提示构造、文件名冲突、load_memory_block 的 scope 过滤/截断/缓存失效。
  - `routers/memory`：列表按 state 分流、confirm/archive 文件移动与索引重建、权限（reviewer 写操作 403）、路径穿越 400。
  - 事件钩子：issue 状态到已解决时触发 propose（mock）、失败不影响 200 响应。
  - 注入点：三个通道构造 prompt 时记忆片段出现/空目录时不出现。
- **前端测试**（vitest，参照 `capabilityCenter.spec.ts`）：
  - tab 渲染与 `?tab=memory` 深链、按状态切换列表、确认/废弃按钮按角色显隐、确认后列表刷新与 toast。
- 所有提炼测试 mock `llm_client`，不接真 LLM。

## 9. 非目标（YAGNI）

- 记忆相关性检索 / 向量匹配注入
- 按用户隔离的记忆库
- 记忆的版本历史与 diff（Git 已兜底）
- 前端 markdown 渲染器升级
- 通道 L 之外的 worker 侧注入配置 UI
