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
  - 审文技能：`skills/skillsLoading/skillStatusFilter/skillVersionNumbers/importMarkdown/importLoading/runReportId/runs/runsLoading`、`loadChannelLSkills/handleImportSkill/handleExportSkill/handleListRuns/formatTime/skillStatusClass/runStatusClass/formatProgress/extractErrorMessage`、`channelL` API import、模板区块（列表 + 导入 + 运行台账）。
  - `watch(activeTab)` 懒加载：channels → `loadChannelConfig`；skills → `loadChannelLSkills`；mounted 加载 channels（默认 tab）。
- 所需 scoped 样式（`.mono/.action-btns/.form-row/.form-label/.form-input/.form-select/.form-textarea`）一并复制，避免视觉回归。

### 4. `frontend/src/views/AdminView.vue` 瘦身

- 删除 tab 栏中「🚦 审核通道」「🤖 审文技能」两项及对应模板区块。
- 删除上述两模块专属脚本与 `channelL` API import；`getSystemConfig/updateSystemConfig` 保留（全局配置 tab 仍在用）。
- `watch(activeTab)` 移除 `channels`/`skills` 分支。
- 其余 6 个 tab 零改动；`extractErrorMessage`/`formatTime` 若在 AdminView 无其他引用则一并删除。

### 5. 测试

- `frontend/src/views/__tests__/adminChannelL.spec.ts`：挂载目标改为 `CapabilityCenterView`，三组用例（L fail-closed / U·B·C fail-open / L 按需子开关）断言不变。
- 新增轻量断言（可并入该 spec 或 AdminView.spec.ts）：AdminView tab 栏不再含「审核通道/审文技能」；CapabilityCenterView 含两个 tab。
- `AdminView.spec.ts` 预期不受影响。

## 不做的事

- 后端零改动（接口与 RBAC 不动）。
- 不加旧路径重定向（tab 无 URL 深链，无兼容负担）。
- 不抽取共享组件（无复用方，YAGNI）。
- 不改其他页面与文档。

## 验证

1. `cd frontend && npx vitest run` 相关 spec 全绿。
2. 手工核对：admin 用户导航在「规则引擎」与「知识库管理」之间出现「🧩 能力中心」；进入后两 tab 功能与迁移前一致；系统管理页不再含两模块入口；非 admin 角色访问 `/capabilities` 被守卫重定向到 `/dashboard`。
