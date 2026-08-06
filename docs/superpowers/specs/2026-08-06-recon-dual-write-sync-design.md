# 钩稽规则 UI ↔ DB 双写同步设计

- 日期：2026-08-06
- 状态：已实施（R1+R2 对抗审查修订后落地，迁移 `70ee48107e18`）
- 关联文档：`docs/superpowers/specs/2026-07-16-excel-to-db-migration-design.md`（§3 提出了 "UI ↔ DB 双向强一致性"，但 CRUD 路径实现遗漏了权威源镜像）
- 实施计划：`docs/superpowers/plans/2026-08-06-recon-dual-write-sync.md`

## 1. 背景与问题

钩稽规则当期/跨期两张 sheet 存在**双表存储**：

| 表 | 角色 | 谁读 |
|---|---|---|
| `recon_current_rule` / `recon_cross_rule` | UI 可见表（原始公式 + 元数据：skip 标志、基金代码、备注） | 前端 `/api/recon-rules` 列表/编辑 |
| `recon_audit_detail`（rule_sheet=当期勾稽/跨期勾稽） | **权威源**（standardized_formula 为运行时实际执行公式） | `DbConfigLoader._load_reconciliation_rules` → 规则引擎 |

前端 CRUD（`reconciliation_rules_excel.py` → `db_sheet_crud.py`）**只写独立表，不镜像权威源**。运行时加载器在 `audit_detail` 非空时以其为准，独立表仅按 `(sheet, rule_no)` 补充元数据。

**事故实证（2026-08-06）**：前端删除跨期勾稽 UFA-555/557，`recon_cross_rule` 已删但 `recon_audit_detail` 残留，运行时仍加载这两条规则，需手工修库。

审计报告勾稽/账务数据勾稽两张 sheet 无权威源影子表，不涉及本设计。

## 2. 关键数据事实（对抗性审查结论）

1. 两表按 `rule_no` 严格 1:1：跨期 609=609、当期 841=841，集合完全相等，无重复、无空号（2026-08-06 实测，555/557 手工修复后）。
2. `rule_no` 上**没有 DB 唯一约束**（`recon_audit_detail` 仅有 `rule_sheet` 普通索引）；唯一性目前靠数据自觉。
3. `standardized_formula` ≠ 公式原文：存在 8 条经标准化变换的规则——
   - 跨期 610-613：`standardized` 被 `ROUND(..., 4)` 包装（`round_wrap_q3_cross_rules.py`），独立表/`raw_formula` 为原文；
   - 当期 G-一/二/三/四季报-7：三个版本互不相同（raw 为年报原文、独立表为 `SUM(份额一)`、standardized 为 `SUM(份额一,份额二)` 份额扩展）。
4. `db_sheet_crud` 的 `add_row/update_row/delete_row/import_rows_from_upload` **内部各自 `db.commit()`**；该模块同时被 fund_info / extraction_rules 等路由共用。
5. `notify_rules_changed` 中 `_increment_ruleset_revision` 只 `flush` 不 `commit`；现状依赖调用前的 commit 之外无显式提交（revision 递增实际可能未持久化，本设计的统一提交顺带修复）。
6. `audit_detail` 独有的 `problem_type`/`severity` 列，独立表没有，前端不编辑。
7. 独立表独有的 `skip_new_fund`/`skip_cross`/基金代码/`remark`，`audit_detail` 没有。

## 3. 设计决策

| 决策点 | 结论 | 理由 |
|---|---|---|
| 同步位置 | CRUD 服务层显式双写（非 SQLAlchemy 事件监听） | 显式可测、错误可呈现给前端；与 `materialize_generated_recon_rules.py` 双写先例一致 |
| 范围 | 仅当期勾稽 + 跨期勾稽两张 sheet | 只有这两张有权威源影子表 |
| 新增 | `raw_formula` 与 `standardized_formula` 同写 UI 原文 | 新规则无历史变换，安全 |
| 更新 | UI 文本**覆盖** raw + standardized；若检测到 `standardized ≠ raw`（存在标准化变换），响应中返回 warning | 用户已确认；语义诚实，UI 即真相，用户知情变换被覆盖 |
| 删除 | 按 rule_no 删镜像；镜像不存在仅 warning 不报错 | 删除语义是"确保最终不存在"（容忍历史遗留不对称） |
| 事务 | 双写同一事务，任一步失败整体回滚 | 杜绝半同步状态 |
| 运行时加载 | 不改 | `audit_detail` 仍为权威源 |
| 关联键 | `(rule_sheet, rule_no)`；更新时按**修改前旧 rule_no** 定位镜像 | 前端可编辑序号列 |

## 4. 组件设计

### 4.1 新增 `app/services/ufa/recon_rule_sync.py`

单一职责：当期/跨期规则在 `recon_audit_detail` 的镜像写入。所有函数只 `flush` 不 `commit`，事务边界由调用方（路由）控制。

```python
MIRRORED_SHEETS = {"当期勾稽", "跨期勾稽"}
MIRROR_META_FIELDS = ("applicable_fund_types", "excluded_fund_types", "applicable_report_types")

def is_mirrored_sheet(sheet: str) -> bool
def sync_add(db, sheet, *, rule_no, formula, meta: dict) -> list[str]
    # 校验 rule_no 非空、同 sheet 内 audit_detail 无重复 → 否则 ValueError
    # 插入 ReconAuditDetail(rule_sheet=sheet, rule_no, standardized_formula=formula,
    #   raw_formula=formula, **{f: meta.get(f) for f in MIRROR_META_FIELDS})
    # problem_type/severity 留 NULL（运行时按 "" 处理）
def sync_update(db, sheet, *, old_rule_no, new_rule_no, formula, meta: dict) -> list[str]
    # 按 (sheet, old_rule_no) 找镜像；找不到则补建（upsert 自愈历史漏同步）并 warning
    # 若 new_rule_no != old_rule_no，先校验新号在同 sheet 内不重复 → 否则 ValueError(400)
    # 镜像.standardized_formula = formula; .raw_formula = formula; .rule_no = new_rule_no
    # 同步 MIRROR_META_FIELDS；problem_type/severity 保留原值
    # 若更新前 standardized != raw → 返回 warning「该规则存在标准化变换（如 ROUND 包装/
    #   份额扩展），更新后已被 UI 公式覆盖」
def sync_delete(db, sheet, *, rule_no) -> list[str]
    # 按 (sheet, rule_no) 删除；不存在仅 warning 日志
```

返回值均为 `list[str]` warnings，由路由并入响应。

### 4.2 `db_sheet_crud.py` 事务改造

`add_row / update_row / delete_row / import_rows_from_upload` 增加 `commit: bool = True` 关键字参数：

- `commit=True`（默认）：维持现状，内部 `db.commit()`——fund_info / extraction_rules 等其它路由**零影响**。
- `commit=False`：写库后只 `db.flush()` 不 commit（add 路径仍 `db.refresh()` 以取回主键，refresh 本身不提交事务），事务边界交给调用方。

### 4.3 `reconciliation_rules_excel.py` 端点接线

对当期/跨期 sheet，add/update/delete/import 四个端点：

1. 公式语法校验（现有 `_validate_formula_in_payload`，不变）；
2. update 前先按 UUID 读出记录取**旧 rule_no**；
3. `add_row(..., commit=False)` 等写独立表；
4. 调用对应 `sync_*`（`ValueError` → 400）；
5. `db.commit()`——双写原子提交；
6. `notify_rules_changed`（内部 revision 递增只 flush）触发热重载，warnings 并入响应；
7. 再次 `db.commit()` 持久化 revision 递增。热重载用独立会话读库，必须发生在第 5 步提交之后；revision 属记账性质，第二次提交失败不影响规则一致性，仅记日志。

任一步异常 → 会话回滚 → `HTTPException`（400 校验类 / 500 同步失败「同步权威源失败，操作已回滚」），前端 toast 呈现。

import 端点：逐行收集新增 `(rule_no, formula, meta)`，导入完成后批量 `sync_add`；任一行的 rule_no 冲突/为空 → 整体回滚报错（不部分导入）。

### 4.4 一致性护栏 `backend/tests/test_recon_dual_write_consistency.py`

直连 DB 的校验测试（可挂 CI）+ `scripts/check_recon_dual_write_consistency.py`：

- **强断言**：当期/跨期两表 `rule_no` 集合相等（双向无孤儿）——这是 555/557 事故的漂移形态；
- **弱告警（实现口径）**：比较 `独立表.formula` vs `audit_detail.standardized_formula`；分叉不在白名单则违规。
  已知 8 条（跨期 610-613、当期 G-一/二/三/四季报-7）均为 standalone≈raw、standardized 经变换，该口径可覆盖。
  不单独检测「standalone==standardized 但 raw 漂移」——属脚本直写边角，YAGNI；若日后需要再扩三路比对。

### 4.5（推荐加固）DB 唯一约束

新增 Alembic 迁移：`recon_audit_detail (rule_sheet, rule_no)` 唯一索引、`recon_current_rule.rule_no` / `recon_cross_rule.rule_no` 唯一索引。当前数据已验证无重复，可安全添加。让"关联键唯一"从应用层自觉变成 DB 强制。

## 5. 数据流

```
前端 RulesView 增/删/改/导入
  → /api/recon-rules/rows (reconciliation_rules_excel.py)
    → 语法校验（validate_recon_formula）
    → db_sheet_crud.add/update/delete(commit=False)   ← 写独立表
    → recon_rule_sync.sync_*(flush-only)              ← 镜像权威源
    → db.commit()                                     ← 双写原子提交
    → notify_rules_changed → 热重载 UFARulesManager
    → db.commit()                                     ← 持久化 revision 递增
      → DbConfigLoader 重新读 audit_detail（权威源）→ 运行即生效
```

## 6. 错误处理

| 场景 | 行为 |
|---|---|
| 镜像写入异常 | 整体回滚，500「同步权威源失败，操作已回滚」 |
| 新增 rule_no 为空 / 与同 sheet audit_detail 重复 | 400「序号为空/已存在」 |
| 更新规则存在标准化变换（standardized≠raw） | 正常执行 + 响应 warnings 提示变换被覆盖 |
| 更新找不到镜像行 | upsert 补建 + warning（自愈历史漏同步） |
| 删除找不到镜像行 | 成功 + warning 日志（幂等语义） |
| 并发编辑同一规则 | 接受现状风险（管理后台低频单写），唯一约束兜底重复 |

## 7. 测试设计

- `tests/test_recon_rule_sync.py`（单元）：
  - sync_add 正常/空号 400/重号 400；
  - sync_update 正常/改序号后按旧号定位/无镜像 upsert 自愈/standardized≠raw 时返回覆盖警告；
  - sync_delete 正常/无镜像不报错。
- 端点级（参照 `test_ufa_rules_manager_db.py` 测试库做法）：
  - POST/PUT/DELETE 当期、跨期各走一遍，断言两表同步变化；
  - 同步器抛错时断言**两表均无变化**（回滚）；
  - 审计报告/账务数据 sheet 行为不变（回归）。
- `tests/test_recon_dual_write_consistency.py`（护栏，见 §4.4）：当前 DB 应直接通过。

## 8. 明确不做（YAGNI）

- 不改运行时加载逻辑（`DbConfigLoader` 权威源优先级不变）；
- 不动审计报告勾稽/账务数据勾稽（无影子表）；
- 不修改已应用的 Alembic 迁移文件（唯一约束走新迁移）；
- 不试图在更新时"保留/重放"标准化变换（无可复用变换管线，且语义上 UI 编辑即新真相）；
- 不覆盖脚本直写路径（`materialize_generated_recon_rules.py` 已双写；`round_wrap_*` 等一次性脚本由护栏测试兜住漂移）。

## 9. 风险与后续

- 标准化变换规则被 UI 覆盖后，若业务上仍需 ROUND 包装，需重跑对应 `round_wrap_*` 脚本或手工修库——API 响应 `sync_warnings` 已带提示；
- **本期前端可不消费 `sync_warnings`**（RulesView 仅 toast 成功/失败）。覆盖警告对用户不可见，属已知接受风险；若产品要求知情，另开前端 toast 小改；
- 仅改备注等非公式字段也会走 `sync_update` 并用当前 UI 公式覆盖 standardized（「UI 即真相」语义）。编辑 610-613 任一元数据前应知会会抹掉 ROUND；
- 脚本直写 DB 绕过同步器的路径长期存在，依赖护栏测试/脚本在 CI 拦截漂移；
- 生产 `get_db` 不自动 commit：本设计在 recon 路由二次 `commit` 持久化 revision，顺带修复跨 worker 热重载感知问题（仅对本路由路径生效）。
