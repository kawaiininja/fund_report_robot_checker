# 定期报告数字员工 —— 项目设计与开发方案（V3）

> ⚠️ **计划状态（2026-05-13 更新）**：本文件原始版本（V3）描述的是项目启动初期的 10 周初建路线图。截至今日，项目代码已完成远超原阶段三的工作量（14 个后端路由、4 轮 Alembic 迁移、完整 5 阶段审核 Pipeline、Redis、双模型 LLM、Word/PDF 双格式解析、文件夹扫描、RBAC 等）。以下内容已更新为「当前状态快照 + 未来 6 个月产品/技术路线图」，原 V3 章节保留作为历史参考。
>
> 如需查看完整的历史版本，请查阅 git 历史或 `/autoplan` 审查报告（文件末尾 `## GSTACK REVIEW REPORT`）。

> 本方案基于现有前端高保真原型，规划从原型到生产系统的完整落地路径。
> 方案遵循「风险驱动」原则：优先解决最大不确定性，拒绝为远期假设做过度设计，按需引入基础设施。
> V3 整合了方案 A（开发方案.md）的节奏控制策略和反例式表达，与方案 B 的完整工程细节。

---

## 一、核心判断

### 1.1 现状评估

| 维度 | 现状 | 对开发策略的影响 |
|------|------|-----------------|
| UI 完成度 | 高（13 个页面模块全部实现） | 开发重点已从「搭建页面」转向「交互细节补全 + 状态设计」 |
| 技术债务 | 极高（AuditWorkbenchView.vue ~1760 行、rules_engine.py ~1742 行） | 单体文件阻碍多人协作和测试，**拆分是最高优先级技术债** |
| 技术风险 | 已验证（Spike 3 轮完成） | PDF/Word 解析、LLM 结构化提取、规则引擎基线均已验证可行。当前最大风险是「同步阻塞事件循环」和「零测试覆盖」 |
| 用户规模 | B 端内部系统，预计 < 100 人 | 单体架构仍足够，但需修复多 Worker 下的限流器失效问题 |

### 1.2 设计原则

**避免过度设计**
- 不为 10 倍用户量预设架构（微服务、缓存集群、消息队列）
- 不为「可能」有的移动端需求做响应式适配
- 不为复杂的权限矩阵做数据级隔离（初期五角色足够）

**避免设计不足**
- 不把审核工作台的三栏联动状态用 EventBus 或全局变量管理
- 不自己写 PDF 解析引擎（基金公司的核心业务，不是团队的核心能力）
- 不忽略审计日志和操作留痕（金融合规的硬要求，从第一天内置）

---

## 二、技术选型

### 2.1 前端

| 技术 | 选型 | 理由 |
|------|------|------|
| 框架 | **Vue 3 + Composition API** | 原型是类 HTML 模板语法，Vue 的 template 迁移成本最低；审核工作台这类「重交互、弱动画」的 B 端系统，Vue 响应式更直觉 |
| 构建工具 | Vite | 229 KB 单文件必须拆分，Vite 是现阶段最低成本的前端工程化方案 |
| 状态管理 | Pinia | 审核工作台三栏联动（目录树 ↔ 正文高亮 ↔ 问题卡片）是跨组件共享状态，provide/inject 会在 3 周内失控 |
| 样式方案 | 保留现有 CSS 变量 + PostCSS Nested | Tailwind 需重写 200+ 行样式且收益有限。现有变量已成熟，保留并添加嵌套能力即可 |
| 路由 | Vue Router | 8 个模块从 display: none/block 迁移到声明式路由，支持浏览器前进后退和懒加载 |

### 2.2 后端

| 技术 | 选型 | 理由 |
|------|------|------|
| 语言 / 框架 | **Python + FastAPI** | 文档解析和 AI 推理生态（pdfplumber、langchain）Python 远强于 Node.js。异步支持好，API 文档自动生成 |
| 数据库 | **PostgreSQL** | 关系型数据为主，JSONB 处理非结构化配置，CTE 支持分类树和版本链查询。不需要 MongoDB |
| 缓存 | **暂不引入** | 初期用数据库查询 + 应用层内存缓存（lru_cache）足够，确认瓶颈后再加 Redis |
| 任务队列 | **暂不引入** | 初期用 FastAPI 的 BackgroundTasks 处理异步解析，确认瓶颈后再上 Celery + Redis |
| 实时通信 | **SSE** | 审核是异步任务，用户不会盯着页面等 30 秒。SSE 比 WebSocket 更简单、更易调试、更易扩展 |

### 2.3 AI / 文档智能

| 能力 | 方案 | 理由 |
|------|------|------|
| PDF 解析 | marker 或 pdfplumber，不行就切 Azure Document Intelligence | 不要自研。基金定期报告的表格结构复杂，先用成熟方案验证效果，按页付费的云服务初期成本可控 |
| 规则引擎 V1 | **Python 函数式规则** | 每条规则是一个 `def rule_x(context) -> List[Issue]`，遍历执行。简单、可调试、零学习成本。**不要上 Drools**——审核问题状态机只有 6 个状态，代码里用枚举足够，上规则引擎框架是典型的过度设计 |
| LLM 审文 V1 | **Kimi / GPT-4 API，只做复核** | Prompt 核心只做一件事：对规则引擎检出的 Issue 做复核和补充。**不要指望 LLM 从零发现所有问题**，成本高且不可控 |
| 向量检索 | **pgvector** | 与 PostgreSQL 统一运维，V1 的 RAG 规模不需要独立向量数据库 |

---

## 三、项目结构

```
audit-assistant/
├── frontend/                       # Vue 3 前端工程
│   ├── src/
│   │   ├── main.ts                 # 入口，注册路由和 Pinia
│   │   ├── App.vue                 # 布局壳（Sidebar + Header + RouterView）
│   │   ├── styles/
│   │   │   ├── variables.css       # 从原型 :root 提取的 CSS 变量
│   │   │   ├── base.css            # 重置和字体
│   │   │   └── components.css      # 原子组件样式（Button, Tag, Card）
│   │   ├── components/             # 全局可复用组件
│   │   │   ├── RobotChatPanel.vue
│   │   │   ├── RobotFab.vue
│   │   │   ├── IssueCard.vue
│   │   │   └── Modal.vue
│   │   ├── views/                  # 8 个页面模块
│   │   │   ├── DashboardView.vue
│   │   │   ├── AuditWorkbenchView.vue      # 最复杂，内部再拆子组件
│   │   │   ├── ReportsView.vue
│   │   │   ├── IssuesView.vue
│   │   │   ├── DocsView.vue
│   │   │   ├── RulesView.vue
│   │   │   ├── AnalyticsView.vue
│   │   │   └── AdminView.vue
│   │   ├── stores/                 # Pinia Store
│   │   │   ├── audit.ts            # 审核工作台专属状态
│   │   │   └── app.ts              # 全局：用户、导航、系统状态
│   │   ├── api/                    # API 客户端层
│   │   │   ├── client.ts           # axios 实例 + 拦截器
│   │   │   ├── report.ts           # 报告相关接口
│   │   │   ├── issue.ts            # 问题相关接口
│   │   │   └── robot.ts            # 审文对话接口
│   │   └── router/
│   │       └── index.ts
│   ├── public/
│   │   └── mock/                   # 阶段一、二用的 Mock JSON 数据
│   ├── index.html
│   ├── vite.config.ts
│   └── package.json
│
├── backend/                        # Python 后端工程（单体）
│   ├── app/
│   │   ├── main.py                 # FastAPI 入口
│   │   ├── routers/                # API 路由（按业务分模块，但同进程）
│   │   │   ├── auth.py             # 登录、JWT
│   │   │   ├── reports.py          # 报告管理
│   │   │   ├── issues.py           # 问题管理
│   │   │   ├── rules.py            # 规则管理
│   │   │   ├── robot.py            # 审文对话
│   │   │   ├── analytics.py        # 统计聚合
│   │   │   └── admin.py            # 系统管理（审计日志、用户）
│   │   ├── services/               # 业务逻辑层
│   │   │   ├── parser.py           # PDF 解析封装
│   │   │   ├── preprocessor.py     # 文本预处理管道（去空格→合并跨行→章节切分→结构化）
│   │   │   ├── rules_engine.py     # 规则引擎
│   │   │   └── robot_service.py    # LLM 调用与上下文管理
│   │   ├── models/                 # Pydantic 模型 / SQLAlchemy ORM
│   │   └── core/
│   │       ├── config.py           # 环境变量配置
│   │       ├── security.py         # JWT、审计日志中间件
│   │       └── database.py         # 数据库连接
│   ├── alembic/                    # 数据库迁移
│   ├── requirements.txt
│   └── Dockerfile
│
├── docker-compose.yml              # 开发环境一键启动
└── AGENTS.md                       # 项目背景与原型说明（保留）
```

**关键决策**：
- 8 个页面先各放一个 .vue 文件，不要急着拆原子级子组件。只有 AuditWorkbenchView.vue（三栏布局）和 DashboardView.vue（卡片网格）需要内部再拆。
- api/client.ts 先做一层拦截：定义好接口函数，但内部返回 public/mock/ 下的 JSON 数据。接入后端时，只改这一层。
- 后端是单体 FastAPI，按 router 分模块但不拆服务。< 100 用户不需要微服务，拆服务增加运维和通信成本。
- 安全从第一天内置：阶段二后端启动时即包含 JWT 中间件和审计日志中间件。
- 所有原型中的 `onclick="handleIssue(...)"` 改写成组件方法，但**不要过度抽象成通用 Hook**，等业务逻辑稳定后再提取。

---

## 四、当前状态快照（截至 2026-05-13）

> 以下列表取代原 V3 的「三阶段路线图」，反映代码库的真实完成度。

### 已完成的工程基础设施

| 模块 | 完成度 | 关键文件 |
|------|--------|---------|
| 前端 Vue 3 工程 | ✅ 完整 | Vite + Pinia + Vue Router，13 个页面，14 个 API 模块 |
| 后端 FastAPI 骨架 | ✅ 完整 | 14 个路由模块（/api/auth、/api/reports、/api/issues、/api/tasks、/api/robot、/api/analytics、/api/admin、/api/rules、/api/scanner、/api/search、/api/scan-tasks、/api/audit-tasks、/api/extraction-profiles、/api/docs） |
| 数据库 | ✅ 完整 | PostgreSQL，14 个表，4 个 Alembic 迁移版本 |
| 认证与授权 | ✅ 完整 | JWT（Access 15min + Refresh 7天）、RBAC 5 角色、审计日志中间件 |
| 文件安全 | ✅ 完整 | 上传路径安全校验、扩展名白名单、流式保存、大小限制 |
| 审核 Pipeline | ✅ 可端到端运行 | PDF/Word 解析 → 预处理 → LLM 提取 → 规则引擎 → DB 验证 → AI 文字审核 → Issue 归并 |
| Redis | ✅ 已引入 | 任务进度存储、多 Worker 共享 |
| 文件夹扫描 | ✅ 已引入 | watchdog 自动扫描 + DocumentClassifier |
| 双模型 LLM | ✅ 已引入 | 审核模型（gpt-4o，temperature=0.1）+ 对话模型（可独立配置） |
| Spike 验证 | ✅ 3 轮完成 | PDF 解析、规则基线、LLM 提取、端到端语义校验 |

### 已知关键缺口（技术债）

| 缺口 | 严重度 | 影响 |
|------|--------|------|
| 零自动化测试 | 🔴 Critical | 任何改动都是盲改，无法上生产 |
| `_run_audit_pipeline` 同步阻塞事件循环 | 🔴 Critical | 单份报告审核可卡死整个服务 |
| `rules_engine.py` 1742 行上帝对象 | 🔴 Critical | 无法测试、无法 Code Review |
| 加载/空/错误状态设计缺失 | 🔴 Critical | 直接影响用户对系统稳定性感知 |
| 前端 AuditWorkbenchView.vue ~1760 行单体 | 🟠 High | 阻碍多人协作和组件级测试 |
| Issue 状态机无校验 | 🟠 High | 任意角色可跳转任意状态 |
| 内存级限流器多 Worker 失效 | 🟠 High | 横向扩展时攻击者可绕过限流 |
| `file_safety.py` 与 `config.py` 上传路径不一致 | 🟠 High | 路径校验可能失败，存在路径穿越风险 |
| SSE `/events` 非真长连接 | 🟠 Medium | 前端无法持续接收实时事件 |
| `content_html` 一次性加载整份报告 | 🟠 Medium | 年报可能达数 MB，前端卡顿 |

---

## 五、未来 6 个月产品/技术路线图

### 愿景升级：从「审核工具」到「披露智能体」

原 V3 将系统定位为「辅助人工审核的 B 端工具」。基于当前技术验证结果，建议将愿景升级为：

> **「审文」是基金信息披露的自动驾驶副驾驶——不只是发现问题，而是自动生成修订建议、对接业务系统、辅助完成监管报送。**

这一升级不改变当前技术架构（单体 FastAPI + Vue 3 仍足够），但会改变功能优先级和产品边界。

---

### Month 1–2：工程加固（上生产前的必选项）

**目标：修复致命缺陷，使系统达到「可上生产」的最低标准。**

| 优先级 | 任务 | 预估工时 | 验收标准 |
|--------|------|---------|---------|
| P0 | 将 Pipeline 同步阻塞修复为线程池/异步队列 | 1–2 天 | 并发审核 5 份报告时，其他 API 请求响应 < 200ms |
| P0 | 引入 pytest + 核心 API 集成测试 | 2–3 天 | auth、upload、audit 触发、Issue 状态变更均有测试覆盖 |
| P0 | 拆分 `rules_engine.py` 为子模块 + 注册表 | 2–3 天 | 单文件 < 300 行，每条规则可独立单元测试 |
| P0 | 补全加载/空/错误状态设计 | 1–2 天 | Dashboard、审核工作台、对话面板均有明确的骨架屏/空状态/错误态 |
| P1 | Issue 状态机校验 + 权限矩阵细化 | 1 天 | 非法状态流转被拒绝，无权限按钮置灰 + tooltip |
| P1 | 限流器后端 Redis 化 | 1 天 | `docker-compose up --scale api=3` 时限流仍全局生效 |
| P1 | `file_safety.py` 路径统一 + 流式上传 | 0.5 天 | 使用 `settings.UPLOAD_DIR`，50MB+ 文件不读入内存 |
| P1 | 拆分 `AuditWorkbenchView.vue` | 3–5 天 | 三栏拆为独立子组件（DocSidebar、DocContent、AuditPanel），单文件 < 300 行 |

---

### Month 3–4：产品深化（从「能用」到「好用」）

**目标：提升审核效率，降低用户认知负荷，建立数据壁垒。**

| 优先级 | 任务 | 预估工时 | 验收标准 |
|--------|------|---------|---------|
| P0 | 对接上游业务系统（估值/TA）可行性验证 | 1–2 周 | 技术可行性报告，明确恒生/金证系统对接方案 |
| P0 | 自动修订建议（而非仅标记问题） | 1–2 周 | Issue 卡片显示「建议修改为：xxx」，支持一键采纳 |
| P1 | 批量操作 + 键盘快捷键 | 3–5 天 | Y=确认, N=驳回, I=忽略, J/K=切换 Issue |
| P1 | 审核进度可视化优化 | 2–3 天 | Pipeline 各节点支持「部分完成」状态，失败节点可单独重试 |
| P1 | 内容分页加载/虚拟滚动 | 2–3 天 | 100 页年报加载时间 < 1 秒，滚动流畅 |
| P2 | 人机一致率追踪 | 3–5 天 | 后台自动统计审文结论与人工最终判断的一致率，生成趋势图 |
| P2 | 规则引擎插件化 | 1 周 | 新规则可通过配置文件热加载，无需重启服务 |

---

### Month 5–6：战略扩展（可选，取决于商务验证）

**目标：评估产品化可行性，建立竞争壁垒。**

| 优先级 | 任务 | 预估工时 | 前置条件 |
|--------|------|---------|---------|
| P1 | SaaS 化可行性评估 | 2 周 | 完成 3–5 家中小型基金公司调研 |
| P1 | 多租户架构预留 | 2–3 周 | 在数据库层增加 `tenant_id`，规则配置租户隔离 |
| P2 | 私有化 LLM 部署评估 | 1–2 周 | 明确 ChatGLM/Qwen/LLaMA 私有化后的性能/成本对比 |
| P2 | 跨基金公司知识网络 | 2–3 周 | 匿名化规则命中模式，生成行业合规基准报告 |
| P3 | 监管报送底稿自动生成 | 2–3 周 | 对接证监会 XBRL 报送系统（需商务资源） |

---

### 安全加固清单（更新版）

- [x] JWT + HttpOnly Cookie
- [x] 审计日志中间件
- [x] RBAC 五角色权限
- [x] 文件上传安全校验（路径安全、扩展名白名单、大小限制）
- [ ] XSS：所有用户输入和 LLM 返回内容走 DOMPurify
- [ ] 导出防重放：导出接口带 nonce 或限流（10 次/分钟）
- [ ] Issue 状态机流转校验
- [ ] 限流器 Redis 化（支持多 Worker）
- [ ] 上传文件病毒扫描（ClamAV 或云服务）
- [ ] 性能基准测试（QPS、并发任务数、解析耗时上限）

---

## 五、审核工作台详细设计

审核工作台（#page-audit）是整个系统交互最复杂的模块，需要单独设计。

### 5.1 布局结构

```
.audit-workbench
├── .doc-sidebar          # 左侧目录树（固定宽度 240px，可折叠）
│   ├── .report-info      # 报告元数据（基金名称、代码、报告期）
│   ├── .doc-tree         # 章节树（摘要、投资组合、财务报表...）
│   └── .doc-compare-selector  # 比对模式下选择对照报告（原型未实现，阶段三补全）
├── .doc-content          # 中间正文区（flex: 1，独立滚动）
│   ├── .content-toolbar  # 工具栏（缩放、搜索、比对开关）
│   ├── .robot-insight-bar # 审文审核结论横幅
│   └── .content-body     # HTML 渲染区（含高亮 span 标记）
└── .audit-panel          # 右侧审核面板（固定宽度 360px）
    ├── .panel-tabs       # 问题 / 比对 / 跨期 / 文字校验
    ├── .issue-list       # 问题卡片列表
    ├── .issue-detail     # 选中问题的详情
    └── .robot-chat-mini  # 审文迷你对话（可选展开为全面板，原型未实现，阶段二补全）
```

**布局决策**：
- 用 Flex 布局，中间栏 flex: 1，左右固定宽度
- 正文区用 overflow-y: auto，确保能独立滚动，不受左右面板滚动影响
- 左侧目录树在 1366px 以下屏幕可折叠为图标模式（只显示章节 Emoji）

### 5.2 状态流转

```
[用户点击导航 → 审核工作台]
        ↓
[加载报告元数据 + 文档树] ←── 并行请求
        ↓
[用户选择章节 → 加载正文 HTML]
        ↓
[后端返回正文 + Issue 高亮标记]
        ↓
[渲染正文，右侧显示 Issue 卡片列表]
        ↓
[用户点击 Issue 卡片] ──→ [正文滚动到高亮区域]
        ↓
[用户滚动正文] ──→ [IntersectionObserver 反推高亮右侧卡片]
        ↓
[用户处理问题: 确认/驳回/忽略]
        ↓
[前端乐观更新 UI] ──→ [异步提交后端] ──→ [失败则回滚]
```

### 5.3 问题高亮定位方案

正文中需要高亮的区域（如一段文字、一个表格单元格），后端在解析时为其生成**定位标识**：

```ts
interface IssueLocation {
  type: 'paragraph' | 'table-cell' | 'heading';
  nodeId: string;        // 正文 DOM 中的 data-node-id
  startOffset?: number;  // 段落内字符偏移（可选）
  endOffset?: number;
  pageNumber?: number;   // PDF 原页码（用于跳转）
}
```

前端渲染正文时，为每个可定位节点添加 data-node-id，Issue 高亮通过 CSS 类名绑定：

```html
<p data-node-id="sec3.2.p5" class="issue-highlight" data-issue-id="ISS-2026-0042">
  本期基金份额净值增长率为 15.3%...
</p>
```

**为什么不用字符级坐标？**
- 基金定期报告的 PDF 转 HTML 存在排版差异，字符级坐标（如第 1283 个字符到第 1356 个字符）在不同解析引擎下容易漂移
- 段落级或节点级定位更鲁棒，且对用户来说「高亮一整段」比「高亮一行中的几个字符」更易读

---

## 六、「审文」AI 集成方案

审文作为系统的核心 AI 角色，需要从原型中的「静态展示」升级为「真实推理」。

### 6.1 分层架构

```
用户界面层
├── 悬浮召唤球（.robot-fab）── 点击展开对话面板
├── 状态胶囊（.robot-status-pill）── 轮询当前任务进度
├── 思维链（.robot-thinking）── 流式展示推理步骤
└── 见解横幅（.robot-insight-bar）── 展示结论，支持「采纳建议」

交互管理层
├── 对话上下文管理（最近 10 轮 + 当前报告摘要）
├── 快捷提问模板（.quick-asks）
└── 执行步骤卡（.robot-exec-mini）── 展示后端 Pipeline 进度

推理服务层（规则 + LLM 双主力）
├── 规则引擎（本地 Python）── 确定性检查（数值比对、格式校验、跨期连续性）← 初筛主力
├── LLM 结构化提取（API 调用）── 从文本提取分类/财务指标/持仓/份额/净值表现 ← 数据入口主力
├── LLM 文字审核（API 调用）── 5 维度审核（法定披露/表述合规/风险提示/格式规范/语义一致性）← 模糊判断主力
├── LLM 复核（API 调用）── 对规则引擎检出的 Issue 做二次判断 ← 辅助复核
└── RAG 检索（pgvector）── 引用具体法规条款或历史报告作答 ← 知识增强
```

**核心策略：规则引擎与 LLM 各司其职，而非「规则为主、LLM 为辅」。**

> V3 原计划主张「规则引擎为主，LLM 只做复核」。但 Spike 验证和实际实现证明：
> - LLM 在**结构化数据提取**（从非结构化 PDF/Word 提取净值、持仓等）上表现稳定，准确率 > 90%，已成为数据入口的主力
> - LLM 在**文字类审核**（语义一致性、合规性分析）上能有效发现规则引擎难以覆盖的问题
> - 规则引擎仍在**确定性数值检查**（跨表平衡、阈值偏差）上保持主力地位
>
> 因此，当前架构是「规则引擎 + LLM 双主力」：规则负责「算得对不对」，LLM 负责「读得懂不懂」。成本控制和幻觉缓解通过以下措施实现：
> - 审核模型（gpt-4o, temperature=0.1）仅用于提取和审核，对话模型（可配轻量模型）用于 SSE 交互
> - 提取任务使用结构化 JSON Schema 约束输出，降低幻觉概率
> - 文字审核按章节分批调用，单章节 token 控制在 4000 以内
> - 所有 LLM 输出在入库前经过规则引擎二次校验（数值范围、必填字段）

### 6.2 交互时序

**场景：用户点击「让审文重新审核」**

```
用户点击「让审文重新审核」
    ↓
前端 POST /api/reports/{id}/audit → 后端立即返回 taskId
    ↓
前端进入进度状态，审文状态胶囊显示「分析中...」
    ↓
后端 BackgroundTasks 异步执行：PDF 解析 → 规则引擎 → LLM 复核
    ↓
前端每 3 秒轮询 GET /api/tasks/{taskId}/progress
    ↓
阶段结果通过 SSE 推送到前端，更新 .robot-exec-mini 步骤卡
    ↓
审核完成，前端刷新 Issue 列表，审文展示 .robot-insight-bar 结论横幅
```

**为什么用轮询 + SSE，不用 WebSocket？**
- 审核是异步任务，用户不会盯着页面等 30 秒
- SSE 比 WebSocket 更简单、更容易调试、更容易水平扩展
- 审文对话的流式响应用 SSE，EventSource API 足够

### 6.3 Prompt 工程原则（V1）

不要追求一个「万能 Prompt」解决所有问题，**不要试图用一个超大 Prompt 覆盖所有审核场景**——那只会让输出不可预测。按场景拆分：

| 场景 | Prompt 职责 |
|------|------------|
| 规则复核 | 给定规则描述和疑似违规文本，判断是否真的违规，并说明理由 |
| 数值比对 | 给定两组数据（本期 vs 上期），指出异常波动并给出可能原因 |
| 文字校验 | 给定两段相似文本，找出不一致的措辞 |
| 用户问答 | 给定当前报告摘要 + 用户问题，用中文回答，必要时引用法规条款 |

每条 Prompt 必须包含：
- 角色定义（"你是一名基金合规审核专家"）
- 上下文（当前报告的类型、期数、基金名称）
- 输出格式要求（JSON 或 Markdown，必须可解析）
- **反例**（"不要编造法规条款，不确定时回答'无法确认'"）

### 6.4 对话上下文管理

```python
def build_context(session_id: str, user_message: str) -> dict:
    """构建审文对话的上下文窗口"""
    # 1. 取对话历史（最近 10 轮）
    history = get_chat_history(session_id, limit=10)
    # 2. 取当前报告信息
    report = get_current_report(session_id)
    # 3. 用 pgvector 检索相关规则
    relevant_rules = vector_search(user_message, top_k=5)
    # 4. 检索历史相似问题
    similar_issues = vector_search(user_message, table="audit_issue", top_k=3)
    
    return {
        "system_prompt": SYSTEM_PROMPT,
        "report_context": report.summary,
        "relevant_rules": relevant_rules,
        "similar_issues": similar_issues,
        "chat_history": history,
        "user_message": user_message,
    }
```

### 6.5 文本预处理层设计

> Spike 验证发现 PDF 提取文本存在额外空格、跨行拆分、章节边界模糊等问题，导致规则匹配不可靠（基线 100% 但前提是文本干净）。文本预处理层是规则引擎和 LLM 的共同上游，必须在阶段二第一周就实现。

#### 6.5.1 设计目标

| 目标 | 度量标准 |
|------|---------|
| 消除 PDF 提取噪声 | 规则匹配误报率从 Spike 的 ~15% 降至 < 5% |
| 保留语义完整性 | 合并跨行后不丢失/不错乱原文 |
| 输出可定位的结构 | 每个段落/句子携带 `nodeId`，供 Issue 高亮回溯 |
| 处理速度 | 单份报告 < 3 秒（纯文本处理，不含 PDF 解析） |

#### 6.5.2 五阶段管道

```
PDF 文件
  ↓
[Stage 0] parser.py: PDF → 原始文本 + 页码映射
  ↓
[Stage 1] 去空格/去噪声 → 清洗后文本
  ↓
[Stage 2] 合并跨行 → 逻辑段落
  ↓
[Stage 3] 章节切分 → 章节树
  ↓
[Stage 4] 结构化输出 → Section[] (含定位信息)
  ↓
┌─────────────┬──────────────┐
│  规则引擎    │  LLM 复核     │
│ (确定性检查) │ (语义理解)    │
└─────────────┴──────────────┘
```

#### 6.5.3 各阶段输入输出 Schema

**Stage 1：去空格 / 去噪声**

```python
class CleanedLine(BaseModel):
    """单行清洗结果"""
    text: str                    # 清洗后的文本
    page_number: int             # 原始页码
    line_index: int              # 行内序号
    is_blank: bool               # 是否为空行（保留用于段落切分判断）

class Stage1Output(BaseModel):
    lines: list[CleanedLine]
    stats: dict                  # {"removed_spaces": 342, "removed_control_chars": 18}
```

清洗规则（按优先级执行）：
1. 去除 Unicode 控制字符（`\x00`-`\x1F` 中除 `\n` `\t` 外的字符）
2. 去除行内多余空格：连续 2+ 空格压缩为 1 个（`"净 值  增 长 率"` → `"净值增长率"`）
3. 去除行首/行尾空白
4. 保留空行（空行是段落边界的信号，不做删除）

**Stage 2：合并跨行**

> Spike 发现："投资组 合报告 期" 被 PDF 拆成三行，不合并则规则无法匹配 "投资组合报告期"。

```python
class LogicalParagraph(BaseModel):
    """逻辑段落"""
    id: str                      # 如 "p5"（用于后续 nodeId 拼接）
    text: str                    # 合并后的完整文本
    source_lines: list[int]      # 来源行索引 [3, 4, 5]
    page_number: int             # 主页码（首行所在页）
    start_offset: int            # 在全文中的字符偏移
    end_offset: int

class Stage2Output(BaseModel):
    paragraphs: list[LogicalParagraph]
```

合并策略：
```python
def should_merge(current_line: CleanedLine, next_line: CleanedLine) -> bool:
    """判断当前行和下一行是否应该合并"""
    # 1. 下一行不以缩进开头，且不以标点结尾 → 大概率是跨行续接
    # 2. 下一行以小写字母/数字开头（非句首特征）→ 续接
    # 3. 当前行末尾不是句号/分号/冒号 → 续接
    # 4. 两行在同一页且行距 < 1.5 倍正常行距 → 续接（需要 PDF 坐标信息）
    ...
```

**启发式规则优先级**（不依赖 PDF 坐标，仅文本特征）：
| 规则 | 条件 | 动作 |
|------|------|------|
| H1 | 下一行无缩进 + 当前行末尾无标点 | 合并 |
| H2 | 当前行末尾是连接符（"—"、"-"、"～"） | 合并并去除连接符 |
| H3 | 下一行以右括号/逗号/顿号开头 | 合并 |
| H4 | 当前行末尾是左括号/"如"/"即" | 合并 |
| H5 | 两行之间没有空行 + 下一行首字母小写 | 合并 |

> **注意**：H1-H5 都是启发式，准确率约 90-95%。剩余 5-10% 的边界 case 由 LLM 在复核阶段兜底（LLM 对跨行拆分不敏感）。

**Stage 3：章节切分**

```python
class Section(BaseModel):
    """章节"""
    id: str                      # 如 "sec3.2"（与前端 data-node-id 对应）
    title: str                   # 章节标题，如 "3.2 投资组合报告"
    level: int                   # 层级：1=章, 2=节, 3=款
    parent_id: str | None        # 父章节 ID
    children_ids: list[str]      # 子章节 ID 列表
    page_number: int             # 起始页码

class Stage3Output(BaseModel):
    sections: list[Section]
    """章节树（已排序）"""
```

章节标题识别规则：
```python
# 基金定期报告的章节标题模式（确定性高，用正则即可）
SECTION_PATTERNS = [
    r"^(\d+)\s+[\u4e00-\u9fff]+",                    # "3 投资组合报告"
    r"^(\d+\.\d+)\s+[\u4e00-\u9fff]+",               # "3.2 投资组合报告"
    r"^（[一二三四五六七八九十]+）[\u4e00-\u9fff]+",    # "（一）报告期末基金资产组合"
    r"^(附表|附录|附注)[\u4e00-\u9fff]*",              # "附表1"
    r"^(重要提示|目录|基金简介|主要财务指标)",           # 常见固定章节
]
```

> 基金定期报告格式由证监会《公开募集证券投资基金信息披露内容与格式准则》规范，章节结构高度标准化。正则匹配准确率 > 98%，无需 LLM 识别。

**Stage 4：结构化输出**

```python
class StructuredSection(BaseModel):
    """最终结构化章节——直接喂给规则引擎和 LLM"""
    id: str                      # "sec3.2"
    title: str                   # "3.2 投资组合报告"
    level: int
    parent_id: str | None
    paragraphs: list[LogicalParagraph]  # 该章节下的所有段落
    full_text: str               # 该章节的完整文本（拼接 paragraphs）
    # 定位信息
    page_range: tuple[int, int]  # (起始页, 结束页)
    char_range: tuple[int, int]  # (全文偏移起始, 全文偏移结束)

class Stage4Output(BaseModel):
    """preprocessor.py 的最终输出"""
    report_id: str
    sections: list[StructuredSection]
    metadata: dict               # {"total_pages": 45, "total_chars": 52380, "parse_time_ms": 2340}
```

#### 6.5.4 与下游的集成接口

```python
# 规则引擎调用
def run_rules(context: RuleContext) -> list[Issue]:
    sections = preprocessor.process(pdf_bytes)  # → Stage4Output
    for section in sections:
        for rule in enabled_rules:
            if rule.applies_to(section):        # 按章节过滤适用规则
                issues = rule.check(section)    # section.full_text 是干净的
    ...

# LLM 复核调用
def llm_review(issue: Issue, section: StructuredSection) -> ReviewResult:
    prompt = f"""
    以下是基金定期报告的一个章节：
    ---
    章节标题：{section.title}
    正文内容：
    {section.full_text}
    ---
    规则引擎标记了以下疑似问题：
    {issue.title}: {issue.description}
    请判断该问题是否成立，并说明理由。
    """
    ...
```

**关键设计决策**：
- 规则引擎接收 `StructuredSection` 而非原始文本，确保匹配的文本与用户看到的高亮区域一致
- LLM 复核时传入整个章节上下文（而非单句），因为合规判断通常需要上下文
- `full_text` 字段是 LLM 的输入，`paragraphs` 字段是规则引擎逐段匹配的输入

#### 6.5.5 配置项

```python
class PreprocessorConfig(BaseModel):
    """预处理管道配置——写入 config.py，环境变量可覆盖"""
    # Stage 1
    collapse_spaces: bool = True              # 压缩多余空格
    remove_control_chars: bool = True         # 移除控制字符
    # Stage 2
    merge_cross_line: bool = True             # 启用跨行合并
    merge_aggressive: bool = False            # 激进合并模式（降低合并阈值，适合行距混乱的 PDF）
    # Stage 3
    section_patterns: list[str] = SECTION_PATTERNS  # 章节标题正则
    custom_sections: list[dict] = []          # 自定义章节（特殊基金类型）
    # Stage 4
    max_section_chars: int = 8000             # 单章节最大字符数（超过则按段落拆分为子章节，控制 LLM token）
    include_page_numbers: bool = True         # 输出是否含页码
```

#### 6.5.6 错误处理与回退

| 异常场景 | 检测方式 | 回退策略 |
|---------|---------|---------|
| 章节标题识别失败（正则全不命中） | sections 为空或仅 1 项 | 将全文视为单章节，记 warning 日志 |
| 跨行合并错误（句号出现在段落中间） | 后验检查：句号后紧跟无大写/非句首 | 拆回原始行，记 warning 日志 |
| 段落过短（< 5 字符） | 阈值检查 | 合并到上一段落 |
| 段落过长（> max_section_chars） | 阈值检查 | 按 `。` 句号切分为子段落 |
| PDF 解析异常（加密/损坏） | parser.py 抛出异常 | 上层捕获，返回用户友好错误 "文件无法解析，请确认未加密" |

---

## 七、安全与合规设计

### 7.1 认证与授权（阶段二内置）

```
登录 → JWT 签发（Access Token 15 分钟 + Refresh Token 7 天）
    ↓
前端存 Access Token 于内存，Refresh Token 于 HttpOnly Cookie
    ↓
每次 API 请求带 Authorization: Bearer <token>
    ↓
后端中间件校验 JWT → 解析用户角色 → 注入请求上下文
```

### 7.2 RBAC 权限矩阵

> **角色说明**：矩阵综合了设计文档与前端原型的角色定义。原型中的"信息披露人员"对应信息披露岗，"基金会计"为原型新增角色（负责报告编制与提交复核），规则管理员和系统管理员仅在管理后台出现。

| 操作 | 信息披露岗 | 基金会计 | 合规岗 | 规则管理员 | 系统管理员 |
|------|-----------|---------|--------|-----------|-----------|
| 查看报告 | ✅ | ✅ | ✅ | ✅ | ✅ |
| 上传报告 | ✅ | ✅ | ❌ | ❌ | ✅ |
| 标记 Issue | ✅ | ❌ | ❌ | ❌ | ✅ |
| 确认/驳回 Issue | ❌ | ❌ | ✅ | ❌ | ✅ |
| 提交报告复核 | ❌ | ✅ | ❌ | ❌ | ✅ |
| 批量导出 | ✅ | ✅ | ✅ | ✅ | ✅ |
| 管理规则 | ❌ | ❌ | ❌ | ✅ | ✅ |
| 管理用户/数据源 | ❌ | ❌ | ❌ | ❌ | ✅ |

**关键约束**：合规岗不能复核自己标记的 Issue（防止自审自批）；基金会计不能直接确认/驳回 Issue，只能提交复核。

### 7.2.1 问题状态机

```
待处理 ──→ 已确认（合规岗确认问题成立）
    │──→ 已驳回（合规岗判定为误报）
    │──→ 已忽略（信息披露岗标记为无需处理）
    │
已确认 ──→ 已修订（信息披露岗完成修改）
    │
已修订 ──→ 已关闭（合规岗复核通过后关闭）
已驳回/已忽略 ──→ 已关闭（超期自动关闭或人工关闭）
```

- 待处理 → 已确认/已驳回/已忽略：合规岗操作
- 已确认 → 已修订：信息披露岗修改后自动流转
- 已修订 → 已关闭：合规岗复核确认
- 已关闭为终态，不可回退

### 7.2.2 报告状态

```
待审核 ──→ 审核中（触发审核后自动流转）
审核中 ──→ 已完成（所有 Issue 处理完毕）
已完成 ──→ 已归档（人工归档或超期自动归档）
```

### 7.3 审计日志（阶段二内置）

```sql
CREATE TABLE audit_logs (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id UUID NOT NULL REFERENCES users(id),
    action VARCHAR(50) NOT NULL,       -- 'issue_confirmed', 'report_exported'...
    target_type VARCHAR(20) NOT NULL,  -- 'report', 'issue', 'rule', 'user'
    target_id VARCHAR NOT NULL,
    old_value JSONB,                   -- 变更前的值
    new_value JSONB,                   -- 变更后的值
    ip_address INET,
    user_agent TEXT,
    created_at TIMESTAMPTZ DEFAULT now()
);

-- 审计日志只允许查询，禁止修改和删除
-- 通过数据库行级安全策略（RLS）或应用层强制实现
```

必须记录的事件：
- 所有 Issue 的状态变更（含 old_value 和 new_value）
- 所有报告上传、审核触发、审核完成
- 所有批量导出（含导出的报告 ID 列表）
- 所有规则的新增/修改/禁用

### 7.4 输入安全

- **XSS**：所有用户输入（搜索框、对话消息）和 LLM 返回内容走 DOMPurify 消毒——**LLM 返回内容是不可信的**，不能直接 v-html
- **SQL 注射**：SQLAlchemy 参数化查询，**禁止字符串拼接 SQL**——金融系统没有例外
- **文件上传**：限制类型（PDF、DOCX、XLSX）、大小（< 50 MB）、病毒扫描（ClamAV 或云服务）

---

## 八、数据库核心表结构

```sql
-- 用户
CREATE TABLE users (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    username VARCHAR(50) NOT NULL UNIQUE,
    display_name VARCHAR(50) NOT NULL,
    role VARCHAR(20) NOT NULL,           -- 'auditor', 'fund_accountant', 'reviewer', 'rule_admin', 'admin'
    password_hash VARCHAR NOT NULL,
    is_active BOOLEAN DEFAULT true,
    created_at TIMESTAMPTZ DEFAULT now()
);

-- 基金
CREATE TABLE fund (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    code VARCHAR(10) NOT NULL UNIQUE,    -- 基金代码
    name VARCHAR(100) NOT NULL,          -- 基金名称
    type VARCHAR(20),                    -- 基金类型（主动权益/债券型/被动指数/货币型）
    manager VARCHAR(50),                 -- 基金经理
    created_at TIMESTAMPTZ DEFAULT now()
);

-- 报告
CREATE TABLE report (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    fund_id UUID NOT NULL REFERENCES fund(id),
    report_type VARCHAR(20) NOT NULL,    -- 季报/半年报/年报
    period_end DATE NOT NULL,            -- 报告期截止日
    version VARCHAR(20) DEFAULT '初稿',  -- 初稿/修改稿/终稿
    parent_version_id UUID REFERENCES report(id),  -- 版本链
    file_url TEXT,                       -- 文件存储地址
    parsed_structure JSONB,              -- 解析后的章节结构（目录树）
    status VARCHAR(20) DEFAULT '待审核', -- 待审核/审核中/已完成/已归档
    created_at TIMESTAMPTZ DEFAULT now()
);

-- 审核问题
CREATE TABLE audit_issue (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    report_id UUID NOT NULL REFERENCES report(id),
    severity VARCHAR(10) NOT NULL,       -- danger/warning/info
    section VARCHAR(100),               -- 所属章节
    title VARCHAR(200) NOT NULL,        -- 问题标题
    description TEXT,                    -- 问题描述
    rule_id UUID REFERENCES rule(id),   -- 关联规则
    highlight_pos JSONB,                -- 高亮位置 {type, nodeId, startOffset?, endOffset?, pageNumber?}
    status VARCHAR(20) DEFAULT '待处理', -- 待处理/已确认/已驳回/已修订/已忽略/已关闭
    handler UUID REFERENCES users(id),
    handled_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ DEFAULT now()
);

-- 规则
CREATE TABLE rule (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    parent_id UUID REFERENCES rule(id),  -- 分类树
    category VARCHAR(50) NOT NULL,       -- 分类（合规/数据/格式/逻辑）
    code VARCHAR(20) NOT NULL UNIQUE,    -- 规则编号（如 R-0412）
    name VARCHAR(200) NOT NULL,          -- 规则名称
    description TEXT,                    -- 规则描述
    expression TEXT,                     -- 校验表达式/逻辑
    enabled BOOLEAN DEFAULT true,
    created_at TIMESTAMPTZ DEFAULT now()
);

-- 审核会话
CREATE TABLE audit_session (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    report_id UUID NOT NULL REFERENCES report(id),
    operator UUID NOT NULL REFERENCES users(id),
    robot_verdict TEXT,                  -- 审文结论
    confidence DECIMAL(5,2),            -- 置信度
    started_at TIMESTAMPTZ DEFAULT now(),
    completed_at TIMESTAMPTZ
);

-- 审文对话历史
CREATE TABLE robot_chat_message (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    session_id UUID NOT NULL,
    role VARCHAR(10) NOT NULL,           -- 'user' / 'assistant'
    content TEXT NOT NULL,
    created_at TIMESTAMPTZ DEFAULT now()
);
```

---

### 8.1 仪表盘（Dashboard）详细设计

> 原型中的 Dashboard 远不止"KPI 卡片"，包含批量处理流程监控、待办任务、系统动态等丰富内容，此前设计文档未覆盖，现补充。

### 8.1.1 页面结构

```
#page-dashboard
├── .robot-hero               # 审文问候横幅（含快捷提问芯片）
├── .kpi-grid                 # 4 个 KPI 指标卡
│   ├── 待审核报告数           # 蓝色 📄，趋势：较昨日变化
│   ├── 待处理问题数           # 橙色 ⚠️，趋势：今日已处理数
│   ├── 本披露窗口进度         # 绿色 📅，百分比 + 剩余天数
│   └── 规则命中率             # 紫色 🎯，环比变化
├── .pipeline-card            # 批量处理流程监控（核心组件）
│   ├── .pipeline-overview    # 摘要统计（今日批次/正在处理/已完成/暂停）
│   ├── .pipeline-body        # 5 节点流水线可视化
│   │   ├── 📥 文件读取        # 进度条 + 份数 + 平均耗时
│   │   ├── 📂 文件分拣        # 按基金/期次归类
│   │   ├── 🔍 信息提取        # 表格/段落结构化
│   │   ├── 🤖 审文审核        # 当前节点（呼吸动画），调用规则数
│   │   └── ✅ 结果复核        # 已完成份数 + 进入工作台按钮
│   └── .pipeline-footer      # 底部两栏
│       ├── 近1小时吞吐速率     # SVG 面积图 + 份/小时
│       └── 实时活动日志        # 每3秒刷新，时间戳 + 事件类型
├── .dashboard-grid           # 两栏布局
│   ├── .card 待办任务         # Tab 切换：待审核报告/待处理问题/待复核
│   │   └── .task-list         # 每项显示基金名+报告期+截止日+严重度标签
│   └── .card 系统动态         # 操作日志流
└── （底部区域：数据源状态/快捷入口等，V1 简化）
```

### 8.1.2 批量处理流程监控 · 交互逻辑

```
Dashboard 加载
    ↓
并行请求：GET /api/analytics/dashboard-kpi + GET /api/tasks/pipeline
    ↓
pipeline-card 渲染：
  - 无活跃任务时：显示最近一次完成的流水线（灰色已完成态）
  - 有活跃任务时：当前节点呼吸动画 + 进度条动画
    ↓
用户点击「进入工作台」→ 路由跳转 /audit?reportId=xxx
    ↓
pipeline-footer 实时活动：
  - SSE 推送 GET /api/tasks/events → 追加日志条目
  - 保留最近 20 条，超出时 FIFO
```

### 8.1.3 后端接口

| 方法 | 路径 | 说明 |
|------|------|------|
| GET | /api/analytics/dashboard | 聚合返回 KPI + pipeline 概览 |
| GET | /api/tasks/pipeline | 批量处理流水线状态（含各节点进度） |
| GET | /api/tasks/events | SSE 实时活动推送 |

---

### 8.2 统计报表（Analytics）详细设计

> 原型中的 Analytics 页面包含 6 个 KPI、5 行图表区域、审文绩效评价、成长时间线等，设计文档此前未覆盖。

### 8.2.1 页面结构

```
#page-analytics
├── .robot-hero               # 审文绩效报头带（季度评级 + 评分 + 概要 + 时间范围选择器）
├── .kpi-grid (6列)           # 6 个 KPI 指标卡
│   ├── 🤖 审文累计审核         # 环比变化
│   ├── ⚡ 自动通过率           # 百分点变化
│   ├── ⏱ 平均审核用时         # 分:秒 格式
│   ├── 🚨 严重问题拦截         # 拦截度百分比
│   ├── ✅ 人机结论一致率        # 百分点变化
│   └── 💼 节省人工工时         # ≈ 分析师人数
├── 第一行：审核量趋势 + 问题类型分布
│   ├── 📈 审核量趋势折线图     # 双线（自动通过 + 需人工复核），30/90/365天切换
│   └── 🎯 问题类型环形图       # 数值性错误/文字合规/格式规范/跨期异常
├── 第二行：人机准确率 PK + 严重度分布
│   ├── ⚔️ 审文vs人工准确率对比  # 分组柱状图，5 类问题维度
│   └── 🚦 问题严重度堆叠条      # 按类型分严重/警告/提示
├── 第三行：Top 10 规则命中率   # 柱状图 + 规则编号 + 规则简称
├── 第四行（三栏）：
│   ├── 📌 按基金类型审核表现    # 表格：审核量/准确率/平均用时
│   ├── 🕸 审文能力雷达图        # 6维：多源比对/文档内/跨期/跨文档/文字合规/表述匹配
│   └── 🔥 处理节奏热力图        # 一周×24小时，grid 渲染
├── 第五行：审文成长 + 成本测算
│   ├── 🌱 成长时间线            # 版本更新/规则学习/里程碑
│   └── 💼 成本节约测算          # 4 格：累计工时/折合成本/交付提速/退回减少
└── 每个图表下方附 .robot-thinking 审文自评
```

### 8.2.2 关键数据维度

| 维度 | 数据来源 | 计算方式 |
|------|---------|---------|
| 审核量 | audit_session | 按时间范围 COUNT |
| 自动通过率 | audit_issue + audit_session | 无严重/警告 Issue 的报告占比 |
| 平均审核用时 | audit_session.completed_at - started_at | AVG，按报告类型分组 |
| 人机一致率 | audit_issue (status=已确认/已驳回) | 审文结论与人工最终判断一致的比例 |
| 严重问题拦截 | audit_issue (severity=danger) | COUNT WHERE status=已确认 |
| 节省工时 | 人工审核平均用时 × 审核量 - 实际用时 | 按 ¥550/h 测算折合成本 |

### 8.2.3 后端接口

| 方法 | 路径 | 说明 |
|------|------|------|
| GET | /api/analytics/summary | 聚合 KPI + 审文评级 |
| GET | /api/analytics/trend | 审核量趋势（按日/周/月） |
| GET | /api/analytics/issue-distribution | 问题类型 + 严重度分布 |
| GET | /api/analytics/rule-performance | 规则命中率 Top N |
| GET | /api/analytics/robot-performance | 雷达图 + 人机对比数据 |
| GET | /api/analytics/cost-savings | 工时节省 + 成本测算 |
| GET | /api/analytics/growth-timeline | 审文成长时间线事件 |

---

## 九、不做清单（Will Not Do）

以下事项在 V1 阶段明确不做，避免范围蔓延：

| 不做 | 原因 | 何时可能做 |
|------|------|-----------|
| 微服务架构 | 单体足够支撑到 10 万报告量级，拆服务需要运维人力 | 多团队并行开发、不同模块发布节奏不一致时 |
| GraphQL | RESTful 足够表达 CRUD，GraphQL 的 N+1 和缓存问题增加复杂度 | 前端需要极度灵活的数据查询能力时 |
| 自研 PDF 渲染引擎 | 浏览器原生渲染 + 后端坐标映射成本最低，**不要自己写 PDF 解析引擎**——这是基金公司的核心业务，不是团队的核心能力 | 需要像素级精确比对两份 PDF 时 |
| 复杂工作流引擎（Camunda 等） | 审核状态机很简单（6 个状态），代码里用枚举足够，**不要上 Camunda**——杀鸡用牛刀 | 需要跨部门审批流、会签、退回等复杂流程时 |
| 移动端适配 | B 端金融审核 99% 在桌面端，响应式只做 1366px+ | 管理层需要在平板查看统计报表时 |
| 微前端 | 8 个模块共享组件多，微前端没有收益 | 不同模块由不同技术栈团队维护时 |
| 实时协作编辑 | 多用户同时编辑一份报告的场景极少 | 需要类似 Google Docs 的协同审核时 |
| 独立向量数据库（Milvus 等） | V1 用 pgvector 足够，与 PostgreSQL 统一运维 | 需要语义搜索百万份历史报告时 |
| Redis 缓存 | < 100 用户，数据库查询 + 应用层缓存足够 | 接口响应 P99 > 500ms 且瓶颈在数据库时 |
| Celery 任务队列 | BackgroundTasks 够用，审核任务不需要复杂调度 | 需要定时任务、优先级队列、重试策略时 |

---

## 十、当前技术债清单（取代原「第一周执行清单」）

以下清单按严重度排序，是系统上生产前必须逐项解决或明确接受的风险。

### 🔴 Critical（阻塞上线）

| # | 技术债 | 位置 | 影响 | 建议修复方案 | 预估工时 |
|---|--------|------|------|-------------|---------|
| 1 | Pipeline 同步阻塞事件循环 | `reports.py._run_audit_pipeline` | 单份报告审核期间整个服务无响应 | 将 `run_rules`、`run_db_validation` 包裹进 `asyncio.to_thread()`，或引入 Celery/arq | 1–2 天 |
| 2 | 零自动化测试 | 全局 | 任何改动都是盲改，2am Friday 无安全网 | 引入 pytest + TestClient，优先覆盖 auth、upload、audit 触发、Issue 状态变更 | 2–3 天 |
| 3 | `rules_engine.py` 1742 行上帝对象 | `services/rules_engine.py` | 无法测试、无法 Code Review、多人协作冲突 | 按规则类别拆分为子模块，引入规则注册表 + 插件化加载 | 2–3 天 |
| 4 | 加载/空/错误状态设计缺失 | 全局前端 | 用户面对白屏或卡住无反馈，感知系统不稳定 | 定义骨架屏（skeleton）/空状态（empty）/错误态（error）三层组件体系 | 1–2 天 |

### 🟠 High（严重影响体验或安全）

| # | 技术债 | 位置 | 影响 | 建议修复方案 | 预估工时 |
|---|--------|------|------|-------------|---------|
| 5 | 前端 AuditWorkbenchView.vue 单体文件 | `views/AuditWorkbenchView.vue` (~1760 行) | 改一行可能影响 8 个模块，无法组件级测试 | 拆分为 DocSidebar、DocContent、AuditPanel 等独立子组件 | 3–5 天 |
| 6 | Issue 状态机无校验 | `issues.py` | 任意角色可跳转任意状态，合规流程形同虚设 | 实现状态流转校验函数，拒绝非法跳转 | 1 天 |
| 7 | 内存级限流器多 Worker 失效 | `rate_limiter.py` | 横向扩展时限流完全失效 | 将限流后端切换到 Redis 滑动窗口 | 1 天 |
| 8 | 上传路径不一致 | `file_safety.py` vs `config.py` | 路径校验可能失败，存在路径穿越风险 | `file_safety.py` 统一读取 `settings.UPLOAD_DIR` | 0.5 天 |
| 9 | 文件上传先读内存再校验大小 | `reports.py` | 50MB+ 文件可能导致 OOM Kill | `upload_report` 改用 `save_upload_file` 的流式实现 | 0.5 天 |
| 10 | SSE `/events` 非真长连接 | `tasks.py` | 前端无法持续接收实时事件 | 改为循环推送 + 心跳，或移除 SSE 仅保留轮询 | 1 天 |
| 11 | `content_html` 一次性加载整份报告 | `reports.py` | 年报可能达数 MB，前端渲染卡顿 | 按章节分页加载，或前端虚拟滚动 | 2–3 天 |
| 12 | `reports.py` 路由承载业务核心 | `reports.py` (1098 行) | 违反分层原则，无法对 Pipeline 单元测试 | 将 Pipeline 逻辑下沉到 `services/pipeline.py` | 1–2 天 |

### 🟡 Medium（有优化空间）

| # | 技术债 | 位置 | 影响 | 建议修复方案 | 预估工时 |
|---|--------|------|------|-------------|---------|
| 13 | 乐观更新回滚视觉未定义 | `AuditWorkbenchView.vue` | 提交失败后用户体验不一致 | 定义三态视觉：即时响应→成功确认→失败回滚 | 0.5 天 |
| 14 | `text_auditor.py` 逐章节调用 LLM | `services/text_auditor.py` | 15 个章节 = 15 次 API 调用，成本线性增长 | 合并相邻短章节批量审核，或设置章节上限 | 1 天 |
| 15 | `force_rerun` 不清理旧 Task | `reports.py` | 历史 task 查询出现「有 task 无 issue」不一致 | `force_rerun` 时级联删除关联 AuditTask 和 Redis 进度 | 0.5 天 |
| 16 | 前端 `loadIssues` 固定 pageSize:100 | `AuditWorkbenchView.vue` | Issue 超过 100 个时前端不显示 | 增加分页 UI 或无限滚动 | 0.5 天 |
| 17 | 无代码格式化/Lint 工具 | 全局 | 风格不一致，低级错误无法自动发现 | 引入 ruff（后端）+ vue-tsc --noEmit（前端）pre-commit 钩子 | 0.5 天 |

---

## 十一、风险与应对

| 风险 | 概率 | 影响 | 应对策略 |
|------|------|------|----------|
| PDF 解析效果差（表格错乱、文字断行） | 中 | 高 | 阶段二最早验证。如果开源方案不行，立即切换 Azure Document Intelligence 等云服务 |
| LLM 幻觉导致误报/漏报 | 高 | 高 | 不要依赖 LLM 做初筛，只做复核。规则引擎负责确定性检查，LLM 负责模糊判断。严重问题必须人工复核，审文结论标注置信度 |
| 审核工作台三栏联动性能差（正文 10 万字符卡顿） | 中 | 中 | 正文分页加载或虚拟滚动。Issue 高亮用 CSS 类名而非动态插入 DOM |
| 基金季报格式变更导致解析失效 | 低 | 高 | 解析层做版本管理，新格式上线前在测试环境验证 |
| 用户不接受 AI 建议（信任问题） | 中 | 中 | 审文每条结论必须附带推理过程（思维链）和依据来源，让用户可追溯 |
| 数据安全合规 | 低 | 高 | 敏感数据不出内网；审计日志全量记录；后续迁移私有部署模型 |

---

## 十二、团队与排期

### 团队配置

| 角色 | 人数 | 职责 |
|------|------|------|
| 前端工程师 | 1-2 | 拆分原型、页面开发、联调 |
| 后端工程师 | 1-2 | 业务 API 开发、数据库、安全 |
| AI 工程师 | 1 | Prompt 工程、规则引擎、RAG |
| 产品/业务 | 1 | 需求澄清、验收测试 |

### 里程碑排期

| 阶段 | 周期 | 交付物 | 可演示内容 |
|------|------|--------|-----------|
| 阶段一 | 第 1–2 周 | 前后端骨架、数据库建表、Mock API | 8 个页面可切换，视觉与原型一致 |
| 阶段二 | 第 3–6 周 | 审核工作台跑通、AI 验证完成 | 一份真实报告从上传到审核完成的完整流程 |
| 阶段三 | 第 7–10 周 | 全模块真实数据、安全加固、导出 | 可交付的 V1 系统 |

**总预估周期**：8–10 周。建议按阶段交付，每个阶段可独立演示。

---

## 十三、部署方案

### 开发环境：Docker Compose（第一天就配好）

```yaml
version: '3.8'
services:
  api:
    build: ./backend
    ports: ["8000:8000"]
    depends_on: [postgres]
    environment:
      - DATABASE_URL=postgresql://user:pass@postgres:5432/auditdb
      - JWT_SECRET=${JWT_SECRET}
      - LLM_API_KEY=${LLM_API_KEY}
    volumes: ["./backend:/app"]  # 开发时热重载

  postgres:
    image: postgres:16
    volumes: ["pgdata:/var/lib/postgresql/data"]
    environment:
      POSTGRES_DB: auditdb
      POSTGRES_USER: user
      POSTGRES_PASSWORD: pass
    ports: ["5432:5432"]

volumes:
  pgdata:
```

**注意**：初期不引入 Redis、MinIO、Celery worker。文件存储先用本地磁盘，确认需要后再加 MinIO/OSS。

### 生产环境

- 容器化部署（Docker），单机即可支撑 < 100 用户
- Nginx 反向代理 + SSL
- PostgreSQL 定时备份（pg_dump + cron）
- 日志收集（文件轮转，初期不需要 ELK）
- 后续按需引入：Kubernetes、MinIO/OSS、Redis、Celery、监控体系

---

## 十四、API Schema 规范

> 本节定义阶段二核心接口的完整请求/响应契约，作为前后端联调的唯一依据。
> 所有接口均遵循以下通用约定，不再在每个接口中重复。

### 14.1 通用约定

**认证**：
- 除 `POST /api/auth/login` 外，所有接口需携带 `Authorization: Bearer <jwt_token>`
- JWT Payload 包含 `sub`(user_id)、`role`、`exp`

**时间格式**：ISO 8601，如 `2026-05-03T14:30:00+08:00`

**分页**：查询参数 `page`（默认 1）+ `page_size`（默认 20，上限 100）

**统一错误响应**：

```json
{
  "error": {
    "code": "REPORT_NOT_FOUND",
    "message": "报告不存在",
    "detail": null
  }
}
```

| HTTP Status | 含义 | 典型 code |
|-------------|------|-----------|
| 400 | 请求参数错误 | `VALIDATION_ERROR`、`INVALID_PARAM` |
| 401 | 未认证 | `UNAUTHORIZED`、`TOKEN_EXPIRED` |
| 403 | 无权限 | `FORBIDDEN`、`ROLE_NOT_ALLOWED` |
| 404 | 资源不存在 | `REPORT_NOT_FOUND`、`ISSUE_NOT_FOUND` |
| 409 | 状态冲突 | `CONFLICT_STATE`、`DUPLICATE_UPLOAD` |
| 422 | 请求体校验失败 | FastAPI 默认 422（Pydantic 校验） |
| 500 | 服务端错误 | `INTERNAL_ERROR` |

**ID 格式**：UUID v4，字符串形式 `"550e8400-e29b-41d4-a716-446655440000"`

---

### 14.2 认证接口

#### POST /api/auth/login

**Request Body**：

```json
{
  "username": "zhangsan",
  "password": "plain_text_password"
}
```

| 字段 | 类型 | 必填 | 说明 |
|------|------|------|------|
| username | string | 是 | 用户名 |
| password | string | 是 | 明文密码（HTTPS 传输） |

**Response 200**：

```json
{
  "access_token": "eyJhbGciOiJIUzI1NiIs...",
  "refresh_token": "eyJhbGciOiJIUzI1NiIs...",
  "token_type": "bearer",
  "expires_in": 900,
  "user": {
    "id": "550e8400-e29b-41d4-a716-446655440000",
    "username": "zhangsan",
    "display_name": "张三",
    "role": "auditor"
  }
}
```

| 字段 | 类型 | 说明 |
|------|------|------|
| access_token | string | 访问令牌，15 分钟有效 |
| refresh_token | string | 刷新令牌，7 天有效 |
| expires_in | integer | access_token 有效秒数 |
| user.role | string | 枚举：`auditor` / `fund_accountant` / `reviewer` / `rule_admin` / `admin` |

**Error 401**：`INVALID_CREDENTIALS`

---

#### POST /api/auth/refresh

**Request Body**：

```json
{
  "refresh_token": "eyJhbGciOiJIUzI1NiIs..."
}
```

**Response 200**：与 login 响应结构相同（返回新的 access_token 和 refresh_token）

**Error 401**：`TOKEN_EXPIRED`（refresh_token 已过期，需重新登录）

---

### 14.3 报告接口

#### GET /api/reports/{id}

获取报告元数据 + 文档树。

**Path Parameters**：

| 参数 | 类型 | 说明 |
|------|------|------|
| id | UUID | 报告 ID |

**Response 200**：

```json
{
  "id": "550e8400-e29b-41d4-a716-446655440000",
  "fund": {
    "id": "660e8400-e29b-41d4-a716-446655440001",
    "code": "000001",
    "name": "华夏成长混合",
    "type": "主动权益",
    "manager": "王明"
  },
  "report_type": "季报",
  "period_end": "2026-03-31",
  "version": "初稿",
  "status": "审核中",
  "file_url": "/uploads/000001_2026Q1.pdf",
  "document_tree": [
    {
      "id": "sec1",
      "title": "重要提示",
      "level": 1,
      "page_number": 1,
      "children": []
    },
    {
      "id": "sec3",
      "title": "投资组合报告",
      "level": 1,
      "page_number": 8,
      "children": [
        {
          "id": "sec3.2",
          "title": "3.2 报告期末基金资产组合",
          "level": 2,
          "page_number": 9,
          "children": []
        }
      ]
    }
  ],
  "issue_summary": {
    "danger": 2,
    "warning": 5,
    "info": 3
  },
  "created_at": "2026-04-28T10:30:00+08:00"
}
```

| 字段 | 类型 | 说明 |
|------|------|------|
| document_tree | DocNode[] | 章节树，与左侧目录树直接对应 |
| DocNode.id | string | 章节标识，如 `"sec3.2"`，与正文 DOM 的 `data-node-id` 对应 |
| DocNode.level | integer | 层级：1=章，2=节，3=款 |
| issue_summary | object | 各严重度 Issue 计数（方便前端渲染角标） |

**Error 404**：`REPORT_NOT_FOUND`

---

#### GET /api/reports/{id}/content

获取报告正文 HTML（含高亮标记）。

**Path Parameters**：

| 参数 | 类型 | 说明 |
|------|------|------|
| id | UUID | 报告 ID |

**Query Parameters**：

| 参数 | 类型 | 默认 | 说明 |
|------|------|------|------|
| section_id | string | null | 指定章节 ID，仅返回该章节内容；null 返回全文 |
| highlight_issues | boolean | true | 是否在正文中嵌入 Issue 高亮标记 |

**Response 200**：

```json
{
  "report_id": "550e8400-e29b-41d4-a716-446655440000",
  "section_id": null,
  "content_html": "<div class=\"doc-section\" data-node-id=\"sec1\"><h2>重要提示</h2><p data-node-id=\"sec1.p1\" class=\"issue-highlight\" data-issue-ids=\"ISS-2026-0001,ISS-2026-0003\">本公司董事会及董事保证本报告所载资料不存在虚假记载...</p></div><div class=\"doc-section\" data-node-id=\"sec3\"><h2>投资组合报告</h2>...</div>",
  "total_sections": 12,
  "total_chars": 52380
}
```

| 字段 | 类型 | 说明 |
|------|------|------|
| content_html | string | 渲染后的 HTML，每个可定位节点带 `data-node-id` |
| data-issue-ids | string | 高亮节点关联的 Issue ID 列表（逗号分隔） |

**高亮标记规则**：
- 段落级高亮：`<p data-node-id="sec3.2.p5" class="issue-highlight" data-issue-ids="ISS-2026-0042">`
- 表格单元格高亮：`<td data-node-id="sec3.2.t1.r3.c2" class="issue-highlight" data-issue-ids="ISS-2026-0043">`
- 标题高亮：`<h3 data-node-id="sec3.2" class="issue-highlight" data-issue-ids="ISS-2026-0044">`

**Error 404**：`REPORT_NOT_FOUND`；**Error 409**：`REPORT_NOT_PARSED`（报告尚未完成解析）

---

#### GET /api/reports/{id}/issues

获取报告的审核问题列表。

**Path Parameters**：

| 参数 | 类型 | 说明 |
|------|------|------|
| id | UUID | 报告 ID |

**Query Parameters**：

| 参数 | 类型 | 默认 | 说明 |
|------|------|------|------|
| severity | string | null | 过滤严重度：`danger` / `warning` / `info` |
| status | string | null | 过滤状态：`待处理` / `已确认` / `已驳回` / `已修订` / `已忽略` / `已关闭` |
| section_id | string | null | 过滤章节 |
| page | integer | 1 | 页码 |
| page_size | integer | 50 | 每页条数 |

**Response 200**：

```json
{
  "total": 10,
  "page": 1,
  "page_size": 50,
  "items": [
    {
      "id": "770e8400-e29b-41d4-a716-446655440010",
      "report_id": "550e8400-e29b-41d4-a716-446655440000",
      "severity": "danger",
      "section": "sec3.2",
      "section_title": "3.2 报告期末基金资产组合",
      "title": "期末净值与上期偏差超过 20%",
      "description": "本期期末基金份额净值 1.234 元，上期 0.987 元，偏差 25.03%，超过 20% 阈值",
      "rule": {
        "id": "880e8400-e29b-41d4-a716-446655440020",
        "code": "R-0412",
        "name": "期末净值偏差检查"
      },
      "highlight_pos": {
        "type": "paragraph",
        "node_id": "sec3.2.p5",
        "start_offset": null,
        "end_offset": null,
        "page_number": 9
      },
      "status": "待处理",
      "handler": null,
      "handled_at": null,
      "created_at": "2026-04-28T11:00:00+08:00"
    }
  ]
}
```

| 字段 | 类型 | 说明 |
|------|------|------|
| highlight_pos.type | string | 高亮类型：`paragraph` / `table-cell` / `heading` |
| highlight_pos.node_id | string | 与正文 DOM 的 `data-node-id` 对应 |
| rule | object | 关联规则（可为 null——LLM 补充的 Issue 无关联规则） |

---

### 14.4 审核触发与进度接口

#### POST /api/reports/{id}/audit

触发审核任务（异步执行：PDF 解析 → 文本预处理 → 规则引擎 → LLM 复核）。

**Path Parameters**：

| 参数 | 类型 | 说明 |
|------|------|------|
| id | UUID | 报告 ID |

**Request Body**：

```json
{
  "force_rerun": false,
  "rule_scope": null,
  "llm_review": true
}
```

| 字段 | 类型 | 必填 | 默认 | 说明 |
|------|------|------|------|------|
| force_rerun | boolean | 否 | false | 是否强制重新审核（忽略已有结果） |
| rule_scope | string[] | 否 | null | 指定执行的规则 ID 列表；null 执行全部启用规则 |
| llm_review | boolean | 否 | true | 是否启用 LLM 复核阶段 |

**Response 202**：

```json
{
  "task_id": "990e8400-e29b-41d4-a716-446655440030",
  "report_id": "550e8400-e29b-41d4-a716-446655440000",
  "status": "pending",
  "created_at": "2026-04-28T11:30:00+08:00"
}
```

| 字段 | 类型 | 说明 |
|------|------|------|
| task_id | UUID | 任务 ID，用于轮询进度 |
| status | string | 初始状态：`pending` |

**Error 404**：`REPORT_NOT_FOUND`；**Error 409**：`AUDIT_ALREADY_RUNNING`（该报告已有审核任务在执行）

---

#### GET /api/tasks/{taskId}/progress

轮询审核任务进度。

**Path Parameters**：

| 参数 | 类型 | 说明 |
|------|------|------|
| taskId | UUID | 任务 ID（由 audit 接口返回） |

**Response 200**：

```json
{
  "task_id": "990e8400-e29b-41d4-a716-446655440030",
  "report_id": "550e8400-e29b-41d4-a716-446655440000",
  "status": "running",
  "current_stage": "llm_review",
  "stages": [
    {
      "name": "pdf_parse",
      "label": "PDF 解析",
      "status": "completed",
      "progress": 1.0,
      "started_at": "2026-04-28T11:30:01+08:00",
      "completed_at": "2026-04-28T11:30:05+08:00"
    },
    {
      "name": "preprocess",
      "label": "文本预处理",
      "status": "completed",
      "progress": 1.0,
      "started_at": "2026-04-28T11:30:05+08:00",
      "completed_at": "2026-04-28T11:30:06+08:00"
    },
    {
      "name": "rules_engine",
      "label": "规则引擎",
      "status": "completed",
      "progress": 1.0,
      "started_at": "2026-04-28T11:30:06+08:00",
      "completed_at": "2026-04-28T11:30:08+08:00"
    },
    {
      "name": "llm_review",
      "label": "LLM 复核",
      "status": "running",
      "progress": 0.6,
      "started_at": "2026-04-28T11:30:08+08:00",
      "completed_at": null
    }
  ],
  "issues_found": 7,
  "error": null,
  "created_at": "2026-04-28T11:30:01+08:00"
}
```

| 字段 | 类型 | 说明 |
|------|------|------|
| status | string | `pending` / `running` / `completed` / `failed` |
| current_stage | string | 当前执行阶段，与 stages[].name 对应 |
| stages[].progress | float | 0.0–1.0 |
| issues_found | integer | 已发现的 Issue 数量（实时更新） |
| error | string | 失败时的错误信息；成功为 null |

**任务状态机**：
```
pending → running → completed
                  → failed
```

**Error 404**：`TASK_NOT_FOUND`

---

### 14.5 审文对话接口

#### POST /api/robot/chat

审文对话（SSE 流式响应）。

**Request Body**：

```json
{
  "session_id": "aa0e8400-e29b-41d4-a716-446655440040",
  "report_id": "550e8400-e29b-41d4-a716-446655440000",
  "message": "这只基金的净值增长率为什么和同类均值偏差这么大？"
}
```

| 字段 | 类型 | 必填 | 说明 |
|------|------|------|------|
| session_id | UUID | 否 | 会话 ID；首次对话不传，由后端创建并返回 |
| report_id | UUID | 否 | 关联报告 ID（提供时自动注入报告上下文） |
| message | string | 是 | 用户消息 |

**Response 200**（SSE 流）：

```
event: session
data: {"session_id": "aa0e8400-e29b-41d4-a716-446655440040"}

event: thinking
data: {"step": 1, "label": "检索相关规则", "content": "正在查找净值偏差相关规则..."}

event: thinking
data: {"step": 2, "label": "检索历史报告", "content": "正在对比上期数据..."}

event: chunk
data: {"content": "根据规则 R-0412 的检查结果，"}

event: chunk
data: {"content": "本期净值增长率为 15.3%，"}

event: chunk
data: {"content": "同类均值为 8.7%，偏差 76%。"}

event: chunk
data: {"content": "可能原因：1) 重仓科技板块集中度高；2) 基金规模较小，弹性大。"}

event: done
data: {"session_id": "aa0e8400-e29b-41d4-a716-446655440040", "total_tokens": 342}
```

| SSE Event | 说明 |
|-----------|------|
| session | 首条事件，返回 session_id |
| thinking | 审文思维链步骤（前端渲染为步骤卡） |
| chunk | 回复文本片段（前端流式拼接） |
| done | 结束标记，附带 token 统计 |

**Error 400**：`VALIDATION_ERROR`（message 为空或超长）；**Error 404**：`REPORT_NOT_FOUND`

---

### 14.6 仪表盘接口

#### GET /api/analytics/dashboard

聚合返回 KPI + pipeline 概览。

**Query Parameters**：

| 参数 | 类型 | 默认 | 说明 |
|------|------|------|------|
| fund_id | UUID | null | 按基金筛选；null 为全局 |

**Response 200**：

```json
{
  "kpi": {
    "pending_reports": 12,
    "pending_reports_trend": -3,
    "pending_issues": 47,
    "pending_issues_trend": 8,
    "disclosure_progress": 0.65,
    "disclosure_remaining_days": 18,
    "rule_hit_rate": 0.73,
    "rule_hit_rate_trend": 0.05
  },
  "pipeline": {
    "today_batches": 5,
    "processing": 2,
    "completed": 3,
    "paused": 0,
    "nodes": [
      {
        "name": "file_read",
        "label": "文件读取",
        "progress": 1.0,
        "count": 15,
        "avg_time_ms": 1200
      },
      {
        "name": "file_sort",
        "label": "文件分拣",
        "progress": 1.0,
        "count": 15,
        "avg_time_ms": 300
      },
      {
        "name": "info_extract",
        "label": "信息提取",
        "progress": 0.8,
        "count": 12,
        "avg_time_ms": 8500
      },
      {
        "name": "robot_audit",
        "label": "审文审核",
        "progress": 0.4,
        "count": 6,
        "avg_time_ms": 15000,
        "rules_applied": 42,
        "is_current": true
      },
      {
        "name": "result_review",
        "label": "结果复核",
        "progress": 0.0,
        "count": 0,
        "avg_time_ms": null
      }
    ]
  },
  "recent_activities": [
    {
      "timestamp": "2026-05-03T14:28:00+08:00",
      "type": "audit_completed",
      "message": "华夏成长混合 2026Q1 季报审核完成",
      "report_id": "550e8400-e29b-41d4-a716-446655440000"
    }
  ]
}
```

---

#### GET /api/tasks/pipeline

批量处理流水线详细状态。

**Response 200**：

```json
{
  "active_tasks": [
    {
      "task_id": "990e8400-e29b-41d4-a716-446655440030",
      "report_id": "550e8400-e29b-41d4-a716-446655440000",
      "fund_name": "华夏成长混合",
      "report_type": "季报",
      "current_stage": "llm_review",
      "progress": 0.6,
      "started_at": "2026-04-28T11:30:01+08:00"
    }
  ],
  "completed_today": 3,
  "throughput_per_hour": 4.2,
  "throughput_data": [3.1, 2.8, 4.5, 5.2, 3.8, 4.2]
}
```

---

#### GET /api/tasks/events

SSE 实时活动推送。前端用 `EventSource` 连接，后端推送事件：

```
event: activity
data: {"type": "audit_completed", "message": "华夏成长混合 2026Q1 季报审核完成", "timestamp": "2026-05-03T14:28:00+08:00", "report_id": "..."}

event: activity
data: {"type": "issue_found", "message": "发现严重问题：期末净值偏差超阈值", "timestamp": "2026-05-03T14:29:00+08:00", "report_id": "..."}

event: heartbeat
data: {}
```

| Event Type | 说明 |
|------------|------|
| activity | 业务事件（审核完成、问题发现等） |
| heartbeat | 心跳，每 30 秒一次 |

---

### 14.7 统计报表接口

> Analytics 接口统一查询参数：`period`（`30d` / `90d` / `365d`，默认 `90d`）、`fund_type`（可选，按基金类型筛选）。

#### GET /api/analytics/summary

**Query Parameters**：

| 参数 | 类型 | 默认 | 说明 |
|------|------|------|------|
| period | string | 90d | 统计周期 |
| fund_type | string | null | 基金类型筛选 |

**Response 200**：

```json
{
  "period": "90d",
  "robot_rating": "A",
  "robot_score": 87,
  "robot_summary": "审文在过去90天表现良好，严重问题拦截率92%，人机一致率89%",
  "kpi": {
    "total_audits": 156,
    "total_audits_trend": 0.12,
    "auto_pass_rate": 0.68,
    "auto_pass_rate_trend": 0.05,
    "avg_audit_time_seconds": 185,
    "avg_audit_time_trend": -12,
    "critical_intercepted": 34,
    "critical_intercept_rate": 0.92,
    "human_agreement_rate": 0.89,
    "human_agreement_trend": 0.03,
    "saved_hours": 412,
    "equivalent_analysts": 2.3
  }
}
```

---

#### GET /api/analytics/trend

**Query Parameters**：

| 参数 | 类型 | 默认 | 说明 |
|------|------|------|------|
| period | string | 90d | 统计周期 |
| granularity | string | day | 聚合粒度：`day` / `week` / `month` |

**Response 200**：

```json
{
  "period": "90d",
  "granularity": "week",
  "data": [
    {
      "date": "2026-03-10",
      "auto_passed": 8,
      "manual_reviewed": 5
    },
    {
      "date": "2026-03-17",
      "auto_passed": 10,
      "manual_reviewed": 4
    }
  ]
}
```

---

#### GET /api/analytics/issue-distribution

**Response 200**：

```json
{
  "by_type": [
    {"type": "数值性错误", "count": 45, "percentage": 0.35},
    {"type": "文字合规", "count": 38, "percentage": 0.30},
    {"type": "格式规范", "count": 28, "percentage": 0.22},
    {"type": "跨期异常", "count": 17, "percentage": 0.13}
  ],
  "by_severity": [
    {"type": "数值性错误", "danger": 12, "warning": 25, "info": 8},
    {"type": "文字合规", "danger": 5, "warning": 20, "info": 13},
    {"type": "格式规范", "danger": 0, "warning": 10, "info": 18},
    {"type": "跨期异常", "danger": 8, "warning": 6, "info": 3}
  ]
}
```

---

#### GET /api/analytics/rule-performance

**Query Parameters**：

| 参数 | 类型 | 默认 | 说明 |
|------|------|------|------|
| top_n | integer | 10 | 返回前 N 条规则 |

**Response 200**：

```json
{
  "rules": [
    {
      "rule_id": "880e8400-e29b-41d4-a716-446655440020",
      "code": "R-0412",
      "name": "期末净值偏差检查",
      "hit_count": 23,
      "confirmed_count": 18,
      "rejected_count": 5,
      "precision": 0.78,
      "category": "数值"
    }
  ]
}
```

---

#### GET /api/analytics/robot-performance

**Response 200**：

```json
{
  "radar": {
    "dimensions": [
      {"name": "多源比对", "score": 85},
      {"name": "文档内检查", "score": 92},
      {"name": "跨期检查", "score": 78},
      {"name": "跨文档检查", "score": 65},
      {"name": "文字合规", "score": 88},
      {"name": "表述匹配", "score": 82}
    ]
  },
  "human_vs_robot": [
    {"dimension": "数值性错误", "robot_accuracy": 0.92, "human_accuracy": 0.95},
    {"dimension": "文字合规", "robot_accuracy": 0.85, "human_accuracy": 0.90},
    {"dimension": "格式规范", "robot_accuracy": 0.98, "human_accuracy": 0.97},
    {"dimension": "跨期异常", "robot_accuracy": 0.75, "human_accuracy": 0.88},
    {"dimension": "表述匹配", "robot_accuracy": 0.82, "human_accuracy": 0.91}
  ]
}
```

---

#### GET /api/analytics/cost-savings

**Response 200**：

```json
{
  "total_saved_hours": 412,
  "equivalent_cost_cny": 226600,
  "delivery_speedup": 2.8,
  "return_reduction_rate": 0.35,
  "hourly_rate_cny": 550
}
```

---

#### GET /api/analytics/growth-timeline

**Response 200**：

```json
{
  "events": [
    {
      "date": "2026-01-15",
      "type": "version",
      "title": "V1.0 上线",
      "description": "首批 10 条规则，覆盖数值检查和格式校验"
    },
    {
      "date": "2026-02-20",
      "type": "rule_learn",
      "title": "新增 5 条跨期规则",
      "description": "基于人工反馈，补充跨期数据一致性检查"
    },
    {
      "date": "2026-04-01",
      "type": "milestone",
      "title": "累计审核 100 份报告",
      "description": "自动通过率从 45% 提升至 68%"
    }
  ]
}
```

---

### 14.8 接口与前端页面映射

| 前端页面 | 依赖接口 | 加载时机 |
|---------|---------|---------|
| 仪表盘 | `GET /api/analytics/dashboard` + `GET /api/tasks/pipeline` + `GET /api/tasks/events` (SSE) | 页面加载 |
| 审核工作台 · 目录树 | `GET /api/reports/{id}` | 用户打开报告 |
| 审核工作台 · 正文 | `GET /api/reports/{id}/content` | 用户选择章节或打开报告 |
| 审核工作台 · 问题列表 | `GET /api/reports/{id}/issues` | 用户打开报告 |
| 审核工作台 · 触发审核 | `POST /api/reports/{id}/audit` + `GET /api/tasks/{taskId}/progress` | 用户点击「让审文审核」 |
| 审文对话 | `POST /api/robot/chat` (SSE) | 用户发送消息 |
| 统计报表 · KPI | `GET /api/analytics/summary` | 页面加载 |
| 统计报表 · 各图表 | `GET /api/analytics/trend` + `issue-distribution` + `rule-performance` + `robot-performance` + `cost-savings` + `growth-timeline` | 页面加载（6 个接口并行请求） |

---

## 附录：与前端原型的对应关系

### 原型元素 → 新工程位置

| 原型中的元素 | 新工程中的位置 | 备注 |
|-------------|---------------|------|
| :root CSS 变量 | frontend/src/styles/variables.css | 完整保留 |
| .robot-* 系列样式 | frontend/src/styles/components.css + 组件 scoped style | 审文配色独立维护 |
| showModal(id) / hideModal(id) | frontend/src/components/Modal.vue + stores/app.ts | 提取为通用组件 |
| selectIssue(el, id) / highlightIssue(id) | frontend/src/stores/audit.ts + AuditWorkbenchView.vue | 状态收归 Pinia |
| renderHeatmap() | frontend/src/views/AnalyticsView.vue | 保留 SVG 渲染逻辑 |
| toggleRobotChat() / sendRobotMsg() | frontend/src/components/RobotChatPanel.vue | 对话面板独立组件 |
| Mock 数据（表格、图表、对话） | frontend/public/mock/*.json | 结构化后供 API 层读取 |

### 原型页面 → 后端依赖

| 原型页面 | 后端接口依赖 | 核心数据实体 | AI 能力依赖 |
|---------|-------------|-------------|------------|
| 仪表盘 | analytics + tasks 模块 | KPI 聚合、批量处理流水线 | 审文问候语生成（低优先级） |
| 报告中心 | reports 模块 | fund, report | - |
| 审核工作台 | reports + issues + robot | report, audit_issue, audit_session | 规则引擎 + LLM 复核 + 思维链 |
| 问题中心 | issues 模块 | audit_issue | - |
| 文档库 | reports 模块 | report（版本链） | - |
| 规则与知识库 | rules 模块 | rule | pgvector 检索（V2） |
| 统计报表 | analytics 模块 | 各表聚合查询、审文绩效评级、成本测算 | 审文能力评估（V2） |
| 系统管理 | admin 模块 | users, audit_logs | - |
| 审文对话 | robot 模块 | robot_chat_message | LLM 多轮对话 + 上下文 |

---

<!-- AUTONOMOUS DECISION LOG -->
## GSTACK REVIEW REPORT

> 本审查报告由 `/autoplan` 自动生成，基于 CEO、Design、Eng 三轮审查。
> 审查时间：2026-05-13 | 分支：master | 计划文件：项目设计与开发方案.md（V3）
> 审查模式：SELECTIVE EXPANSION | 双模型：Claude subagent only（Codex unavailable）

---

## 审查结论摘要

**核心判定：本计划文件已严重过时，与代码库实际状态脱节。**

当前代码已完成远超原 10 周计划阶段三的工作量（14 个后端路由、4 轮 Alembic 迁移、完整 5 阶段审核 Pipeline、Redis、双模型 LLM、Word/PDF 双格式解析、文件夹扫描、RBAC、限流、审计中间件等）。但计划仍按「第 1 周搭骨架、Mock API、数据库建表」的初建路线图编写。

**建议：立即将本计划从「10 周初建路线图」更新为「当前状态评估 + 未来 6 个月产品/技术路线图」。**

---

## Phase 1: CEO Review — 战略与范围

### CEO 共识表（单模型审查）

| 维度 | Claude subagent | 共识 |
|------|-----------------|------|
| 1. Premises valid? | 部分已失效（LLM 角色、单体假设） | ⚠️ 需更新 |
| 2. Right problem to solve? | 正确但过于狭窄，可 10x 扩展 | ⚠️ 需扩展 |
| 3. Scope calibration correct? | **不正确** — 计划描述的是已完成的过去 | 🔴 严重脱节 |
| 4. Alternatives sufficiently explored? | 否 — 缺失上游系统集成、竞品分析 | 🔴 不足 |
| 5. Competitive/market risks covered? | 否 — 壁垒不清晰，通用 AI 平台威胁 | 🔴 未覆盖 |
| 6. 6-month trajectory sound? | 否 — 按此执行将浪费资源在已完成事项上 | 🔴 危险 |

### 关键发现

**🔴 Critical: 计划与代码严重脱节**
- 计划的「第一周执行清单」要求搭建 Vite 骨架、Mock API、数据库建表，但代码库中这些早已完成。
- 风险：新成员按此计划执行会直接做重复工作。
- 决策：立即废弃 10 周路线图，基于当前代码状态重写。

**🔴 Critical: 问题定义过于狭窄 — "审核工具" vs "披露智能体"**
- 当前定位是「辅助人工审核的 B 端工具」，天花板极低。
- 10x 重新框架：自动生成修订建议、对接托管行/TA 系统、一键生成监管报送底稿、跨基金公司知识网络。

**🔴 Critical: LLM 角色假设已被证伪**
- 计划主张「规则引擎为主，LLM 只做复核」。
- 实际代码：`extraction.py`（LLM 5 任务提取）、`text_auditor.py`（LLM 5 维度文字审核）、双模型架构。
- 决策：重写 AI 策略章节，诚实记录 LLM 已从复核演进为提取+审核双主力。

**🔴 Critical: 竞争壁垒不清晰**
- PDF 解析（pdfplumber 开源）、LLM 审核（调用 API）、规则引擎（公开准则）均非壁垒。
- 潜在竞争者：阿里云/腾讯云文档智能、恒生电子/金证股份（已占据基金核心系统）。
- 需定义不可复制壁垒：数据壁垒、规则壁垒、集成壁垒、品牌壁垒。

**🟠 High: 未对接上游业务系统**
- 所有数据流起止于「用户上传 PDF/Word」，未与估值系统、TA 系统、信息披露平台集成。
- 6 个月后悔：系统沦为「又一个独立工具」，最大错误来源（系统间数据不一致）未被解决。

**🟠 High: 前端 AuditWorkbenchView.vue 已成 1760 行单体**
- 计划建议「不要急着拆原子级子组件」，但代码已远超此建议。
- 需将前端解耦列为当前最高优先级技术债。

---

## Phase 2: Design Review — UI/UX

### Design 共识表（单模型审查）

| 维度 | Claude subagent | 共识 |
|------|-----------------|------|
| 1. Information hierarchy serves user? | Dashboard 过载、三栏权重失衡 | 🔴 需重构 |
| 2. Missing states specified? | **加载/空/错误/部分成功全面缺失** | 🔴 关键缺口 |
| 3. User journey emotional arc? | 等待期阻塞、双向联动认知负担 | 🟠 需优化 |
| 4. Specific UI or generic patterns? | 大量通用模式代替具体规格 | 🟠 需补全 |
| 5. Ambiguous decisions for implementer? | 布局参数三文档不一致、4-Tab 扩展性陷阱 | 🔴 高 |

### 关键发现

**🔴 Critical: 加载/空/错误状态全面缺失**
- 除了一句「前端进入进度状态」外，无任何加载态视觉规范。
- 空状态（无 Issue、解析失败、搜索无结果、无权限）全部未设计。
- 错误/失败状态的视觉层级（Toast / 横幅 / 模态框）未定义。
- 部分成功状态（Pipeline 前 3 阶段成功但 LLM 复核超时）未定义。
- **决策：必须补全加载与空状态设计，这是用户对系统稳定性感知的第一触点。**

**🔴 High: 布局参数在三份文档中不一致**
- 计划 5.1：左侧 240px，右侧 360px
- AGENTS.md：左侧 220px，右侧 380px
- 原型 HTML：左侧 280px，右侧 380px
- 决策：制定单一 design token 源文件，禁止硬编码数值。

**🔴 High: Dashboard 信息密度过载**
- 首屏平铺 10+ 信息块，robot-hero 独占 120px+，但审核员第一目标是「处理待办」。
- 决策：引入信息优先级分层，首屏仅保留 KPI + 待办任务。

**🔴 High: 审核工作台三栏权重失衡**
- 右侧 380px 塞入 4 个 Tab，比对/跨期表格严重拥挤。
- 决策：「比对/跨期」改为抽屉式侧滑面板（600-800px）。

**🟠 High: 用户等待期被阻塞**
- 触发审核后 30 秒+ 仅显示轮询进度，用户无法并行浏览。
- 决策：审核触发后不锁定页面，通过全局状态胶囊 + 非阻断 Toast 通知完成。

**🟠 Medium: 双向联动认知负担**
- 正文滚动 → IntersectionObserver 反推右侧卡片，导致滚动过程中卡片频繁跳动。
- 决策：反向高亮仅在用户停止滚动 800ms 后触发，或改为仅更新目录树章节指示器。

---

## Phase 3: Eng Review — 工程与架构

### Eng 共识表（单模型审查）

| 维度 | Claude subagent | 共识 |
|------|-----------------|------|
| 1. Architecture sound? | 同步阻塞事件循环、上帝对象、路由层承载业务 | 🔴 有致命缺陷 |
| 2. Test coverage sufficient? | **零自动化测试** | 🔴 完全缺失 |
| 3. Performance risks addressed? | 同步阻塞、content_html 一次性加载、N 次 LLM 调用 | 🔴 未解决 |
| 4. Security threats covered? | 限流器多 Worker 失效、上传路径不一致、状态机无校验 | 🔴 有漏洞 |
| 5. Error paths handled? | LLM 未配置静默跳过、SSE 非真长连接、乐观锁缺陷 | 🟠 有缺口 |
| 6. Deployment risk manageable? | 零 CI/CD、零测试、单体文件过大 | 🔴 高风险 |

### 关键发现

**🔴 Critical: `_run_audit_pipeline` 同步阻塞事件循环**
- Pipeline 在 async 函数中串行执行 5 个阶段，`run_rules`（1742 行同步代码）、`run_db_validation` 均未包裹 `asyncio.to_thread()`。
- 后果：单份报告审核期间，整个 FastAPI 进程对其他请求无响应。10x 负载 = 完全不可用。
- **决策：立即将整个 Pipeline 提交到线程池，或引入 Celery/arq。**

**🔴 Critical: 零自动化测试**
- 无 pytest、无 Vitest、无 Playwright、无 CI/CD。
- 后果：2am Friday 的改动没有任何安全网。
- **决策：立即引入 pytest + TestClient 覆盖核心 API；为规则引擎写独立测试。**

**🔴 Critical: `rules_engine.py` 1742 行 — 上帝对象**
- 单文件 1742 行，无法有效测试、Code Review 或多人协作。
- **决策：按规则类别拆分为子模块，引入规则注册表 + 插件化加载。**

**🔴 Critical: `file_safety.py` 与 `config.py` 上传路径不一致**
- `file_safety.py` 校验 `./uploads`，实际保存到 `/tmp/audit-uploads`。
- 后果：路径校验可能失败，或存在路径穿越风险。
- **决策：统一使用 `settings.UPLOAD_DIR`。**

**🔴 Critical: 内存级限流器多 Worker 下完全失效**
- `SlidingWindowRateLimiter` 基于内存 `defaultdict`，多实例部署时每个 Worker 独立计数。
- 后果：攻击者可用 2x、4x 速率绕过限流。
- **决策：将限流后端切换到 Redis。**

**🔴 High: `reports.py` 1098 行 — 路由承载业务核心逻辑**
- 路由层包含完整 Pipeline、文件解析、HTML 生成、Issue 入库。
- 后果：违反分层原则，无法单元测试。
- **决策：将 Pipeline 下沉到 `services/pipeline.py`。**

**🔴 High: Issue 状态机无校验**
- 代码中任意合法角色可直接跳到任意状态，「待处理→已关闭」无拦截。
- **决策：实现状态机校验函数，拒绝非法流转。**

**🟠 Medium: `tasks.py` SSE `/events` 不是真正的 SSE 推送**
- 发送一次心跳 + 活跃任务数后就关闭连接。
- 决策：改为长连接循环推送，或移除 SSE 仅保留轮询。

**🟠 Medium: `content_html` 一次性加载整份报告**
- 年报 100+ 页可能达数 MB，前端渲染卡顿。
- 决策：按章节分页加载或虚拟滚动。

---

## Cross-Phase Themes

**Theme 1: 计划与现实的严重脱节** — CEO 和 Eng 均独立发现。计划描述的是项目初期的「10 周初建路线图」，但代码已完成远超阶段三。这是最高置信度的跨阶段信号。

**Theme 2: 前端 AuditWorkbenchView.vue 技术债** — CEO（战略层面：影响多人协作）和 Design（UX 层面：1760 行导致加载/空/错误状态难以统一）、Eng（工程层面：无法测试）均涉及。

**Theme 3: 系统「能跑但不敢上生产」** — Design（状态缺失导致用户感知不稳定）和 Eng（零测试 + 同步阻塞 + 安全漏洞）共同指向。

---

## Decision Audit Trail

| # | Phase | Decision | Classification | Principle | Rationale | Rejected |
|---|-------|----------|----------------|-----------|-----------|----------|
| 1 | CEO | 废弃 10 周路线图，重写为 6 个月路线图 | User Challenge | P6 (action) | 计划描述的是已完成的过去 | 原 10 周 3 阶段结构 |
| 2 | CEO | 将产品愿景从「审核工具」升级为「披露智能体」 | Taste | P1 (completeness) | 天花板更高，10x 潜力 | 保持现有狭窄定位 |
| 3 | CEO | 重写 AI 策略章节，承认 LLM 已从复核变为主力 | Mechanical | P5 (explicit) | 代码已证伪原假设 | 维持「LLM 只做复核」 |
| 4 | CEO | 将对接上游业务系统（估值/TA）列为 P1 | Taste | P2 (boil lakes) | 在 blast radius 内，<1d effort | 维持纯 PDF 上传模式 |
| 5 | CEO | 将 AuditWorkbenchView 拆分列为 P0 技术债 | Mechanical | P2 (boil lakes) | 1760 行已阻碍协作 | 维持「不要急着拆」 |
| 6 | Design | 补全加载/空/错误状态设计 | Mechanical | P1 (completeness) | 直接影响用户感知 | 维持现状 |
| 7 | Design | 统一布局参数为单一 design token 源 | Mechanical | P5 (explicit) | 三文档不一致是设计债务 | 维持各文档独立 |
| 8 | Design | Dashboard 首屏仅保留 KPI + 待办 | Taste | P5 (explicit) | 减少认知负荷 | 维持 10+ 信息块平铺 |
| 9 | Design | 比对/跨期改为抽屉式侧滑面板 | Taste | P3 (pragmatic) | 表格在 380px 内不可读 | 维持 4-Tab 固定宽度 |
| 10 | Eng | 将 Pipeline 包裹进 `asyncio.to_thread()` | Mechanical | P1 (completeness) | 阻塞事件循环是致命缺陷 | 维持 async 中同步执行 |
| 11 | Eng | 引入 pytest + 核心 API 集成测试 | Mechanical | P1 (completeness) | 零测试无法上生产 | 维持无测试 |
| 12 | Eng | 拆分 `rules_engine.py` 为子模块 | Taste | P5 (explicit) | 1742 行无法维护 | 维持单文件 |
| 13 | Eng | 将限流后端切换到 Redis | Mechanical | P1 (completeness) | 多 Worker 下完全失效 | 维持内存级限流 |
| 14 | Eng | 统一 `file_safety.py` 使用 `settings.UPLOAD_DIR` | Mechanical | P5 (explicit) | 路径不一致是安全漏洞 | 维持硬编码路径 |

---

## NOT in Scope (自动延期)

以下事项在当前审查中确认不纳入 immediate scope，建议写入 TODOS.md：

| 项目 | 延期原因 | 建议触发条件 |
|------|---------|-------------|
| SaaS 化/多租户 | 需要商务验证，非技术问题 | 完成 3-5 家目标客户调研后 |
| 私有化 LLM 部署 | 成本/性能对比未做，公有云 API 当前可用 | 数据不出内网成为硬性合规要求时 |
| 移动端适配 | B 端 99% 桌面端，ROI 低 | 管理层明确需要在平板查看报表时 |
| 实时协作编辑 | 多用户同时编辑场景极少 | 需要类似 Google Docs 的协同审核时 |
| Kubernetes/MinIO/ELK | 当前 <100 用户，单机足够 | 用户量 >500 或部署多实例时 |

---

## Deferred to TODOS.md

- [ ] 评估对接恒生估值系统/TA 系统的可行性（技术可行性报告）
- [ ] 补充竞品分析（通用 AI 平台 vs 金融 IT 供应商，1 页竞争格局）
- [ ] 制定 LLM 私有化部署路线图（部署方案 + 成本对比）
- [ ] 设计 2 周用户试点方案（收集人机一致率数据）
- [ ] 制定性能基准测试要求（QPS、并发任务数、解析耗时上限）

---

## 审查完成状态

- CEO Review: ✅ 完成（1 个 User Challenge, 4 个 Taste Decisions）
- Design Review: ✅ 完成（5 个 Taste Decisions）
- Eng Review: ✅ 完成（8 个 Taste Decisions）
- DX Review: ⏭️ 跳过（无 developer-facing scope）

**总体判定：计划需要重大修订后才能作为有效执行依据。**

---

## 附录：状态设计规格（V1）

> 本规格由 `/autoplan` Design Review 驱动生成，补全审核工作台、Dashboard、对话面板等核心区域的加载/空/错误/部分成功状态设计。
> 设计原则：基于现有 CSS 变量系统，延续 Emoji 图标风格，零外部依赖。

---

### 1. 状态体系总览

系统定义四种状态类别，每类有明确的使用场景和视觉层级：

```
状态体系
├── 加载态（Loading）     → 骨架屏优先，Spinner 兜底
├── 空状态（Empty）       → 插图 + 文案 + 行动按钮
├── 错误态（Error）       → 三层体系：Toast → 横幅 → 模态框
└── 部分成功（Partial）   → 复合状态指示器（进度条 + 警告徽章）
```

---

### 2. 加载态（Loading）

#### 2.1 设计原则

- **骨架屏（Skeleton）优先于 Spinner**：骨架屏能展示最终布局结构，减少布局跳动（Layout Shift），用户感知加载时间缩短 30%+
- **Spinner 仅用于无法预判布局的场景**：如按钮内加载、小面积操作反馈
- **严禁整页白屏**：任何区域加载时必须保留该区域的外壳结构

#### 2.2 骨架屏组件规格

**基础骨架条（`.skeleton-bar`）**

```css
.skeleton-bar {
  background: linear-gradient(90deg, var(--border) 25%, #F1F5F9 50%, var(--border) 75%);
  background-size: 200% 100%;
  animation: shimmer 1.5s infinite;
  border-radius: var(--radius-sm);
}

@keyframes shimmer {
  0% { background-position: 200% 0; }
  100% { background-position: -200% 0; }
}
```

**变体尺寸**

| 类名 | 高度 | 用途 |
|------|------|------|
| `.skeleton-bar-sm` | 16px | 单行文本、按钮 |
| `.skeleton-bar-md` | 24px | 标题、卡片标题区 |
| `.skeleton-bar-lg` | 120px | 图表区域、正文占位 |
| `.skeleton-circle` | 40×40px | 头像、图标占位 |

**脉冲动画版（用于已知内容类型的区域）**

```css
.skeleton-pulse {
  background: var(--border);
  animation: pulse 2s cubic-bezier(0.4, 0, 0.6, 1) infinite;
  border-radius: var(--radius-md);
}

@keyframes pulse {
  0%, 100% { opacity: 1; }
  50% { opacity: 0.5; }
}
```

#### 2.3 各区域骨架屏设计

**A. 审核工作台 — 全局页面加载**

当用户首次打开 `/audit/:reportId` 时，三栏同时进入骨架态：

```
┌─────────────────┬──────────────────────────┬─────────────────┐
│ 左侧目录树骨架    │   中间正文区骨架          │  右侧面板骨架    │
│ ┌─────────────┐ │  ┌────────────────────┐  │ ┌─────────────┐ │
│ │ ▨▨▨▨▨▨▨▨▨   │ │  │ ▨▨▨▨▨▨▨▨▨▨▨▨▨▨▨▨  │  │ │ ▨▨▨▨▨▨▨▨▨   │ │
│ │ ▨▨▨▨▨▨      │ │  │ ▨▨▨▨▨▨▨▨▨▨▨▨      │  │ │ ▨▨▨▨▨▨▨▨    │ │
│ │ ▨▨▨▨▨▨▨▨    │ │  │ ▨▨▨▨▨▨▨▨▨▨▨▨▨▨    │  │ │ ▨▨▨▨▨▨      │ │
│ │ ▨▨▨▨        │ │  │ ▨▨▨▨▨▨▨▨▨▨▨▨▨▨▨▨  │  │ │ ▨▨▨▨▨▨▨▨▨▨  │ │
│ └─────────────┘ │  │ ▨▨▨▨▨▨▨▨▨▨        │  │ │ ▨▨▨▨▨▨      │ │
│                 │  └────────────────────┘  │ └─────────────┘ │
└─────────────────┴──────────────────────────┴─────────────────┘
```

- 左侧：3-5 条 `.skeleton-bar-md`，模拟章节标题
- 中间：1 条 `.skeleton-bar-lg`（报告标题区）+ 8-10 条 `.skeleton-bar-sm`（正文段落）
- 右侧：2-3 条 `.skeleton-bar-md`（Tab 标题）+ 3 条 `.skeleton-bar-lg`（Issue 卡片占位）

**实现要点**：骨架屏使用与最终布局完全相同的 Flex 结构和尺寸，加载完成后骨架条直接替换为真实内容，无布局跳动。

**B. 审核工作台 — 正文区局部加载**

用户切换章节时，仅中间正文区进入骨架态，左右两侧保持已有内容：

```
左侧目录树（保持）    中间正文区（骨架态）         右侧面板（保持）
┌─────────────┐      ┌────────────────────┐      ┌─────────────┐
│ 📄 重要提示   │      │ ▨▨▨▨▨▨▨▨▨▨▨▨▨▨▨▨  │      │ ⚠️ 问题 (12)  │
│ ▸ 投资组合   │      │ ▨▨▨▨▨▨▨▨▨▨▨▨      │      │ [卡片保持]    │
│ ▸ 财务指标   │      │ ▨▨▨▨▨▨▨▨▨▨▨▨▨▨    │      │ [卡片保持]    │
└─────────────┘      └────────────────────┘      └─────────────┘
```

- 使用 `.skeleton-pulse` 而非 shimmer（局部加载不需要强运动感）
- 骨架区域上方显示细条提示：`📄 正在加载「投资组合报告」…`

**C. 审核工作台 — Issue 列表加载**

右侧 Issue 面板切换 Tab 或筛选时：

```
┌─────────────────┐
│ 问题  ⚠️ 比对  🔍 │  ← Tab 保持
├─────────────────┤
│ ▨▨▨▨▨▨▨▨▨▨▨▨▨▨  │  ← .skeleton-bar-lg × 3
│ ▨▨▨▨▨▨▨▨▨▨▨▨▨▨  │
│ ▨▨▨▨▨▨▨▨▨▨▨▨▨▨  │
└─────────────────┘
```

- 保留顶部统计数字区（显示「加载中…」替代具体数字）
- 列表区显示 3 条 Issue 卡片骨架，每条包含：圆形严重度占位 + 标题条 + 描述条 × 2

**D. Dashboard — KPI 卡片加载**

```
┌─────────┐ ┌─────────┐ ┌─────────┐ ┌─────────┐
│ ▨▨▨▨▨▨  │ │ ▨▨▨▨▨▨  │ │ ▨▨▨▨▨▨  │ │ ▨▨▨▨▨▨  │  ← .skeleton-bar-md
│ ▨▨▨▨▨▨  │ │ ▨▨▨▨▨▨  │ │ ▨▨▨▨▨▨  │ │ ▨▨▨▨▨▨  │
│ ▨▨▨▨    │ │ ▨▨▨▨    │ │ ▨▨▨▨    │ │ ▨▨▨▨    │  ← .skeleton-bar-sm
└─────────┘ └─────────┘ └─────────┘ └─────────┘
```

**E. 审文对话面板 — 消息加载**

对话历史加载时：

```
┌─────────────────────────────┐
│ ▨▨▨▨▨▨▨▨▨▨▨▨▨▨▨▨▨▨▨▨▨▨▨▨  │  ← 用户消息骨架（右对齐）
│      ▨▨▨▨▨▨▨▨▨▨▨▨▨▨▨▨      │  ← AI 回复骨架（左对齐）
│      ▨▨▨▨▨▨▨▨▨▨▨▨▨▨▨▨▨▨    │
└─────────────────────────────┘
```

**F. AI 审核进行中 — 全局进度状态**

审核触发后，不锁定页面，但以下元素进入进度态：

1. **Header 审文状态胶囊**：
   ```
   🤖 审文 · 分析中… [████░░░░░░] 35%
   ```
   - 胶囊背景色变为 `--robot-light`
   - 内部显示微型进度条（高度 3px，底部边框）
   - 点击胶囊可展开 Pipeline 步骤详情浮层

2. **右侧 Issue 面板**：
   - 顶部显示进度条：`.pipeline-progress-bar`（高度 4px，圆角全满）
   - 当前执行步骤名称高亮显示：「🔍 信息提取中…」
   - 旧 Issue 不清空，而是每个卡片进入「复核中」淡灰态（opacity: 0.5）

3. **正文区审文结论横幅**：
   - 默认收起为 32px 色带，显示当前步骤图标 + 文字
   - 色带颜色随步骤变化：PDF 解析(蓝) → 规则引擎(紫) → LLM 复核(靛) → 完成(绿)

#### 2.4 Spinner 规格

**标准 Spinner（`.spinner`）**

```css
.spinner {
  width: 20px;
  height: 20px;
  border: 2px solid var(--border);
  border-top-color: var(--primary);
  border-radius: 50%;
  animation: spin 0.8s linear infinite;
}
```

**使用场景**：
- 按钮内操作：提交表单、确认 Issue 时，按钮内显示 Spinner + 操作文案（如「确认中…」）
- 小面积刷新：目录树节点展开、搜索建议加载
- 不允许：整页加载、大面积内容替换（这些场景必须用骨架屏）

**按钮加载态示例**：

```html
<button class="btn btn-primary" :disabled="isSubmitting">
  <span v-if="isSubmitting" class="spinner spinner-inline"></span>
  {{ isSubmitting ? '确认中…' : '确认问题' }}
</button>
```

```css
.spinner-inline {
  width: 14px;
  height: 14px;
  display: inline-block;
  vertical-align: middle;
  margin-right: 6px;
  border-width: 2px;
}
```

---

### 3. 空状态（Empty State）

#### 3.1 设计原则

- **每个核心列表区域必须有空状态**：不允许空白或仅显示「暂无数据」
- **三要素原则**：插图/图标 + 说明文案 + 行动按钮（CTA）
- **根据上下文调整语气**：用户主动操作导致的空结果（如筛选）用「中性/帮助」语气；系统异常导致的空用「歉意/引导」语气

#### 3.2 空状态组件规格

**基础结构（`.empty-state`）**

```css
.empty-state {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  padding: 48px 24px;
  text-align: center;
  color: var(--text-sub);
}

.empty-state-icon {
  font-size: 48px;
  margin-bottom: 16px;
  opacity: 0.6;
}

.empty-state-title {
  font-size: 15px;
  font-weight: 600;
  color: var(--text-main);
  margin-bottom: 8px;
}

.empty-state-desc {
  font-size: 13px;
  line-height: 1.6;
  margin-bottom: 20px;
  max-width: 280px;
}

.empty-state-action {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 8px 16px;
  border-radius: var(--radius-md);
  background: var(--primary);
  color: white;
  font-size: 13px;
  cursor: pointer;
  border: none;
  transition: var(--transition-fast);
}

.empty-state-action:hover {
  background: var(--primary-light);
}
```

#### 3.3 各区域空状态设计

**A. 审核工作台 — 报告无 Issue**

```
┌─────────────────────────┐
│                         │
│        🎉               │  ← .empty-state-icon
│                         │
│   本报告暂未发现问题       │  ← .empty-state-title
│   所有指标和文字表述均      │  ← .empty-state-desc
│   通过规则引擎和审文审核    │
│                         │
│   [🔄 重新审核]          │  ← .empty-state-action
│                         │
└─────────────────────────┘
```

- **图标**：🎉（ celebratory，让用户感到成就感）
- **文案**：「本报告暂未发现问题」「所有指标和文字表述均通过规则引擎和审文审核」
- **CTA**：「🔄 重新审核」按钮（触发 force_rerun）

**B. 审核工作台 — 文档树解析失败/无章节**

```
┌─────────────────────────┐
│         📄❓             │
│                         │
│   无法识别报告章节结构      │
│   该文件可能加密、损坏      │
│   或格式不符合标准模板      │
│                         │
│   [📤 重新上传]          │
│                         │
└─────────────────────────┘
```

- **图标**：📄❓（文件 + 疑问）
- **文案**：「无法识别报告章节结构」「该文件可能加密、损坏或格式不符合标准模板」
- **CTA**：「📤 重新上传」按钮

**C. 审核工作台 — 搜索无结果**

```
┌─────────────────────────┐
│         🔍❌             │
│                         │
│   未找到匹配内容           │
│   当前筛选条件下无 Issue   │
│   符合要求                │
│                         │
│   [🗑️ 清除筛选]          │
│                         │
└─────────────────────────┘
```

- **图标**：🔍❌（搜索 + 否定）
- **文案**：「未找到匹配内容」「当前筛选条件下无 Issue 符合要求」
- **CTA**：「🗑️ 清除筛选」按钮（重置所有筛选条件）

**D. 审核工作台 — 无权限访问**

```
┌─────────────────────────┐
│         🔒              │
│                         │
│   无权访问此报告          │
│   你需要「合规岗」或       │
│   「系统管理员」角色       │
│                         │
│   [🏠 返回首页]          │
│                         │
└─────────────────────────┘
```

- **图标**：🔒
- **文案**：「无权访问此报告」「你需要「合规岗」或「系统管理员」角色」
- **CTA**：「🏠 返回首页」按钮

**E. Dashboard — 待办任务为空**

```
┌─────────────────────────┐
│         📭              │
│                         │
│   暂无待办任务            │
│   所有报告均已处理完毕      │
│   享受片刻宁静吧 🍵       │
│                         │
│   [📊 查看统计报表]       │
│                         │
└─────────────────────────┘
```

- **图标**：📭（空邮箱，隐喻「无待办」）
- **文案**：「暂无待办任务」「所有报告均已处理完毕」「享受片刻宁静吧 🍵」
- **CTA**：「📊 查看统计报表」按钮（引导用户探索其他功能）

**F. 文档库 — 版本链为空**

```
┌─────────────────────────┐
│         📑              │
│                         │
│   暂无历史版本            │
│   该报告尚未产生修改记录    │
│                         │
│   [➕ 上传新版本]         │
│                         │
└─────────────────────────┘
```

**G. 问题中心 — 筛选结果为空**

```
┌─────────────────────────┐
│         🏷️❌            │
│                         │
│   当前筛选无匹配问题       │
│   试试调整严重度或状态筛选  │
│                         │
│   [🗑️ 清除筛选]          │
│                         │
└─────────────────────────┘
```

---

### 4. 错误态（Error State）

#### 4.1 三层错误体系

根据错误的严重程度和影响范围，使用不同的视觉层级：

| 层级 | 组件 | 使用场景 | 阻断性 | 自动消失 |
|------|------|---------|--------|---------|
| L1 轻量 | Toast 通知 | 操作失败、表单校验错误、网络瞬断 | ❌ 不阻断 | ✅ 3-5 秒 |
| L2 中等 | 内联横幅 | 区域加载失败、功能暂时不可用、需要用户决策 | ❌ 不阻断 | ❌ 需手动关闭 |
| L3 严重 | 模态对话框 | 系统级错误、数据一致性破坏、安全告警 | ✅ 阻断操作 | ❌ 需显式操作 |

#### 4.2 L1 — Toast 通知（已存在，需扩展使用场景）

现有 `ToastNotify.vue` 已支持 success/error/warning/info 四种类型。扩展使用规范：

**Error Toast（红色，5 秒）**
- 场景：提交失败、下载失败、网络请求超时、表单校验错误
- 文案格式：`{操作}失败：{具体原因}`（如「提交复核失败：网络连接超时」）
- 避免：「出错了」「操作失败」等无信息量的文案

**Warning Toast（橙色，4 秒）**
- 场景：部分成功（如导出 10 条中有 2 条失败）、非致命异常（如 LLM 响应较慢）
- 文案格式：`{操作}部分完成：{异常情况}`（如「导出部分完成：2 条记录因权限限制被跳过」）

**Info Toast（蓝色，3 秒）**
- 场景：操作确认（如「审核已触发，预计 30 秒完成」）、状态变更通知

**Success Toast（绿色，3 秒）**
- 场景：操作成功（如「问题已确认」「密码修改成功」）

#### 4.3 L2 — 内联错误横幅（新增组件）

**组件结构（`.error-banner`）**

```css
.error-banner {
  display: flex;
  align-items: flex-start;
  gap: 10px;
  padding: 12px 16px;
  border-radius: var(--radius-md);
  background: #FEF2F2;
  border: 1px solid #FECACA;
  margin: 12px 0;
}

.error-banner-icon {
  font-size: 18px;
  flex-shrink: 0;
}

.error-banner-content {
  flex: 1;
  min-width: 0;
}

.error-banner-title {
  font-size: 13px;
  font-weight: 600;
  color: #991B1B;
  margin-bottom: 4px;
}

.error-banner-desc {
  font-size: 12px;
  color: #B91C1C;
  line-height: 1.5;
}

.error-banner-action {
  font-size: 12px;
  color: var(--primary);
  text-decoration: none;
  cursor: pointer;
  margin-top: 6px;
  display: inline-flex;
  align-items: center;
  gap: 4px;
}

.error-banner-action:hover {
  text-decoration: underline;
}

.error-banner-close {
  font-size: 14px;
  color: #991B1B;
  opacity: 0.5;
  cursor: pointer;
  flex-shrink: 0;
  padding: 2px;
}

.error-banner-close:hover {
  opacity: 1;
}
```

**变体 — 警告横幅（`.warning-banner`）**

```css
.warning-banner {
  background: #FFF7ED;
  border-color: #FED7AA;
}
.warning-banner-title { color: #9A3412; }
.warning-banner-desc { color: #C2410C; }
```

**各区域使用场景**

**A. 审核工作台 — 正文加载失败**

```
┌─────────────────────────────────────────────┐
│ ⚠️ 正文加载失败                              │
│ 网络连接超时，无法获取「投资组合报告」内容      │
│ [🔄 重试加载]                                │
└─────────────────────────────────────────────┘
```

- 显示位置：正文区顶部（替换骨架屏）
- 操作：重试按钮触发重新加载
- 自动重试：失败后静默重试 1 次，若仍失败则显示横幅

**B. 审核工作台 — 审核任务失败**

```
┌─────────────────────────────────────────────┐
│ ❌ 审核任务失败                              │
│ PDF 解析异常：文件可能已损坏或加密              │
│ [📋 查看详细日志]  [📤 重新上传]              │
└─────────────────────────────────────────────┘
```

- 显示位置：右侧 Issue 面板顶部
- 同时更新 Header 状态胶囊为红色错误态

**C. 审核工作台 — 乐观更新提交失败**

```
┌─────────────────────────────────────────────┐
│ ⚠️ 状态更新失败                              │
│ 网络异常，你的操作未保存。已自动恢复为原状态。  │
│ [🔄 重新提交]                                │
└─────────────────────────────────────────────┘
```

- 显示位置：对应的 Issue 卡片内部（内联显示，不推开其他内容）
- 视觉：卡片边框闪红 300ms（`border-color: var(--danger)` → 恢复正常）
- 数据：自动回滚到操作前状态，数字恢复带动画

**D. Dashboard — Pipeline 节点失败**

```
┌─────────────────────────────────────────────┐
│ ⚠️ 批量处理部分失败                          │
│ 3 份报告在「审文审核」阶段失败，已跳过处理      │
│ [📋 查看失败详情]  [▶️ 继续处理剩余]          │
└─────────────────────────────────────────────┘
```

#### 4.4 L3 — 模态错误对话框（新增组件）

**使用场景**：系统级错误、数据一致性破坏、需要用户明确决策的场景。

**组件结构（`.error-modal`）**

基于现有 `Modal.vue` 组件扩展：

```html
<Modal :visible="showErrorModal" :closable="false">
  <div class="error-modal-body">
    <div class="error-modal-icon">🚨</div>
    <h3 class="error-modal-title">系统异常</h3>
    <p class="error-modal-desc">{{ errorMessage }}</p>
    <div class="error-modal-actions">
      <button class="btn btn-primary" @click="handleRetry">🔄 重试</button>
      <button class="btn btn-secondary" @click="handleCancel">🏠 返回首页</button>
    </div>
  </div>
</Modal>
```

```css
.error-modal-body {
  text-align: center;
  padding: 32px 24px;
}

.error-modal-icon {
  font-size: 48px;
  margin-bottom: 16px;
}

.error-modal-title {
  font-size: 16px;
  font-weight: 600;
  color: var(--text-main);
  margin-bottom: 8px;
}

.error-modal-desc {
  font-size: 13px;
  color: var(--text-sub);
  line-height: 1.6;
  margin-bottom: 24px;
}

.error-modal-actions {
  display: flex;
  gap: 12px;
  justify-content: center;
}
```

**使用场景清单**

| 场景 | 图标 | 标题 | 描述 | 按钮 |
|------|------|------|------|------|
| 数据库连接失败 | 🚨 | 系统异常 | 无法连接数据库，请稍后重试或联系管理员 | 重试 / 返回首页 |
| 审核 Pipeline 整体崩溃 | 🚨 | 审核服务异常 | 审文遇到不可恢复的错误，已终止当前任务 | 查看日志 / 返回报告中心 |
| 文件病毒扫描阳性 | 🦠 | 安全警告 | 上传的文件被安全系统标记为风险，已隔离处理 | 了解详情 / 取消 |
| 并发编辑冲突 | ⚔️ | 编辑冲突 | 该报告已被其他用户修改，你的操作可能基于过期数据 | 强制保存 / 刷新页面 |

---

### 5. 部分成功状态（Partial Success）

#### 5.1 使用场景

审核 Pipeline 的 5 个阶段中，可能出现前几个阶段成功但后续阶段失败/跳过的情况：

```
PDF 解析 ✅ → 文本预处理 ✅ → 规则引擎 ✅ → LLM 复核 ⚠️(超时) → Issue 归并 ✅
```

此时系统不能简单显示「成功」或「失败」，需要表达「已完成基础检查，但 AI 复核未完全执行」的复合状态。

#### 5.2 复合进度条设计

**组件结构（`.pipeline-progress-composite`）**

```css
.pipeline-progress-composite {
  display: flex;
  gap: 2px;
  height: 4px;
  border-radius: var(--radius-full);
  overflow: hidden;
  margin: 8px 0;
}

.pipeline-progress-segment {
  flex: 1;
  height: 100%;
  transition: background-color 0.3s ease;
}

.pipeline-progress-segment.completed { background: var(--success); }
.pipeline-progress-segment.running { background: var(--primary); animation: pulse 1.5s infinite; }
.pipeline-progress-segment.warning { background: var(--warning); }
.pipeline-progress-segment.failed { background: var(--danger); }
.pipeline-progress-segment.pending { background: var(--border); }
```

**视觉示例**

```
PDF解析  预处理  规则引擎  LLM复核  结果归并
  [绿]    [绿]     [绿]     [橙]      [绿]
   ✅       ✅       ✅      ⚠️超时     ✅
```

**右侧 Issue 面板表达**

```
┌─────────────────────────────────────────┐
│ 审文审核结论                              │
│ ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━ │
│                                         │
│  ✅ PDF 解析完成                          │
│  ✅ 文本预处理完成                        │
│  ✅ 规则引擎完成（检出 7 个问题）          │
│  ⚠️ LLM 复核超时（已跳过）                │
│  ✅ Issue 归并完成                        │
│                                         │
│  [🔄 仅重试 LLM 复核]                     │
│                                         │
└─────────────────────────────────────────┘
```

- 已完成的步骤用 ✅ 绿色标记
- 超时/跳过的步骤用 ⚠️ 橙色标记，附带说明「已跳过」
- 提供「仅重试失败步骤」按钮，而非「重新完整审核」

#### 5.3 审文结论横幅 — 部分成功态

当审核部分完成时，横幅表达复合状态：

```
┌─────────────────────────────────────────────────────────────┐
│ ⚠️ 审文已完成基础检查，但 AI 复核未完全执行（LLM 服务响应超时） │
│     检出的 7 个问题已通过规则引擎验证，建议人工复核后确认。      │
│     [🔄 重试 AI 复核]  [✓ 确认并查看问题]                     │
└─────────────────────────────────────────────────────────────┘
```

- 横幅背景色：警告色（`#FFF7ED`）而非成功色
- 左侧边框：橙色（`var(--warning)`）
- 按钮优先级：「确认并查看问题」为主按钮（用户可以继续工作），「重试 AI 复核」为次按钮

---

### 6. 状态过渡动画规格

#### 6.1 加载 → 内容

```css
.content-fade-in {
  animation: fadeIn 0.3s ease;
}

@keyframes fadeIn {
  from { opacity: 0; transform: translateY(4px); }
  to { opacity: 1; transform: translateY(0); }
}
```

- 骨架屏消失后，真实内容以 fadeIn 动画进入
- 动画时长 300ms，缓动 ease
- 列表项可逐条进入（stagger 50ms）

#### 6.2 空状态 → 内容

```css
.empty-to-content {
  animation: scaleIn 0.25s ease;
}

@keyframes scaleIn {
  from { opacity: 0; transform: scale(0.96); }
  to { opacity: 1; transform: scale(1); }
}
```

#### 6.3 错误横幅出现/消失

```css
.error-banner-enter {
  animation: slideDown 0.2s ease;
}

.error-banner-leave {
  animation: slideUp 0.15s ease forwards;
}

@keyframes slideDown {
  from { opacity: 0; transform: translateY(-8px); }
  to { opacity: 1; transform: translateY(0); }
}
```

#### 6.4 乐观更新回滚

```css
.issue-card.rollback {
  animation: flashRed 0.3s ease;
}

@keyframes flashRed {
  0% { border-color: var(--border); }
  50% { border-color: var(--danger); box-shadow: 0 0 0 2px rgba(220, 38, 38, 0.2); }
  100% { border-color: var(--border); }
}
```

---

### 7. 实现清单（供前端工程师执行）

#### 7.1 新增 CSS 类（写入 `styles/components.css`）

- [ ] `.skeleton-bar` / `.skeleton-bar-sm` / `.skeleton-bar-md` / `.skeleton-bar-lg` / `.skeleton-circle`
- [ ] `.skeleton-pulse`
- [ ] `.spinner` / `.spinner-inline`
- [ ] `.empty-state` / `.empty-state-icon` / `.empty-state-title` / `.empty-state-desc` / `.empty-state-action`
- [ ] `.error-banner` / `.warning-banner`
- [ ] `.pipeline-progress-composite` / `.pipeline-progress-segment`
- [ ] `.content-fade-in` / `.empty-to-content` / `.error-banner-enter` / `.issue-card.rollback`

#### 7.2 新增/修改 Vue 组件

- [ ] `components/SkeletonScreen.vue` — 骨架屏容器组件（支持自定义行数、类型）
- [ ] `components/EmptyState.vue` — 空状态组件（接收 icon/title/desc/action  props）
- [ ] `components/ErrorBanner.vue` — 错误横幅组件（支持 error/warning 变体）
- [ ] `components/PipelineProgress.vue` — 复合进度条组件
- [ ] 修改 `AuditWorkbenchView.vue`：
  - 全局加载时显示三栏骨架屏
  - 正文区局部加载时显示骨架屏 + 章节提示
  - Issue 面板加载时显示卡片骨架
  - 无 Issue 时显示 `EmptyState`（🎉）
  - 正文加载失败时显示 `ErrorBanner`
  - 乐观更新失败时卡片闪红 + 内联错误提示
- [ ] 修改 `DashboardView.vue`：
  - KPI 卡片加载时显示骨架屏
  - 待办为空时显示 `EmptyState`（📭）
- [ ] 修改 `RobotChatPanel.vue`：
  - 对话历史加载时显示消息骨架

#### 7.3 状态映射表

| 页面/区域 | 加载态 | 空状态 | 错误态 |
|-----------|--------|--------|--------|
| 审核工作台全局 | 三栏骨架屏 | — | 模态对话框（系统级错误） |
| 正文区 | 局部骨架屏 | `.doc-empty` 替换为 `EmptyState` | L2 横幅 + 重试按钮 |
| Issue 面板 | 卡片骨架屏 | `EmptyState`（🎉） | L2 横幅 |
| 目录树 | 标题骨架条 | `EmptyState`（📄❓） | L2 横幅 |
| Dashboard KPI | 卡片骨架屏 | — | — |
| Dashboard 待办 | 列表骨架条 | `EmptyState`（📭） | — |
| 对话面板 | 消息骨架 | `EmptyState`（💬） | L2 横幅 |
| 上传模态框 | 按钮 Spinner | — | L1 Toast |

---

> 本规格与现有代码兼容：
> - 使用现有 CSS 变量（`--primary`、`--danger`、`--border` 等）
> - 使用现有 `ToastNotify.vue` 组件（L1 层已存在）
> - 使用现有 `Modal.vue` 组件作为 L3 层基础
> - 图标使用 Emoji（项目设计约定）
> - 零外部依赖
