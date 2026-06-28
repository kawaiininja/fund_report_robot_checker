# 定期报告数字员工 — 技术架构文档

## 1. 架构概览

### 1.1 系统定位

面向公募基金定期报告的**智能审核与辅助修订系统**，采用前后端分离架构。系统通过两大 Pipeline（Extraction → Audit 链式触发）自动完成文档解析、结构化提取、三通道审核、LLM 复核的完整审核流程。

### 1.2 整体分层

```
┌─────────────────────────────────────────────────────────────────────┐
│                        前端 (Vue 3 + Pinia)                        │
│  ┌──────────┐  ┌──────────┐  ┌──────────┐  ┌────────────────────┐ │
│  │  Views    │  │  Stores  │  │   API    │  │  Components/MODALs│ │
│  │ (11页面)  │  │ (2个Store)│  │ (14模块) │  │  (可复用+弹窗)     │ │
│  └────┬─────┘  └────┬─────┘  └────┬─────┘  └────────────────────┘ │
│       └──────────────┴─────────────┘                               │
│                    Axios + SSE                                      │
├─────────────────────────── HTTP /api ──────────────────────────────┤
│                     后端 (FastAPI)                                   │
│  ┌──────────────────────────────────────────────────────────────┐  │
│  │  Router 层 (16+ 路由模块，/api 前缀)                          │  │
│  └──────────────────────┬───────────────────────────────────────┘  │
│  ┌──────────────────────▼───────────────────────────────────────┐  │
│  │  Service 层 (业务核心)                                       │  │
│  │  ┌────────────────┐  ┌────────────────┐  ┌──────────────┐   │  │
│  │  │Extraction      │  │Audit Pipeline  │  │Robot/Scanner │   │  │
│  │  │Pipeline        │→ │(三通道审核)    │  │/Export/...   │   │  │
│  │  └────────────────┘  └────────────────┘  └──────────────┘   │  │
│  └──────────────────────┬───────────────────────────────────────┘  │
│  ┌──────────────────────▼───────────────────────────────────────┐  │
│  │  Core 层 (基础设施)                                         │  │
│  │  Config | Security | RBAC | LLM Client | RateLimiter | ...  │  │
│  └──────────────────────────────────────────────────────────────┘  │
│  ┌──────────────────────────────────────────────────────────────┐  │
│  │  Model 层 (18 ORM 模型，SQLAlchemy 2.0 Mapped Column)       │  │
│  └──────────────────────────────────────────────────────────────┘  │
├─────────────── PostgreSQL 16 ─────────────── Redis 7 ────────────┤
│  18 张业务表 + 8 个迁移版本                  任务进度/限流/缓存   │
└───────────────────────────────────────────────────────────────────┘
```

### 1.3 中间件栈

请求按以下顺序经过中间件处理：

```
HTTP Request
  → CORSMiddleware（允许配置的 origins，默认 localhost:5173/5174）
  → AuthorizedUploadsMiddleware（ASGI 级，拦截 /uploads/* 路径，校验 JWT 签名）
  → FastAPI Router（依赖注入：OAuth2PasswordBearer → get_current_user → RBAC 校验）
  → 业务处理
```

### 1.4 应用生命周期

| 阶段 | 操作 |
|------|------|
| **启动** | ① `SELECT 1` 测试数据库连接 ② 若配置 `SCAN_WATCH_DIR`，启动文件夹扫描循环 |
| **关闭** | ① 停止扫描循环 ② `engine.dispose()` 释放数据库引擎 |

---

## 2. 两大 Pipeline：Extraction 至 Audit 的链式触发

### 2.1 整体流程

系统核心数据流由**两条 Pipeline 链式触发**完成。Extraction Pipeline 完成信息提取后，自动触发 Audit Pipeline 进入审核阶段：

```
文件上传 / 文件夹扫描发现
       │
       ▼
┌──────────────────────────────────────────────────────────┐
│  Extraction Pipeline (extraction_pipeline.py)            │
│  信号量控制：最多 3 个并发提取 (_MAX_CONCURRENT_EXTRACTIONS)│
│                                                          │
│  ① 文件类型检测与路由 (PDF / DOCX)                        │
│  ② 模板匹配 (ReportTemplateRegistry.match)               │
│  ③ 文档解析 (parse_pdf / preprocess_docx)                │
│  ④ 5 阶段预处理管道 (preprocess)                          │
│  ⑤ 文档树 + HTML 正文构建，大字段独立存储                  │
│  ⑥ LLM 结构化数据提取 (5 个 Task 并行)                    │
│  ⑦ ExtractionDispatcher 双通道调度 (数值正则 + 文本 LLM)   │
│  ⑧ 持久化提取结果到 5 张 extracted_* 表                   │
│  ⑨ 状态: 待提取 → 待审核 → 审核中，创建 AuditSession      │
└──────────────────────┬───────────────────────────────────┘
                       │ 返回 session_id，链式调用
                       ▼
┌──────────────────────────────────────────────────────────┐
│  Audit Pipeline (audit_pipeline.py)                      │
│  入参 audit_only=True，复用已提取的结构化数据              │
│                                                          │
│  ① 跳过提取阶段（已有 parsed_structure.sections）         │
│  ② 三通道并行审核 (asyncio.gather)                        │
│  ③ 结果聚合 → LLM 批量复核 (5并发 Semaphore)             │
│  ④ Issue 入库，状态: 审核中 → 待复核                      │
└──────────────────────────────────────────────────────────┘
```

### 2.2 Extraction Pipeline 详解

**入口**: `run_extraction_pipeline(task_id, report_id)` — 被 Semaphore 限制为最多 3 个并发执行。

**核心步骤**（`_run_extraction_pipeline_body`）：

| 步骤 | 操作 | 关键调用 |
|------|------|----------|
| 1 | 文件安全校验 + 类型检测 | `safe_resolve_upload_path()` → `detect_file_type()` |
| 2 | 模板匹配 | `ReportTemplateRegistry.match(report_type, fund_type)` |
| 3 | 文档解析路由 | PDF: `parse_pdf()` → `preprocess()`；DOCX: `preprocess_docx()` |
| 4 | 构建文档树 + HTML | 遍历 sections 构建嵌套树 + 转义 HTML |
| 5 | 大字段分离存储 | `raw_text`/`content_html` 独立列，`parsed_structure` JSONB 仅存元数据 |
| 6 | LLM 结构化提取 | `extract_structured_data()` — 5 个 Task 并行提取 |
| 7 | 双通道内容提取 | `ExtractionDispatcher.dispatch()` — 数值/文本双通道 |
| 8 | 提取结果落库 | `persist_extracted_data()` → 5 张 `extracted_*` 表 |
| 9 | 状态流转 + 创建会话 | `待提取 → 待审核 → 审核中`，创建 `AuditSession`，返回 `session_id` |

**链式触发**：步骤 9 返回 `session_id` 后，`run_extraction_pipeline` 自动调用：

```python
async def run_extraction_pipeline(task_id, report_id):
    async with _extraction_semaphore:  # 并发控制
        session_id = await _run_extraction_pipeline_body(task_id, report_id)
        if session_id:
            await run_audit_pipeline(task_id, report_id, session_id, audit_only=True)
```

### 2.3 文档预处理 5 阶段管道

`preprocessor.py` 将原始文本通过 5 个阶段转换为结构化输出：

```
Stage 0: PDF/DOCX → 原始文本 (raw_text)
Stage 1: 去空格/去噪声 → CleanedLine[]
Stage 2: 合并跨行段落 → LogicalParagraph[]
Stage 3: 章节切分 → Section[] (含 id/title/level/parent_id/paragraphs)
Stage 4: 结构化输出 → Stage4Output (完整章节树 + 全文 + 元数据)
```

### 2.4 Audit Pipeline 独立入口

除链式触发外，Audit Pipeline 也可由用户主动触发（通过 `/api/reports/{id}/audit` 接口），此时 `audit_only=False`，Pipeline 需自行完成从文件解析到审核的全流程，共 5 个阶段：

| 阶段 | 内容 | 进度 |
|------|------|------|
| Stage 1 | 文件类型检测与路由 | 0.1 |
| Stage 2 | 模板匹配与预处理 | 0.2 |
| Stage 2.5 | 文本提取 + 结构化 + LLM 提取 + 双通道调度 | 0.25→0.45 |
| Stage 3.5 | **三通道并行审核** | 0.5→0.7 |
| Stage 4 | 问题入库 + LLM 并发复核 | 0.8 |

**容错设计**：Pipeline 任何阶段异常，均执行 `_rollback_report_status()` 将报告状态从"审核中"回滚为"待审核"，避免状态永久卡死。

---

## 3. 三通道审核引擎

### 3.1 架构总览

三通道审核在 Audit Pipeline 的 Stage 3.5 执行，分为**两个并行子任务**（`asyncio.gather`）：

```
                    asyncio.gather
                   /               \
                  ▼                 ▼
    ┌─────────────────────┐  ┌─────────────────────┐
    │  子任务 N: 数值审核  │  │  子任务 T: 文字审核   │
    │                     │  │                     │
    │  通道A: RulesEngine │  │  通道C: TextAuditor  │
    │  (规则引擎)         │  │  (文字AI审核)        │
    │         +           │  │                     │
    │  通道B: DBValidator │  │  LLM 逐章节审核     │
    │  (数据库验证)        │  │  置信度<0.6 自动降级 │
    └─────────┬───────────┘  └─────────┬───────────┘
              │                        │
              └────────────┬───────────┘
                           ▼
              issue_candidates = numeric + text
                           │
                           ▼
              _batch_llm_review (5并发复核)
                           │
                           ▼
              AuditIssue 入库 → 状态 "待复核"
```

### 3.2 通道 A：规则引擎 (RulesEngine)

**职责**：数值钩稽核对、跨表平衡、跨期连续性等确定性规则校验。

**执行流程**：

```
1. 查询禁用规则: db.query(Rule).filter(Rule.enabled == False)
2. 加载标准化数据: load_standardized_data(db, report_id, extracted_data, sections)
3. 构建 RuleContext: report_id, report_type, sections, extracted_data, standardized_data, disabled_rule_codes
4. 执行规则: run_rules(ctx) → List[IssueCandidate]
```

**规则引擎三层架构**：

| 层级 | 实现 | 说明 |
|------|------|------|
| DSL Rules | `services/dsl_engine.py` | 从 `rule_config` 表动态加载 DSL 表达式，运行时解析执行 |
| Registry Rules | `services/rules/registry.py` | 装饰器注册式规则，支持 15 个分类过滤 |
| Legacy Engine | `services/rules/legacy_engine.py` (60KB) | 最核心的业务规则实现，包含数值钩稽、跨期比对等复杂逻辑 |

**规则分类**：basic, disclosure, financial_statement, extracted_data, fund_type, general, equity, bond, index, money_market, qdii, quarterly, annual, holder, cross_period

**注册机制**：

```python
# registry.py — 装饰器注册
class RuleRegistry:
    _rules: dict[str, list[Callable]] = {}
    
    @classmethod
    def register(cls, category: str):
        def decorator(func):
            cls._rules.setdefault(category, []).append(func)
            return func
        return decorator
```

### 3.3 通道 B：DB 验证器 (DBValidator)

**职责**：数据库级校验，基于已提取的结构化数据做字段级一致性检查。

**执行条件**：仅当 `extracted_data` 非空时执行。

```python
if extracted_data:
    db_result = await asyncio.to_thread(run_db_validation, report_id, extracted_data)
```

**返回值**：`DBValidationResult` 包含 `issues: List[IssueCandidate]` 和 `checked_fields: int`。

### 3.4 通道 C：文字 AI 审核 (TextAuditor)

**职责**：利用 LLM 对文本内容进行语义级审核，覆盖规则引擎无法触及的表述错误、信息披露不完整等问题。

**执行条件**：仅当 `LLM_API_KEY` 已配置时执行，否则跳过。

**执行流程**：

```
1. 调用 run_text_audit(sections, extracted_data)
2. LLM 逐章节审核，返回 raw issues
3. 置信度自动降级:
   - confidence < 0.6 且 severity == "danger" → severity = "info"
   - confidence < 0.6 且 severity == "warning" → severity = "info"
4. 构造 IssueCandidate
```

### 3.5 并行策略与结果聚合

**并行策略**：通道 A + B（数值审核）作为一个子任务 N，通道 C（文字审核）作为子任务 T，二者通过 `asyncio.gather` 完全并行：

```python
numeric_result, text_result = await asyncio.gather(
    _run_numeric_subtask(),   # 通道A + B
    _run_text_subtask(),      # 通道C
)

issue_candidates = list(numeric_result) + list(text_result)
```

**容错**：每个通道的异常独立捕获，不影响其他通道。单个通道失败时返回空列表，不阻塞聚合。

### 3.6 LLM 批量复核

三通道审核产生的 `issue_candidates` 统一进入 LLM 批量复核阶段：

**并发控制**：`asyncio.Semaphore(5)` — 最多 5 个并发 LLM 复核请求

**超时控制**：`asyncio.wait_for(..., timeout=300)` — 整体 5 分钟超时

**复核逻辑**（`_batch_llm_review`）：

| LLM 复核结果 | 处理 |
|------------|------|
| `confirmed: false` | 标记为 `None`，**跳过不入库** |
| `confirmed: null`（不确定） | 保留，标注 `[未复核]` + reasoning |
| `confirmed: true` | 保留，附带 ai_suggestion |
| LLM 调用异常 | 保留，ai_suggestion 为 None |
| 整体超时 | 未完成的项标注 `[未复核] LLM 复核超时` |

---

## 4. 18 个数据模型

### 4.1 核心业务模型

| 模型 | 表名 | 职责 | 关键字段 | 关联关系 |
|------|------|------|----------|----------|
| **User** | `users` | 用户账号 | username, role(auditor/fund_accountant/reviewer/rule_admin/admin), is_active | → AuditIssue(handler), AuditSession(operator), AuditLog |
| **Fund** | `fund` | 基金产品 | code(unique), name, type | → Report |
| **Report** | `report` | 定期报告 | fund_id(FK→fund), report_type, period_end, version, parent_version_id(自引用FK), status, raw_text(大字段独立列), content_html(大字段独立列), parsed_structure(JSONB元数据) | ← Fund, → AuditIssue, → AuditSession, 自引用版本链 |
| **AuditIssue** | `audit_issue` | 审核问题 | report_id(FK), severity, section, title, description, rule_id(FK), ai_suggestion, status, handler(FK→users), issue_source, element_type, task_id(FK→audit_task) | ← Report, ← Rule, ← User, ← AuditTask |
| **Rule** | `rule` | 审核规则(自引用树) | parent_id(自引用FK), category, code(unique), name, expression, severity, enabled | 自引用父子关系, → AuditIssue |
| **AuditSession** | `audit_session` | 审核会话 | report_id(FK), operator(FK→users), robot_verdict, confidence, started_at, completed_at | ← Report, ← User |

### 4.2 对话与审计模型

| 模型 | 表名 | 职责 | 关键字段 |
|------|------|------|----------|
| **RobotChatMessage** | `robot_chat_message` | 审文对话消息 | session_id, role(user/assistant), content |
| **AuditLog** | `audit_logs` | 操作审计日志 | user_id(FK), action, target_type, target_id, old_value(JSONB), new_value(JSONB), ip_address |

### 4.3 Kimi 吸收新增模型

| 模型 | 表名 | 职责 | 关键字段 |
|------|------|------|----------|
| **AuditTask** | `audit_task` | 统一审核任务 | task_type(report/word_doc), source_id, doc_type, status, raw_text(独立列), content_html(独立列), parsed_structure(JSONB), audit_summary(JSONB) |
| **ExtractionProfile** | `extraction_profile` | 文档提取规则配置 | doc_type(unique), data_rules(JSONB), text_sections(JSONB), classify_patterns(JSONB), enabled |
| **ScanLog** | `scan_log` | 文件夹扫描日志 | file_path, file_hash, status(pending/...), doc_type, task_id |
| **Document** | `document` | 文档管理 | fund_id(FK→fund), doc_type, title, file_url, status, classified_by |
| **SystemConfig** | `system_config` | 系统配置键值对 | key(unique), value |
| **Template** | `template` | 报告模板 | name, doc_type, scope, file_url, status |
| **RuleConfig** | `rule_config` | DSL 动态规则配置 | rule_code(unique), rule_type(dsl/python), dsl_expression, thresholds(JSONB), enabled |

### 4.4 提取结果模型

| 模型 | 表名 | 职责 | 核心数据字段 |
|------|------|------|-------------|
| **ExtractedBasicInfo** | `extracted_basic_info` | 基本信息提取结果 | fund_code, fund_name, report_date, fund_type, share_class |
| **ExtractedFinancialIndicator** | `extracted_financial_indicators` | 财务指标提取结果 | indicator_name, amounts, percentages |
| **ExtractedNavPerformance** | `extracted_nav_performance` | 净值表现提取结果 | period, nav_growth_rate, nav_growth_rate_std, benchmark_return, difference_1/2 |
| **ExtractedPortfolio** | `extracted_portfolio` | 投资组合提取结果 | item, amount, percentage |
| **ExtractedShareChange** | `extracted_share_changes` | 份额变动提取结果 | begin_share, end_share, subscription_share, redemption_share, change_amount |

所有提取结果表均通过 `report_id(FK→report)` 关联报告。

### 4.5 模型设计要点

- **UUID 主键**：所有表使用 PostgreSQL `UUID` 类型，`default=uuid.uuid4`
- **时间戳统一**：`DateTime(timezone=True)` + `server_default=func.now()`
- **大字段分离**（H-5 修复）：`raw_text`(Text) 和 `content_html`(Text) 独立存储，`parsed_structure`(JSONB) 仅保留元数据，避免全量加载
- **规则自引用树**：Rule 模型通过 `parent_id` 自引用实现规则层级

---

## 5. LLM 双模型架构

### 5.1 双模型分工

| 客户端 | 工厂方法 | 用途 | 配置项 | 特点 |
|--------|---------|------|--------|------|
| **审核模型** | `get_audit_client()` | 结构化提取、规则复核、数值审核 | `LLM_API_KEY/BASE/MODEL` | 精度优先，temperature=0.1，JSON 输出稳定 |
| **对话模型** | `get_chat_client()` | 审文对话、交互式问答 | `LLM_CHAT_API_KEY/BASE/MODEL` | 延迟优先，流式友好；配置留空时自动回退到审核模型 |

**回退机制**：对话模型配置（`LLM_CHAT_*`）留空时，`get_chat_client()` 自动回退使用审核模型的 `LLM_API_KEY/BASE/MODEL`：

```python
def get_chat_client() -> LLMClient:
    return LLMClient(
        api_key=settings.LLM_CHAT_API_KEY or None,   # None → 回退到 LLM_API_KEY
        api_base=settings.LLM_CHAT_API_BASE or None,
        model=settings.LLM_CHAT_MODEL or None,
    )
```

### 5.2 LLMClient 核心特性

**自动重试**：指数退避策略，最多 3 次重试。仅对 429（限流）和 5xx（服务端错误）重试，其他错误直接抛出。429 时优先使用 `Retry-After` 头计算等待时间。

**JSON 输出提取与修复**（4 级策略）：

```
Level 1: 直接 json.loads() 解析
Level 2: 提取 ```json ... ``` 代码块
Level 3: 花括号配对计数提取（_extract_balanced_braces），避免贪婪正则跨对象匹配
Level 4: 修复常见问题（去除尾部逗号、修复未闭合引号）
```

**Token 估算**：中文约 1.5 token/字，英文约 0.5 token/字符。

**流式响应**：`chat_stream()` 使用 `httpx.AsyncClient.stream()` 实现 SSE 逐 chunk 返回，解析 `data: {...}` 行格式，遇到 `[DONE]` 终止。

### 5.3 调用场景

| 场景 | 使用客户端 | 调用方式 |
|------|-----------|---------|
| 结构化数据提取（5 个 Task） | audit_client | `chat_json()` — JSON 输出 + 4 级解析 |
| ExtractionDispatcher 数值提取 | audit_client | `chat_json()` |
| 规则复核 | audit_client | `chat()` → `_review_single_issue()` |
| 文字 AI 审核 | audit_client | `chat_json()` |
| 审文对话 | chat_client | `chat_stream()` — SSE 流式 |

---

## 6. 基础设施

### 6.1 JWT 认证

**令牌体系**：双令牌机制

| 令牌 | 有效期 | 类型标记 | 用途 |
|------|--------|---------|------|
| Access Token | 15 分钟 | `type: "access"` | API 请求鉴权 |
| Refresh Token | 7 天 | `type: "refresh"` | 刷新 Access Token |

**认证流程**：

```
1. 用户登录: POST /api/auth/login → bcrypt 校验 → 返回 access_token + refresh_token
2. 请求鉴权: OAuth2PasswordBearer 从 Authorization: Bearer {token} 提取 token
3. Token 校验: get_current_user() 依赖
   → decode_token(jwt.decode) → 校验 sub + type=="access" → 查询 User → 校验 is_active
4. Token 刷新: POST /api/auth/refresh → 校验 refresh_token 的 type=="refresh" → 签发新 token 对
```

**安全细节**：
- 密码使用 `bcrypt` 哈希存储（`passlib.CryptContext`）
- JWT 使用 `HS256` 算法签名
- Access Token 校验时验证 `type == "access"`，防止 Refresh Token 被直接用于 API 请求

### 6.2 RBAC 角色层级

**层级定义**（`core/rbac.py`）：

```
admin(4) > rule_admin(3) > reviewer(2) > auditor(1) = fund_accountant(1)
```

**权限校验**（`require_role()` 工厂函数）：

采用**层级模型**而非枚举模型。传入多个角色时，取最低等级作为门槛，等级不低于该门槛的所有角色均通过：

```python
# 示例:
require_role("admin", "reviewer")  → reviewer 及以上均可 (admin/reviewer/rule_admin)
require_role("admin")              → 仅 admin
require_role("admin", "auditor")   → auditor 及以上均可 (所有角色)
```

**前后端一致**：前端路由守卫（`router/index.ts`）使用完全相同的 `ROLE_HIERARCHY` 字典做客户端权限校验，后端做服务端最终校验。

### 6.3 限流器

**算法**：基于 Redis Sorted Set 的**滑动窗口**，使用 **Lua 脚本**保证「检查计数 + 条件写入」原子性，消除 TOCTOU 竞态。

**Lua 脚本核心逻辑**：

```lua
-- 1. 移除窗口外的过期记录
redis.call('ZREMRANGEBYSCORE', bucket, 0, cutoff)
-- 2. 获取当前窗口计数
local count = redis.call('ZCARD', bucket)
-- 3. 未超限则写入（原子操作）
if count < max_req then
    redis.call('ZADD', bucket, now, member)
    redis.call('EXPIRE', bucket, ttl)
    count = count + 1
end
return count
```

**降级策略**：Redis 不可用时**降级放行**（`RuntimeError` → `return`），不阻断正常业务。

**超限响应**：返回 HTTP 429 + `Retry-After` 头（根据窗口内最早请求时间计算）。

**Key 命名**：`rate_limit:{scope}:{key}`，如 `rate_limit:login:192.168.1.1`。

### 6.4 审计日志中间件

**双接口设计**：

| 接口 | 适用场景 | 实现 |
|------|---------|------|
| `log_audit_action()` | 同步场景 | 直接写入 DB |
| `alog_audit_action()` | 异步场景（FastAPI 路由） | `asyncio.to_thread()` 后台线程写入，不阻塞事件循环 |

**失败策略**：审计日志写入失败**不阻断主流程**，仅记录异常日志。

**记录内容**：user_id, action, target_type, target_id, old_value(JSONB), new_value(JSONB), ip_address, user_agent

### 6.5 上传文件鉴权中间件

`AuthorizedUploadsMiddleware` 是一个 ASGI 级中间件，拦截所有 `/uploads/*` 路径：

- **鉴权方式**：JWT 签名校验（支持 `Authorization: Bearer` Header 和 `token` Query 参数两种方式）
- **性能优化**：仅做签名校验不查库，避免每次文件访问都查询数据库
- **适用场景**：前端预览报告 HTML、查看上传文件等直接访问 `/uploads/` 路径的场景

### 6.6 文件安全校验

`core/file_safety.py` 提供 `safe_resolve_upload_path()`，防止路径遍历攻击：

- 校验请求路径不包含 `..` 路径组件
- 确保解析后的绝对路径在 `UPLOAD_DIR` 目录内
- 拒绝符号链接和可疑路径组件

---

## 7. 前端核心设计

### 7.1 技术栈与整体架构

| 类别 | 技术 | 版本 |
|------|------|------|
| 框架 | Vue 3 (Composition API + `<script setup>`) | ^3.5.32 |
| 构建工具 | Vite | ^8.0.10 |
| 路由 | Vue Router (History 模式) | ^4.6.4 |
| 状态管理 | Pinia (Setup Store 风格) | ^3.0.4 |
| HTTP 客户端 | Axios | ^1.16.0 |
| 图表 | ECharts 6 (按需引入) | ^6.0.0 |
| HTML 消毒 | DOMPurify | ^3.4.2 |
| 语言 | TypeScript | ~6.0.2 |

**关键特征**：无第三方 UI 组件库，所有组件和样式均为手写 CSS（CSS 变量 + scoped 样式）。

### 7.2 状态管理（Pinia Setup Store）

采用 `defineStore('name', () => {...})` 函数式风格，共两个 Store：

#### useAppStore（全局状态，`stores/app.ts`）

```
State:
  ├── currentUser: { id, username, displayName, role } | null
  ├── isLoggedIn: boolean
  ├── navItems: NavItem[] (8个导航项，硬编码)
  └── robotChatOpen: boolean

Actions:
  ├── login(username, password) → apiLogin → setUser
  ├── logout() → 清状态 + apiLogout
  ├── initUser() → 有 token 时调 getCurrentUser 恢复用户
  ├── setUser(user)
  └── toggleRobotChat()
```

#### useAuditStore（审核工作台，`stores/audit.ts`）

```
State:
  ├── 报告数据: report, documentTree, selectedSectionId, contentHtml
  ├── 问题数据: issues[], selectedIssueId, issuesTotal
  ├── 审核任务: auditRunning, auditTaskId, auditStages[], auditProgress
  ├── 审文对话: robotSessionId, robotMessages[], robotLoading
  └── 通用: loading, error

Actions:
  ├── loadReport(id) → 获取报告 + 文档树
  ├── loadContent(id, sectionId?) → 获取 HTML 正文
  ├── loadIssues(reportId, filters?) → 获取问题列表
  ├── startAudit(reportId) → 触发审核 + 启动轮询
  │   └── _pollProgress() → 3s 间隔 setTimeout 轮询
  │       ├── completed → 自动刷新 issues + content
  │       └── failed → 设置 error
  ├── handleIssue(issueId, status) → 更新问题状态
  ├── sendRobotChat(message) → SSE 流式对话
  ├── selectSection(sectionId) / selectIssue(issueId)
  └── clearError()
```

### 7.3 Axios Token 无感刷新队列

**核心问题**：当多个请求同时收到 401 时，若每个都独立触发刷新，会导致 refresh_token 被多次使用（第一次刷新后旧 refresh_token 即失效），后续刷新请求全部失败。

**解决方案**：并发队列机制，确保同一时刻只有一个刷新请求进行：

```
请求A 401 ─┐
请求B 401 ─┼─► isRefreshing=false ──► 发起刷新 ──► 成功 ──► processQueue(newToken)
请求C 401 ─┘        │                      │
                     │                      └─► 所有排队请求用新 token 重发
                     │
          isRefreshing=true ──► 排队等待 (failedQueue.push)
                                ├── resolve: 用新 token 重发原请求
                                └── reject: 刷新失败，跳转登录
```

**实现细节**（`api/client.ts`）：

1. **请求拦截器**：从 `localStorage` 读取 `access_token`，注入 `Authorization: Bearer` 头
2. **响应拦截器 401 处理**：
   - 无 `refresh_token` → 直接跳转 `/login`
   - `isRefreshing=true`（已有刷新进行中）→ 推入 `failedQueue` 排队等待
   - `isRefreshing=false` → 标记 `_retry=true`，发起刷新请求
3. **刷新成功**：更新 `localStorage` 的两个 token，调用 `processQueue(null, newToken)` 通知所有排队请求用新 token 重发
4. **刷新失败**：调用 `processQueue(error, null)` 拒绝所有排队请求，清除 token，跳转 `/login`

### 7.4 SSE 流式对话

**为什么不走 Axios**：Axios 不原生支持 SSE/流式读取，因此审文对话使用原生 `fetch` + `ReadableStream`。

**连接与数据处理**（`api/robot.ts` → `sendRobotMessage()`）：

```
1. fetch('/api/robot/chat', { method: 'POST', headers: { Authorization, Content-Type }, body })
2. 获取 ReadableStream reader
3. 逐块读取 (reader.read())，解码为文本
4. 按换行符拆分，维护 buffer 处理不完整行
5. 逐行解析 SSE 格式:
   - "event: xxx" → 设置 currentEvent
   - "data: {...}" → JSON.parse → 构造 RobotChatEvent → 回调 onEvent
6. 循环直到 reader.read() 返回 done=true
```

**事件类型**：

| 事件 | 数据 | 处理 |
|------|------|------|
| `session` | `{ session_id }` | 保存 session_id 供后续对话使用 |
| `thinking` | `{ step, label, content }` | 显示思考中间态（如"🔍 步骤1: 正在检查..."） |
| `chunk` | `{ content }` | 累加到 fullReply，实时更新最后一条 assistant 消息 |
| `done` | `{ session_id }` | 标记 robotLoading=false |

**Store 层处理**（`stores/audit.ts` → `sendRobotChat()`）：

```typescript
// chunk 事件处理：累加文本，实时更新消息
case 'chunk':
  fullReply += event.data.content
  const lastMsg = robotMessages.value[robotMessages.value.length - 1]
  if (lastMsg?.role === 'assistant' && !lastMsg.thinking) {
    lastMsg.content = fullReply  // 追加更新
  } else {
    robotMessages.value.push({ role: 'assistant', content: fullReply })
  }
  break
```

### 7.5 路由守卫

**4 层检查**（`router/index.ts` → `beforeEach`）：

1. **公开页面**（`meta.public`）→ 直接放行；已登录访问 `/login` → 重定向 `/dashboard`
2. **无 Token** → 重定向 `/login?redirect=原路径`
3. **Token 过期** → JWT payload 解码检查 `exp` 字段，过期则清除 token 并跳转登录
4. **角色检查**（`meta.requiredRole`）→ 使用相同的 `ROLE_HIERARCHY` 层级模型，`userLevel < requiredLevel` 时重定向 `/dashboard`

**所有页面组件均为懒加载**（`() => import(...)`），首屏仅加载 LoginView。

### 7.6 安全措施

**DOMPurify 双配置**（`utils/sanitize.ts`）：

| 函数 | 用途 | 允许标签 |
|------|------|----------|
| `sanitizeReportHtml()` | 报告正文消毒 | table/section/data-* 等富标签 |
| `sanitizeChatHtml()` | 聊天内容消毒 | 仅基础格式标签（p/b/i/em 等） |

**Token 存储**：`localStorage`（access_token + refresh_token），通过 DOMPurify 防护 XSS 注入。
