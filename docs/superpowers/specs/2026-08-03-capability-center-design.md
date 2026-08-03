# 能力中心页面设计（审核通道 / 审文技能迁移）

日期：2026-08-03
状态：已确认（方案 A：整页搬迁）

## 背景与目标

系统管理页（`/admin`，AdminView.vue）当前承载 8 个 tab，其中「🚦 审核通道」与「🤖 审文技能」属于审核能力治理范畴，与用户/数据源/日志等系统管理职能不同。新增独立「能力中心」页面承接这两个模块：

- 导航位置：「规则引擎」与「知识库管理」之间。
- 两个模块功能与权限配置完全不变，仅变更入口位置。
- 系统管理页移除这两个模块入口。

## 关键现状（探索结论）

- 导航：`frontend/src/stores/app.ts` 的 `navItems` 静态数组，数组顺序即显示顺序；无角色过滤（页面级权限靠路由守卫）。
- 路由：`frontend/src/router/index.ts`；`/admin` 使用 `meta.requiredRole: 'admin'`，守卫在 `router.beforeEach` 中按 `ROLE_HIERARCHY` 校验。
- AdminView.vue：8 个 tab（users / datasource / logs / scanner / sysconfig / pageconfig / channels / skills），tab 无 URL 深链。
- 审核通道：5 个开关（U/B/C/L 总闸 + L 按需子开关），读写走 `getSystemConfig` / `updateSystemConfig`（`@/api/admin`）。
- 审文技能：技能列表/状态筛选/版本号解析/Markdown 导入导出/按需运行台账，走 `@/api/channelL`（`listSkills/listVersions/importSkillMarkdown/exportSkill/listRuns`）。
- 后端权限不变：`audit_channel_*` 系统配置接口为 admin；`channel_l.py` 技能治理为 rule_admin+。前端搬迁不触碰后端鉴权。
- 既有测试 `frontend/src/views/__tests__/adminChannelL.spec.ts` 挂载 AdminView 测审核通道 tab。

## 决策

- 页面访问权限：仅 admin（`requiredRole: 'admin'`），与现状一致。
- 路由：`/capabilities`，路由名 `CapabilityCenter`。
- 导航图标：🧩。
- 页面形态：新页面内保留两个 tab（审核通道默认激活），交互与视觉零变化。

## 改动清单

### 1. 路由（`frontend/src/router/index.ts`）

在 `/rules` 与 `/knowledge-base` 之间插入：

```ts
{
  path: '/capabilities',
  name: 'CapabilityCenter',
  component: () => import('@/views/CapabilityCenterView.vue'),
  meta: { title: '能力中心', icon: '🧩', requiredRole: 'admin' },
},
```

守卫复用现有 `requiredRole` 机制，不改守卫代码。

### 2. 导航（`frontend/src/stores/app.ts`）

`navItems` 在 Rules 与 KnowledgeBase 之间插入：

```ts
{ name: 'CapabilityCenter', path: '/capabilities', title: '能力中心', icon: '🧩' },
```

### 3. 新页面 `frontend/src/views/CapabilityCenterView.vue`

- tab 栏两项：`🚦 审核通道`（默认激活）、`🤖 审文技能`。
- 从 AdminView 完整搬迁：
  - 审核通道：`channelU/channelB/channelC/channelL/channelLOndemand/channelLoading`、`loadChannelConfig` / `handleSaveChannels`（含 fail-open/fail-closed 解析语义）、模板区块。
  - 审文技能：`skills/skillsLoading/skillStatusFilter/skillVersionNumbers/importMarkdown/importLoading/runReportId/runs/runsLoading`、`loadChannelLSkills/handleImportSkill/handleExportSkill/handleListRuns/formatTime/skillStatusClass/runStatusClass/formatProgress/extractErrorMessage`、`channelL` API import（**含类型 import `ChannelLSkill` / `ChannelLRun`**）、模板区块（列表 + 导入 + 运行台账）。
  - `watch(activeTab)` 懒加载：channels → `loadChannelConfig`；skills → `loadChannelLSkills`；mounted 加载 channels（默认 tab）。
  - 保持与 AdminView 一致的重复加载行为：channels/skills 两个分支**不加** `length === 0` 守卫（现状如此，功能不变原则；AdminView 中 users/logs 有守卫是另一套逻辑，不照搬）。
- scoped 样式只复制实际使用的 4 个：`.mono`、`.action-btns`、`.form-textarea`、`.form-input`。**这 4 个 scoped 样式不可省略**：`.form-input`/`.form-textarea` 在全局 `styles/components.css:262-274` 有同名定义，AdminView 的 scoped 版本是**覆盖**关系（padding/border-radius/focus 效果不同），省略后新页面回落全局样式 → 视觉回归；`.mono`/`.action-btns` 无全局定义，省略则直接丢失样式。
  - 依据：`.tab-bar/.tab-item/.btn/.card/.card-header/.card-title/.tag/.table-container` 均为全局样式（`styles/components.css`）；`.form-container/.form-group` 在全工程无样式定义（纯标记类，class 名照搬即可，无需样式）；`.form-row/.form-label/.form-select` 两个 tab 模板均未使用。

### 4. `frontend/src/views/AdminView.vue` 瘦身

- 删除 tab 栏中「🚦 审核通道」「🤖 审文技能」两项及对应模板区块。
- 删除上述两模块专属脚本与 `channelL` API import（含 `ChannelLSkill`/`ChannelLRun` 类型 import）；`getSystemConfig/updateSystemConfig` 保留（全局配置 tab 仍在用）。
- `extractErrorMessage`/`formatTime` 经核对仅被 skills 相关函数引用，可整体删除。AdminView 其余错误处理均为内联、不调用该函数：其中 3 处与 `extractErrorMessage` 完全同构（两行式 `detail` 归一化：handleEditUser:449 / handleSaveDict:802 / handleDeleteDict:818），另有 10 处简化单行写法（直接 `detail?.message || fallback`，pageconfig 与 scanner 相关函数），逻辑不同构。以上 13 处内联全部保持原样，**不抽公共 util**（避免扩大改动面，YAGNI）。
- `watch(activeTab)` 移除 `channels`/`skills` 分支。
- 其余 6 个 tab 零改动。

### 5. 测试

- `frontend/src/views/__tests__/adminChannelL.spec.ts` **重命名**为 `capabilityCenter.spec.ts`：挂载目标改为 `CapabilityCenterView`；三组用例（L fail-closed / U·B·C fail-open / L 按需子开关）断言不变。
- 清理冗余 mock：新页面只依赖 `@/api/admin`（`getSystemConfig`/`updateSystemConfig`）与 `@/api/channelL`，删除现有 spec 中对 `@/api/dictionary`、`@/api/scanner`、`@/api/pageConfig` 的 mock。
- 新增轻量断言（并入该 spec）：AdminView tab 栏不再含「审核通道/审文技能」；CapabilityCenterView 含两个 tab。
- `AdminView.spec.ts` 不受影响，依据：其唯一用例只测 pageconfig tab 的模块加载与渲染，与待删代码无交集。

## 不做的事

- 后端零改动（接口与 RBAC 不动）。
- 不加旧路径重定向与新页 tab 深链（现状 tab 无 URL 深链，无兼容负担；RulesView 虽有 `?tab=` 先例，本次保持行为不变，如需要可后续单独迭代）。
- 不抽取共享组件 / 公共 util（无复用方，YAGNI）。
- 不给 channels/skills 的 tab 切换加重复加载守卫（保持现状行为）。
- 不改其他页面与文档。

## 验证

1. `cd frontend && npx vitest run` 相关 spec 全绿。
2. `cd frontend && npm run build` 通过——build 脚本含 `vue-tsc -b` 类型检查，可捕获 vitest（esbuild，不做类型检查）漏掉的未使用变量/类型错误（新文件 import、AdminView 删除后的残留引用）。
3. 手工核对：admin 用户导航在「规则引擎」与「知识库管理」之间出现「🧩 能力中心」；进入后两 tab 功能与迁移前一致；系统管理页不再含两模块入口；非 admin 角色访问 `/capabilities` 被守卫重定向到 `/dashboard`。
