# Robot Chat Panel 体验优化 — 设计文档

日期：2026-07-22
状态：已批准

## 背景与目标

审文对话面板（RobotChatPanel）三项体验优化：

1. **去除思考过程**：聊天区不再展示"语义理解 / 检索知识图谱 / 查询审核数据库"等 thinking 气泡
2. **手工开启新对话**：头部按钮一键清空当前会话开始新对话
3. **保留对话历史**：刷新/重开面板恢复当前会话；历史会话列表可切换继续聊

## 用户确认的关键决策

| 决策点 | 结论 |
|---|---|
| 历史记录体验 | 恢复当前会话 + 历史会话列表切换（两者都要） |
| 历史列表形态 | 右侧滑出抽屉，覆盖聊天区（见预览） |
| 思考过程去除方式 | 纯前端忽略 thinking 事件，后端 SSE 协议与路由逻辑不变 |

## 设计

### 1. 去除思考过程（纯前端）

`stores/audit.ts` 的 `sendRobotChat` 收到 `thinking` 事件不再 push 进 `robotMessages`。后端 `routers/robot.py` 的 thinking 事件照常发送（SSE 协议不变，后端测试零影响）。

- 流式进行中的反馈：输入框 placeholder 切换为"正在回答..."（`robotLoading` 驱动）
- 中止提示"⏹ 已中止"不再使用 thinking 气泡样式，改为居中的灰色状态条（`role: 'system'` 风格渲染），它是对话状态而非思考过程

### 2. 新对话按钮（纯前端）

头部操作区加 ✚ 按钮（位于 🕐 与 ✕ 之间）。点击行为：

1. `stopRobotChat()` 中止在途流
2. `robotSessionId = null`，`robotMessages = []`
3. 删除 `localStorage('robot_session_id')`
4. 面板回到欢迎语；下次发送由后端分配新 session_id

### 3. 对话历史

**恢复当前会话**：
- `session` 事件到达时把 `session_id` 写入 `localStorage('robot_session_id')`
- 面板 `onMounted` 时若 localStorage 有值且 `robotMessages` 为空，调已有 `GET /api/robot/history/{session_id}` 回填

**新端点 `GET /api/robot/sessions`**（routers/robot.py）：
- 聚合当前用户的 `RobotChatMessage`，按 session_id 分组
- 返回最近 20 个会话，按最后活跃时间倒序：
  ```json
  {"sessions": [{"session_id": "...", "title": "首条用户消息前40字", "last_active_at": "ISO", "message_count": 8}]}
  ```
- title 取该会话首条 role=user 消息截断 40 字；无用户消息时用"（空会话）"
- 鉴权：`get_current_user`，只查 `user_id = current_user.id`（与 history 端点同一模式）

**历史抽屉 UI**（RobotChatPanel.vue）：
- 头部 🕐 按钮切换抽屉；抽屉从右侧滑出覆盖聊天区
- 列表项：title（超出省略号）+ `MM-DD HH:mm · N条`
- 点击会话：加载其 history → 设为当前 session → 写 localStorage → 收起抽屉
- 当前会话高亮；抽屉右上角 ✕ 收起

## 影响面

| 文件 | 变更 |
|---|---|
| `frontend/src/stores/audit.ts` | thinking 过滤、中止状态条、newRobotChat、session 持久化/恢复、loadRobotSessions、switchRobotSession |
| `frontend/src/api/robot.ts` | 新增 `getChatSessions()` |
| `frontend/src/components/RobotChatPanel.vue` | 头部按钮、抽屉 UI、状态条样式、placeholder |
| `backend/app/routers/robot.py` | 新增 `GET /robot/sessions` 只读端点 |
| `backend/tests/test_robot_sessions.py` | 新端点测试（聚合正确性、用户隔离、排序、条数上限） |

数据库无变更；既有 SSE 事件结构不变；robot diary 不受影响。

## 测试

**后端** `test_robot_sessions.py`：
- 两个 session 各发消息 → 列表返回 2 项，按 last_active 倒序，title 为首条用户消息截断
- 其他用户的 session 不出现在列表
- 超过 20 个 session 时只返回 20 项

**前端**：`npm run build` 类型检查通过；手动验证刷新恢复、新对话、抽屉切换。

## 不做的事（YAGNI）

- 不做会话删除/重命名
- 不做 thinking 的后端开关（前端忽略即可，协议保留供将来调试）
- 不做跨设备同步（localStorage 即本机）
- 不做会话内消息分页（恢复/切换均拉最近 50 条，超出不翻页）
