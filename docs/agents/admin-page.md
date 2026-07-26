# 知识图谱 · 系统管理页面

[← 返回总览](README.md) | 相关：[前端](frontend.md) · [后端模块](backend-modules.md) · [统计分析](analytics-page.md) · [知识库管理](knowledge-base-page.md) · [业务流程](business-flows.md)

> 侧边栏「系统管理」：用户 / 数据源 / 审计日志 / 文件夹扫描 / 全局配置 / 页面模块注册表。
> 路由：`/admin`。主文件：`frontend/src/views/AdminView.vue`（单文件多 Tab，尚未拆子组件）。
> 权限：仅 **admin**（`meta.requiredRole: 'admin'`）。

## 对照总图

```mermaid
graph TB
  AD["系统管理 /admin<br/>AdminView.vue"]

  AD --> U["users 用户管理"]
  AD --> DS["datasource 数据源配置"]
  AD --> L["logs 审计日志"]
  AD --> SC["scanner 文件夹扫描"]
  AD --> CFG["sysconfig 全局配置"]
  AD --> PC["pageconfig 页面配置管理"]

  U --> DICT["字典维护弹窗<br/>role / data_scope"]
  U --> USERS_API["/api/admin/users"]
  DICT --> DICT_API["/api/dictionary"]
  L -.->|装饰器缺失| LOGS_API["预期 /api/admin/audit-logs"]
  SC --> SCAN_API["/api/scanner/*"]
  CFG --> SYS_API["/api/admin/system-config"]
  PC --> PAGE_API["/api/page-config"]
  DS -.->|纯前端 mock| MOCK["硬编码列表"]

  style U fill:#e8f5e9
  style SC fill:#e8f5e9
  style CFG fill:#e8f5e9
  style PC fill:#e8f5e9
  style DS fill:#fff3e0
  style L fill:#ffebee
```

图例：绿 = 主路径真实；橙 = 示意/mock；红 = 前端已接但后端路由当前未挂上。

与相邻页边界：

| 页面 | 关系 |
|---|---|
| `/dashboard` | 也有扫描启停与批量流程监控；本页偏运维配置与说明文案 |
| `/knowledge-base` | **模板管理**已从系统管理迁出，本页不再含模板 Tab |
| `/analytics` | 全局配置中的工时/时薪驱动统计分析成本测算；页面配置 Tab 可管 `analytics` 模块注册表 |
| `/rules` | 页面配置 Tab 可管 `rules_engine` 模块注册表 |

---

## 六大 Tab

| Tab key | 显示名 | 功能摘要 | 成熟度 |
|---|---|---|---|
| `users` | 用户管理 | 列表分页；编辑用户名/姓名/角色/启停；字典维护；新增用户弹窗 | 编辑真实；新增 mock；数据权限列写死「全部基金」 |
| `datasource` | 数据源配置 | 估值/TA/指数/文档存储/产品主数据列表；测试连接、配置、新增 | **纯前端 mock** |
| `logs` | 审计日志 | 按 action 筛选、刷新、分页 | 前端已调 API；后端 **`@router.get("/admin/audit-logs")` 装饰器缺失**，函数未注册 |
| `scanner` | 文件夹扫描 | 状态栏；配置监控/目标目录/间隔；启停；立即扫描；重置已处理 | **真实** |
| `sysconfig` | 全局配置 | UFA 勾稽容差；统计分析人工工时与时薪 | **真实**（`system_config`） |
| `pageconfig` | 页面配置管理 | `rules_engine` / `analytics` 模块 CRUD、启停、上下排序 | **真实**（`page_module_registry`） |

实现文件：整页内联于 `AdminView.vue`；API 层 `api/admin.ts`、`api/scanner.ts`、`api/pageConfig.ts`、`api/dictionary.ts`。

---

## 1. 用户管理（users）

### 列表

| 列 | 说明 |
|---|---|
| 用户名 / 姓名 / 角色 | 来自 `GET /api/admin/users` |
| 数据权限范围 | UI 写死「全部基金」，非后端字段 |
| 状态 | `is_active` → 活跃 / 未激活 |
| 操作 | 编辑 |

### 编辑用户（真实）

- 校验：用户名 3–50、姓名必填 ≤50、角色必选
- `PUT /api/admin/users/{id}`：`username` / `display_name` / `role` / `is_active`
- 角色选项与 RBAC 对齐：`admin` / `rule_admin` / `reviewer` / `auditor` / `fund_accountant`
- 成功写审计动作 `update_user`（经 `log_action`）

### 新增用户（示意）

- 弹窗字段：用户名、姓名、角色、初始密码
- **仅 `unshift` 进本地列表**，无创建用户 API
- 弹窗角色选项仍含过时值：`submitter` / `observer`（与编辑不一致）

### 字典维护（真实，嵌套弹窗）

| dict_type | 用途 |
|---|---|
| `role` | 角色下拉元数据 |
| `data_scope` | 数据权限范围元数据 |

CRUD：`/api/dictionary`（`listDictionary` / `createDictionary` / `updateDictionary` / `deleteDictionary`）。

---

## 2. 数据源配置（datasource）— Mock

硬编码五条：估值系统、TA 系统、指数行情、文档存储(S3)、产品主数据。

| 功能 | 行为 |
|---|---|
| 测试连接 | `setTimeout` + 随机成败文案，无 HTTP |
| 配置 / 新增 | 改本地 `dataSources` ref，不落库 |

> **边界**：不代表真实外部系统接入；与审核管线无运行时耦合。

---

## 3. 审计日志（logs）

### UI

- 筛选：`trigger_audit` / `upload_report` / `update_issue_status` / `create_rule` / `toggle_rule` 等
- 列：时间、操作人（user_id 截断）、操作类型、对象、详情（`new_value` JSON）
- 分页：上一页 / 下一页

### 后端缺口（已知）

`backend/app/routers/admin.py` 中 `list_audit_logs` 函数体存在，但缺少：

```python
@router.get("/admin/audit-logs")
```

因此前端 `GET /api/admin/audit-logs` 当前无法命中路由。修复时补装饰器即可（函数签名与依赖已写好；`require_role("admin", "reviewer")`）。

表：`audit_logs`（见 [data-model.md](data-model.md)）。

---

## 4. 文件夹扫描（scanner）

| 功能 | API |
|---|---|
| 刷新状态 | `GET /api/scanner/status` |
| 配置（监控目录 / 目标目录 / 间隔秒） | 配置接口（`configureScanner`） |
| 启动 / 停止 | `start` / `stop` |
| 立即扫描一次 | `scan-now`；结果表展示文件名/类型/分类 |
| 重置已处理记录 | `reset` |

页内使用说明：文件名需含「年度报告 / 中期报告 / 季度报告」关键词；基金代码须已登记；已处理不重复触发。批量管线细节见 [业务流程 §1.1](business-flows.md#11-批量处理流程文件夹扫描管线)。

---

## 5. 全局配置（sysconfig）

| key | 默认 | 作用 |
|---|---|---|
| `ufa_reconciliation_tolerance` | `0.01` | UFA 数值勾稽容差 |
| `analytics_manual_hours_per_report` | `1.54` | 统计分析「节省工时」换算 |
| `analytics_hourly_rate` | `550` | 统计分析「折合金额」时薪（元/小时） |

读写：`GET/POST /api/admin/system-config` → `system_config` 表。

---

## 6. 页面配置管理（pageconfig）

切换 `pageKey`：

- `rules_engine` — 规则引擎页模块（见 [docs-and-rules-pages.md](docs-and-rules-pages.md)）
- `analytics` — 统计分析九模块（见 [analytics-page.md](analytics-page.md)）

| 操作 | 说明 |
|---|---|
| 列表 | `includeInactive: true`，含停用项 |
| 新增 | moduleKey / displayName / parentKey / icon / ruleKind / sortOrder |
| 编辑 | 显示名、图标、规则类型、排序、启停（乐观锁 `version`） |
| 删除 | 确认后级联草稿/状态（不可恢复） |
| ▲▼ | `reorderModules` 重写 `sortOrder` |

种子：`backend/scripts/seed_page_modules.py`（启动 lifespan 也会同步）。

---

## API / 落点一览

| 模块 | 前端 | 后端 |
|---|---|---|
| 用户列表/编辑 | `api/admin.ts` | `routers/admin.py` |
| 审计日志 | `api/admin.ts` → `listAuditLogs` | **路由未注册**（函数已写） |
| 全局配置 | `api/admin.ts` | `routers/admin.py` + `SystemConfig` |
| 扫描 | `api/scanner.ts` | `routers/scanner.py` |
| 页面模块 | `api/pageConfig.ts` | `routers/page_config.py` |
| 字典 | `api/dictionary.ts` | `routers/dictionary.py` |

---

## 实体关系（图谱边）

```mermaid
erDiagram
  AdminView ||--o{ AdminTab : contains
  AdminTab ||--o| AdminAPI : "real or mock"
  AdminView ||--|| RBAC : "admin only"
  pageconfig ||--o{ PageModuleRegistry : CRUD
  sysconfig ||--o{ SystemConfig : upsert
  users ||--o{ User : list_update
  scanner ||--|| ScannerService : control
```

| 边 | 含义 |
|---|---|
| `AdminView → RBAC` | 前后端双重 admin 门禁 |
| `pageconfig → PageModuleRegistry` | 驱动规则引擎 / 统计分析模块显隐排序 |
| `sysconfig → Analytics` | 成本卡换算参数 |
| `scanner → 批量管线` | 与 Dashboard 共用扫描器服务 |

---

## 成熟度与已知债

| 项 | 状态 |
|---|---|
| 用户编辑 / 全局配置 / 扫描 / 页面模块 / 字典 | 已落地 |
| 新增用户 | 前端 mock，缺创建 API |
| 数据源配置 | 示意 UI |
| 审计日志 Tab | 后端装饰器缺失 → 404 |
| 上帝视图 | `AdminView.vue` 体量大，交付评审曾建议按 Tab 拆子组件 |
| 模板管理 | 已迁至知识库，勿再写回本页 |

> **边界**：本页是运维与配置面，不触发单报告审核流水线；扫描「立即扫描」会走入库→提取→审核链式路径（见业务流程）。
