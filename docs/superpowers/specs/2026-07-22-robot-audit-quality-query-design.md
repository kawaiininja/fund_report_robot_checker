# 机器人实时审核质量查询 — 设计文档

日期：2026-07-22
状态：已批准（方案 A）

## 背景与目标

审文机器人目前有两条回答通道：知识图谱（静态文档）与通用对话。两者都回答不了"最近三个工作日的审核质量怎么样"这类**实时数据问题**——知识图谱是静态 markdown，通用通道没有数据库访问。

目标：为机器人新增一条**数据查询通道**。用户询问审核质量/统计指标时，机器人从数据库确定性计算指标，LLM 仅负责把计算结果组织为自然语言。数字由代码保证准确，模型不得编数。

## 用户确认的关键决策

| 决策点 | 结论 |
|---|---|
| 质量指标 | 问题严重度分布、自动通过率、人机一致率、危险问题拦截/处理率（四项全要） |
| 呈现方式 | 机器人对话内回答（非仪表盘区块、非独立 API） |
| 时间口径 | 含今天，往前数 3 个工作日（周一至周五，跳过周末；不含法定节假日，与披露窗口口径一致） |
| 实现路线 | 方案 A：扩展语义理解 + 确定性计算 |

## 架构

### 路由（backend/app/routers/robot.py）

`understand_query` 返回新增 `query_type` 字段，三选一：

- `data_query`：问实时统计/指标（如"最近三个工作日审核质量"）
- `project_qa`：问项目概念/流程（走知识图谱）
- `general`：闲聊/通用

event_stream 分流顺序：

1. `query_type == "data_query"` → 数据通道（新增）
2. `query_type == "general"`，或旧格式响应中 `project_related is False` → 通用回答
3. 其余（`project_qa`、query_type 缺失但 project_related=True/None）→ 现有知识图谱流程（含超纲/回退兜底），**行为不变**

向后兼容：`understand_query` 解析失败或响应缺少 `query_type` 时按 `project_related` 走旧逻辑，现有测试与提示词消费者不受影响。

### 数据通道流程

```
语义理解 (thinking step 1)
  → 识别为数据查询 (thinking step 2，展示意图)
  → compute_recent_audit_quality(stream_db, workdays=3)
  → 查询审核数据库 (thinking step 3，展示窗口起止日期与审核量)
  → stream_data_chat：DATA_BEGIN/END 包裹指标 JSON 注入 system prompt，流式回答
```

SSE 事件结构（session/thinking/chunk/done）不变，**前端零改动**；markdown 渲染、中止按钮自动生效。

### 指标计算（新增 backend/app/services/audit_metrics.py）

```python
def recent_workday_window(now: datetime, n: int = 3) -> tuple[datetime, datetime, list[date]]:
    """从今天起向前收集 n 个工作日（今天非工作日则跳过），
    返回 (窗口起始日 00:00, now, 工作日期列表)"""

def compute_recent_audit_quality(db: Session, workdays: int = 3, now: datetime | None = None) -> dict
```

窗口示例：周三 → {周一、周二、周三}；周一 → {上周四、上周五、周一}；周日起算 → {上周三、四、五}，end 仍为 now。

返回结构：

```json
{
  "window": {"start": "2026-07-20", "end": "2026-07-22", "workdays": ["2026-07-20", "2026-07-21", "2026-07-22"]},
  "reports_audited": 12,
  "issues": {"total": 30, "danger": 3, "warning": 10, "info": 17, "danger_rate": 0.1},
  "auto_pass_rate": 66.7,
  "human_machine_confirm_rate": 80.0,
  "danger_handled_rate": 100.0
}
```

指标口径（镜像 `compute_summary` 现有公式，仅窗口不同）：

| 指标 | 口径 |
|---|---|
| reports_audited | 窗口内 `AuditSession.completed_at` 完成的会话去重 report_id 数（与吞吐趋势一致） |
| issues.* | 窗口内创建的 AuditIssue 按 severity 计数；danger_rate = danger/total（四位小数） |
| auto_pass_rate | (reports_audited − 其中有任一问题的报告数) / reports_audited × 100 |
| human_machine_confirm_rate | 窗口内创建且 handled_at 非空的问题中，状态为"已确认"的占比 × 100 |
| danger_handled_rate | 窗口内 danger 问题中 handled_at 非空的占比 × 100（intercept_rate 口径） |

分母为零时对应比率返回 0.0。

### 回答生成（backend/app/services/robot_service.py）

- `_DATA_SYSTEM_PROMPT`：只能使用 DATA_BEGIN/END 内的数据作答；注明时间窗口；禁止编造或外推数字；窗口内 reports_audited=0 时据实回答"最近 3 个工作日没有审核记录"，**不**走超纲话术；继承抗注入约束。
- `build_data_messages(user_message, metrics, history)`：指标 JSON 以 `<DATA_BEGIN>/<DATA_END>` 包裹注入；历史保留最近 6 轮；沿用 `_sanitize_untrusted_text` 与注入信号检测。
- `stream_data_chat(message, metrics, history)`：复用 chat client 流式（temperature=1, max_tokens=1000, timeout=60），异常处理与 stream_kg_chat 一致。

`_call_llm_stream` 增加 `data_report` 参数，`reply_kind == "data"` 时走 `stream_data_chat`。

### 工作日函数下沉

`_is_workday` / `_next_workday` / `_workdays_between` / `_add_workdays` 从 `routers/analytics.py` 移到 `services/analytics_dates.py`；analytics.py 改为 import（模块内仍可见同名符号，`from app.routers.analytics import _add_workdays` 的旧 import 路径不破坏，test_analytics.py 无需改动）。

## 错误处理

- LLM 语义理解失败 → `query_type=None`，走现有 KG→通用回退
- 数据通道中 DB 查询异常 → 不新增捕获，由 event_stream 现有的 `except Exception` 输出"LLM 调用失败"式错误并持久化
- 窗口内零数据 → prompt 指令据实回答，非错误

## 测试

**backend/tests/test_audit_metrics.py（新增）**
- `recent_workday_window`：周三含今天、周一跨周末、周日起算三种场景
- 指标计算：seed fund/report/issue/session，验证四个比率与计数
- 空库：reports_audited=0、各比率为 0.0

**backend/tests/test_robot_data_query.py（新增，仿 test_kg_service.py）**
- fake understand 返回 `query_type="data_query"`：断言 DATA_BEGIN 注入且含真实计算数字、thinking 标签序列为 [语义理解, 识别为数据查询, 查询审核数据库]、回复持久化
- 零数据窗口：prompt 被调用且 metrics.reports_audited=0
- 旧格式 fake（仅 project_related，无 query_type）：路由行为不变（KG 命中/超纲/通用三条路径回归，现有 test_kg_service.py 覆盖）

## 影响面

- 新增：`backend/app/services/audit_metrics.py`、`backend/tests/test_audit_metrics.py`、`backend/tests/test_robot_data_query.py`
- 修改：`backend/app/services/robot_service.py`、`backend/app/routers/robot.py`、`backend/app/services/analytics_dates.py`、`backend/app/routers/analytics.py`
- 文档：`docs/agents/business-flows.md` §4 机器人流程补数据通道说明
- 前端：无改动

## 不做的事（YAGNI）

- 不做与前 3 个工作日窗口的环比对比（可后续扩展）
- 不做仪表盘区块、独立 API 端点
- 不做 LLM function calling / 多轮追问参数化（"那上周呢"由通用对话兜底，不出数字）
- 不纳入法定节假日日历
