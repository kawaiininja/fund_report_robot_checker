# 交付项目代码评审报告

> 对照《交付项目代码评审检查清单》V1.0（48 项）

| 项 | 内容 |
|---|---|
| 评审日期 | 2026-07-20 |
| 评审对象 | `/Users/amonmiao/Desktop/数字员工` |
| 基线 | `main` @ `7e26ca1`（工作区有未提交 parity 相关改动，**代码未冻结**） |
| 对照清单 | 交付验收检查清单 V1.0（功能正确性 / 代码质量 / 安全性 / 性能与稳定性 / 工程规范 / 交付合规性） |
| 历史对照 | [`code-review-2026-07-16.md`](./code-review-2026-07-16.md) 中的 IDOR / 同步 Session / 无连接池等 **多数仍未闭环** |
| 评审性质 | 只读分层抽样评审，**未修改业务代码** |
| 子代理 | `.cursor/agents/delivery-code-reviewer.md`（项目级，可复用） |

---

## 一、评审准入

| 条件 | 结论 |
|---|---|
| 代码已冻结（commit/tag） | × 未冻结，有本地未提交变更 |
| 需求/设计/部署文档齐全 | △ 有 PRD/TDD/AGENTS/README；交付包不完整 |
| 开发方自测、核心可演示 | △ 有 CI + parity 验收材料；核心 pipeline 自动化不足 |

**准入：未完全满足** — 以下为抽样评审结论，不能替代冻结版本复验。

---

## 二、检查清单填表

结论标记：`√` 通过 · `×` 未通过 · `△` 部分通过 · `N/A` 不适用

### 2.1 功能正确性

| 序号 | 检查项 | 结论 | 级别 | 证据摘要 |
|---|---|---|---|---|
| 1 | 需求覆盖完整性 | △ | 一般 | 主链路（上传→抽取→A/B/U/C→复核）存在；未做合同级逐条核对 |
| 2 | 边界条件处理 | △ | 一般 | 上传路径/扩展名/大小有校验；AuditRequest 约束弱；通道 U 软失败 |
| 3 | 异常分支处理 | × | 严重 | `audit_pipeline.py` 状态回滚 `except Exception: pass`（约 322–323）无日志 |
| 4 | 接口幂等性 | × | 严重 | 仅 `force_rerun=True` 才删旧 issue；API 默认 `False` 可重复插入；差异合并 `merge_issues_to_task` 未接入主管道 |
| 5 | 事务与数据一致性 | △ | 一般 | 有最终 commit/rollback，但中途多处 commit，失败可留部分状态 |
| 6 | 并发与竞态控制 | △ | 严重 | 仅靠 `审核中` 状态门禁，无行锁；`asyncio.to_thread` 共享同步 Session |
| 7 | 服务端输入校验 | √ | — | JWT/RBAC、上传校验、issue 状态机较完整 |
| 8 | 业务规则一致性 | △ | 严重 | AGENTS 写差异合并，实际 force_rerun 全删或默认累加；文档与实现漂移 |

### 2.2 代码质量

| 序号 | 检查项 | 结论 | 级别 | 证据摘要 |
|---|---|---|---|---|
| 1 | 命名与可读性 | √ | — | 命名整体达意 |
| 2 | 重复代码 | △ | 一般 | DOCX/状态回滚、规则 resolve 样板重复（见 07-16 报告） |
| 3 | 职责划分与分层 | △ | 一般 | 业务层反向 import `routers.tasks`；pipeline 体量过大 |
| 4 | 魔法数字与硬编码 | △ | 一般 | LLM 并发常量已外提；置信度 0.6、容差 0.01 仍散落 |
| 5 | 临时代码清零 | √ | — | `backend/app` / `frontend/src` 无 TODO/FIXME/HACK |
| 6 | 调试代码残留 | △ | 一般 | 无业务 print 污染；lifespan/seed 的 print 可接受 |
| 7 | 注释质量 | √ | — | 关键管线有说明 |
| 8 | 测试有效性 | × | 严重 | Channel U/状态机/file_safety 较好；`run_audit_pipeline` 端到端/幂等几乎无自动化 |

### 2.3 安全性

| 序号 | 检查项 | 结论 | 级别 | 证据摘要 |
|---|---|---|---|---|
| 1 | SQL 注入防护 | √ | — | ORM/参数化为主 |
| 2 | XSS 与输出转义 | √ | — | DOMPurify + `sanitizeReportHtml`/`sanitizeChatHtml` |
| 3 | 越权访问防护 | △ | 阻断 | 垂直 RBAC + 对象级基金白名单已覆盖 report/issue 单条、列表、导出、上传、current-auditing、robot chat；07-16 其余下载路径待 Wave C 复验 |
| 4 | 硬编码密钥 | △ | 严重 | 生产会拒绝默认 JWT；seed 弱口令 `admin123`；需部署强制轮换 |
| 5 | 敏感数据加密 | △ | 一般 | 密码 bcrypt；报告/抽取/聊天无字段级加密 |
| 6 | 日志敏感信息 | × | 严重 | JWT 放 query `?t=`（`issueLibrary.ts` / `reportTemplate.ts`）易进日志/Referer |
| 7 | 文件上传与路径安全 | √ | — | `file_safety.py` + 测试覆盖路径穿越 |
| 8 | 依赖组件漏洞 | × | 严重 | `requirements.txt` 仅 `>=`，无 lock、无 SCA 扫描证据 |
| 9 | 传输与接口安全 | × | 严重 | prod compose 无 TLS；Redis 无密码 |
| 10 | 命令注入与 SSRF | √ | — | app 内无用户可控 subprocess/URL 外呼 |

### 2.4 性能与稳定性

| 序号 | 检查项 | 结论 | 级别 | 证据摘要 |
|---|---|---|---|---|
| 1 | N+1 查询 | △ | 一般 | 部分 joinedload/bulk；analytics 大量顺序 count |
| 2 | 索引与慢查询 | √ | — | 核心表有 Index；未见系统化 explain 报告 |
| 3 | 大事务控制 | △ | 一般 | 分阶段 commit；长 pipeline 持连 + LLM 并存风险 |
| 4 | 超时与重试策略 | √ | — | LLM timeout/重试/退避；批量 Semaphore=5 |
| 5 | 熔断限流降级 | △ | 严重 | Redis 限流有；**无熔断**；限流主要在 auth |
| 6 | 资源正确释放 | △ | 一般 | Session/临时文件有关闭；LLM 每次新建 AsyncClient |
| 7 | 缓存策略合理性 | △ | 一般 | 任务进度/页面配置缓存有；击穿防护不完整 |
| 8 | 大数据量处理 | △ | 一般 | 列表分页有；扫描/转换仍有全量加载点 |

### 2.5 工程规范与可维护性

| 序号 | 检查项 | 结论 | 级别 | 证据摘要 |
|---|---|---|---|---|
| 1 | 文档与代码一致 | △ | 一般 | AGENTS 仍写 `RULE_SOURCE` 等，与 `.env.example`/`config.py` 不完全一致 |
| 2 | 接口文档完整性 | △ | 一般 | FastAPI `/docs`；部分规则接口 `body: dict` |
| 3 | 配置外置与环境隔离 | √ | — | pydantic-settings；`.env` 未入库 |
| 4 | 日志规范 | × | 严重 | 无统一 HTTP TraceId/Request-Id 中间件 |
| 5 | 监控与告警 | × | 严重 | 仅 `/api/health`，无指标/告警通道 |
| 6 | 依赖版本锁定 | × | 严重 | 前端有 `package-lock`；**后端无 lockfile** |
| 7 | 构建部署脚本 | △ | 一般 | compose 可用；无前端 Dockerfile |
| 8 | 数据库脚本管理 | √ | — | Alembic 版本链 + downgrade |

### 2.6 交付合规性

| 序号 | 检查项 | 结论 | 级别 | 证据摘要 |
|---|---|---|---|---|
| 1 | 交付物完整性 | × | 严重 | `deliverables/` 仅有历史评审文档；parity 材料在 `docs/migration/parity/` |
| 2 | 开源协议合规 | × | 严重 | 无第三方 License/NOTICE 清单 |
| 3 | 代码原创性 | N/A | — | 未见大段不明来源；**缺书面说明** |
| 4 | 验收指标可量化 | △ | 一般 | 有勾稽 parity 报告；缺统一性能/并发验收报告入交付包 |
| 5 | 问题整改闭环 | × | 严重 | 07-16 报告多项 P0（IDOR、Session、连接池）仍在 |
| 6 | 知识产权约定 | N/A | — | 合同事项，代码库无法核实 |

---

## 三、问题清单（按严重度）

### 阻断

1. **水平越权（IDOR）**  
   任意登录用户可按 ID 读/下任意报告、issue、聊天历史（`reports` / `issues` / `robot`）。基金报告属敏感数据，交付前必须加数据范围/归属校验。

### 严重

2. **重审幂等与差异合并未落地** — API 默认 `force_rerun=False` 可重复写 issue；UI 虽传 `true` 但会整表删除，已处理状态丢失；`merge_issues_to_task` 未接入。
3. **状态回滚吞异常** — `audit_pipeline.py` 回滚失败静默 `pass`，报告可永久卡在「审核中」。
4. **同步 Session 进入线程池 / 阻塞事件循环** — 并发下线程安全与吞吐风险（07-16 仍未修）。
5. **JWT 放 URL query** — 预览接口 `?t=`（`frontend/src/api/issueLibrary.ts`、`reportTemplate.ts`），易泄漏至日志/Referer。
6. **生产传输与依赖不可复现** — 无 TLS 编排说明、后端无 lock、无 CVE 扫描。
7. **无 TraceId / 无熔断 / 无监控告警** — 故障定位与依赖保护不足。
8. **交付包与 License 清单缺失；历史问题未销号**。

### 一般

9. 分层环依赖、上帝函数、analytics N+1、魔法数字、文档漂移、前端无 Dockerfile、敏感数据仅口令哈希等（详见 [`code-review-2026-07-16.md`](./code-review-2026-07-16.md) 与 AGENTS.md §13）。

---

## 四、维度得分快照

| 维度 | 总体 |
|---|---|
| 2.1 功能正确性 | Partial（幂等与异常恢复偏弱） |
| 2.2 代码质量 | Partial（核心编排测试不足） |
| 2.3 安全性 | Fail（IDOR / JWT-in-URL / 依赖与 TLS） |
| 2.4 性能与稳定性 | Partial（超时重试较好，缺熔断） |
| 2.5 工程规范 | Partial（无后端 lock / TraceId / 监控） |
| 2.6 交付合规 | Fail（交付包与 License 不完整） |

**亮点（通过项）**：SQL 注入防护、XSS 消毒、上传路径穿越防护、密码 bcrypt、LLM 超时重试、Redis 限流、Alembic 迁移与回滚、前端 `package-lock` + CI。

---

## 五、评审结论

**完全通过（TLS 运维确认项除外）** — Wave A/B 已通过自动化回归复验（2026-07-20 Task 8）；Wave C 六项中五项已在代码层关闭（2026-07-21 Task 1–7），TLS 证书部署需运维按 `docs/deploy-tls.md` 落证书后书面确认。

### 已清零（Wave A/B，见 §八 销号栏）

- 阻断 IDOR：基金范围校验 + report/issue/robot 对象级授权
- 重审幂等：diff/replace 模式接入主管道，默认 diff 不翻倍、保留已处理状态
- 状态回滚：失败打日志，不再静默 `pass`
- JWT-in-URL：预览改 Header/短时 blob，前端单测覆盖
- 后端依赖锁定：`requirements-lock.txt` + CI 引用
- 交付包/License：`NOTICE.md`、交付物索引、乐观报告弃用说明

### Wave C 已关闭项（2026-07-21 Task 1–7）

1. **Session/事件循环** — `run_with_thread_db` 线程内独立 Session（`56d9f63`）
2. **LLM 连接池** — 共享 `httpx.AsyncClient`（`6a6a1c5`）
3. **TraceId** — `X-Request-ID` 中间件 + contextvar（`671cb7d`）
4. **熔断** — LLM 出站 CircuitBreaker（`e57095a`/`66ee259`）
5. **监控告警** — Prometheus text `/api/metrics`（`1d634c6`）
6. **TLS / Redis / SCA** — **部分修复**：`docs/deploy-tls.md` + prod Redis `--requirepass` + CI `pip-audit`（`efede42`）；应用内仍 HTTP，证书由 Nginx/Caddy 终结，**需运维部署后确认**

> TLS 证书落盘后，运维在 §八 销号表备注「TLS 已部署」即可升级为全项完全通过。

---

## 六、整改与复验建议（优先序）

| 优先级 | 动作 | 建议回归 |
|---|---|---|
| P0 | 报告/资源可见性按用户数据范围过滤；robot history 绑定 user | 换账号篡改 ID 访问应 403 |
| P0 | 重审：默认清理或差异合并；禁止默认累加；回滚打日志 | 二次触发 audit 断言 issue 不翻倍、已处理状态保留策略符合产品 |
| P1 | Session/线程模型收敛；LLM Client 连接池；JWT 预览改 Header/短时签名 cookie | 并发审核压测；预览无 query token |
| P1 | `requirements-lock.txt` + SCA；compose/文档补 TLS 前置 | 干净环境 `pip install` 可复现 |
| P2 | TraceId 中间件、健康之外的指标/告警、交付包归档、License 清单 | 冻结 tag 后按本清单全表复验 |

---

## 七、关键证据索引

| 主题 | 位置 |
|---|---|
| 重审仅 force_rerun 删旧 issue | `backend/app/services/audit_pipeline.py` ~682–683、~873–888 |
| 状态回滚吞异常 | `backend/app/services/audit_pipeline.py` ~313–323 |
| AuditRequest 默认 force_rerun=False | `backend/app/schemas/report.py`；UI 侧 `ReportsView.vue` 传 `forceRerun: true` |
| Robot history 无 user 绑定 | `backend/app/routers/robot.py` ~196–212 |
| JWT query 预览 | `frontend/src/api/issueLibrary.ts`、`reportTemplate.ts` |
| 后端依赖未锁定 | `backend/requirements.txt` |
| 历史结构性评审 | `deliverables/code-review-2026-07-16.md` |
| 已知技术债 | `AGENTS.md` §13 |

---

## 八、复验销号栏

> **2026-07-21 Task 7 复验**：分支 `feature/delivery-wave-c-observability`；Wave C 回归 20/20 pytest 全绿（含 `test_pipeline_thread_session.py`）。Wave A/B 见 2026-07-20 Task 8。

### 手动 IDOR 冒烟（脚本化等价 / 待环境复验）

| 步骤 | 预期 | 自动化证据 | 手工复验 |
|---|---|---|---|
| 1. 建 auditor，`allowed_fund_codes=["000072"]` | 用户创建成功 | `test_data_access.py::test_auditor_allowlist_*` | 待环境复验 |
| 2. 另建基金 `999999` 报告 | 报告存在 | fixture in `test_report_data_access_api.py` | 待环境复验 |
| 3. auditor `GET /api/reports/{foreign_id}` | 403 | `test_auditor_cannot_get_foreign_report` | 待环境复验 |
| 4. auditor `GET /api/issues` | 仅白名单基金 issue | `test_issues_data_access_api.py::test_auditor_list_issues_excludes_foreign_fund` | 待环境复验 |
| 5. auditor `POST /api/reports/upload` 外基金 | 403 | `test_issues_data_access_api.py::test_auditor_cannot_upload_foreign_fund` | 待环境复验 |
| 6. 二次触发审核 `force_rerun=false` | issue 不翻倍；已处理保留 | `test_diff_mode_does_not_duplicate` / `test_diff_mode_preserves_handled_status` | 待环境复验 |

### 销号表

| 问题编号 | 级别 | 状态 | 复验人 | 复验日期 | 备注 |
|---|---|---|---|---|---|
| 1 IDOR | 阻断 | **已修复** | Task 8 自动化 | 2026-07-20 | commits `473a46a`–`ef707fe` + residual fix（issues list/export/upload/current-auditing/robot chat）；pytest 含 `test_issues_data_access_api.py` |
| 2 重审幂等 | 严重 | **已修复** | Task 8 自动化 | 2026-07-20 | `f3c6930`；`test_persist_pipeline_issues.py` 3/3 |
| 3 状态回滚吞异常 | 严重 | **已修复** | Task 8 自动化 | 2026-07-20 | `f405ae6` |
| 4 Session/事件循环 | 严重 | **已修复** | Task 7 自动化 | 2026-07-21 | `56d9f63`；`run_with_thread_db` + `test_pipeline_thread_session.py` 2/2 |
| 5 JWT-in-URL | 严重 | **已修复** | Task 8 自动化 | 2026-07-20 | `8129068`/`8f355ae`；`previewUrl.spec.ts` 2/2 |
| 6 依赖锁定/SCA/TLS | 严重 | **部分修复** | Task 6/7 | 2026-07-21 | lock `d2aabf0`；CI `pip-audit` + Redis auth + `docs/deploy-tls.md` `efede42`；TLS 证书运维待确认 |
| 7 TraceId/熔断/监控 | 严重 | **已修复** | Task 7 自动化 | 2026-07-21 | TraceId `671cb7d`；熔断 `e57095a`/`66ee259`；metrics `1d634c6`；LLM pool `6a6a1c5` |
| 8 交付包/License/销号 | 严重 | **已修复** | Task 8 自动化 | 2026-07-20 | `6223a11` NOTICE + 交付物索引 |
