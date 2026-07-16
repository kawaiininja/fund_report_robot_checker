# 实现计划 — Excel 数据迁移至数据库

> 设计文档：`docs/superpowers/specs/2026-07-16-excel-to-db-migration-design.md`
> 策略：一次性全量迁移（Big Bang）

---

## 任务依赖图

```
T1(迁移+ORM模型) ─┬─→ T2(DbConfigLoader) ─┬─→ T4(UFA运行时重构) ─→ T6(代码清理)
                  │                        │
                  ├─→ T3(路由重构) ────────┘
                  │
                  └─→ T5(数据迁移脚本)

T3 ─→ T7(前端适配)
T1~T7 ─→ T8(测试) ─→ T9(集成验证)
```

---

## T1：Alembic 迁移 + ORM 模型

**依赖**：无
**产出**：8 张新表 + 8 个 ORM Model 类

### 步骤

1. 在 `backend/app/models/models.py` 末尾新增 8 个 ORM Model 类：
   - `FundCategoryInfo` (`fund_category_info`)
   - `FundTableInfo` (`fund_table_info`)
   - `ExtElementRule` (`ext_element_rule`)
   - `ExtNamingRule` (`ext_naming_rule`)
   - `ExtRule31` (`ext_rule_31`)
   - `ReconAuditDetail` (`recon_audit_detail`)
   - `ReconCurrentRule` (`recon_current_rule`)
   - `ReconCrossRule` (`recon_cross_rule`)
   - 每个 Model 使用 `UUID(as_uuid=True)` 主键 + `created_at`/`updated_at` 审计字段
   - JSONB 字段使用 `mapped_column(JSONB)`

2. 生成 Alembic 迁移：
   ```bash
   cd backend && alembic revision --autogenerate -m "create standalone rule tables"
   ```
   重命名为 `015_create_standalone_rule_tables.py`

3. 应用迁移：
   ```bash
   cd backend && alembic upgrade head
   ```

### 验证
- `alembic current` 显示新版本
- DB 中 8 张新表存在，字段类型正确

---

## T2：DbConfigLoader

**依赖**：T1
**产出**：`app/services/ufa/db_config_loader.py`

### 步骤

1. 新建 `app/services/ufa/db_config_loader.py`，实现 `DbConfigLoader` 类：
   - `__init__(self, db: Session)`
   - `load_all()` — 调用 4 个私有加载方法
   - `_load_fund_registry_from_db()` — 查询 `fund_category_info` + `fund_table_info` → 填充 `FundRegistry` 实例
   - `_load_naming_rules_from_db()` — 查询 `ext_naming_rule` → 填充 `NamingRules` 实例
   - `_load_extraction_rules_from_db()` — 查询 `ext_element_rule` + `ext_rule_31` → 填充 `ExtractionRules` 实例
   - `_load_reconciliation_rules_from_db()` — 查询 `recon_audit_detail` + `recon_current_rule` + `recon_cross_rule` → 填充 `ReconciliationRules` 实例
   - `get_fund_registry()` / `get_naming_rules()` / `get_extraction_rules()` / `get_reconciliation_rules()` — 与 `ConfigLoader` 接口一致

2. 填充策略：创建 `fund_extractor.config.*` 类实例时使用 `__new__` 跳过 `__init__`（避免触发 Excel 路径），直接设置内部属性

3. `ReconciliationRules` 实例的 `rules` 字典需按 `rule_sheet`（"当期勾稽"/"跨期勾稽"）分组，并合并 `recon_audit_detail`（标准化公式）与 `recon_current_rule`/`recon_cross_rule`（元数据）

### 验证
- 单元测试：`tests/test_db_config_loader.py` — 插入测试数据到新表 → `DbConfigLoader.load_all()` → 验证返回的 FundRegistry/ExtractionRules/ReconciliationRules 数据正确

---

## T3：路由重构

**依赖**：T1
**产出**：3 个路由文件改为 DB ORM CRUD

### 步骤

1. **`routers/fund_info.py`** 重构：
   - 定义 `SHEET_TABLE_MAP` 和 `SheetConfig`（列映射 + JSONB 展开规则）
   - `list_sheets()` → 返回 `SHEET_TABLE_MAP.keys()` + 各表 `count()`
   - `list_fund_info()` → `db.query(Model).filter(...).offset().limit()` + 列名映射为中文表头
   - `add_row()` → `db.add(Model(**mapped_data))` + `db.commit()`
   - `update_row()` → 参数从 `row_index: int` 改为 `record_id: str` → `db.query().filter(id==record_id).update()`
   - `delete_row()` → 同上 → `db.query().filter(id==record_id).delete()`
   - `export_sheet()` → 查询 DB → `openpyxl` 生成 xlsx
   - `import_rows()` → 解析上传 Excel → `db.add_all()` + `db.commit()`
   - list 响应中每行增加 `"id": str(record.id)` 字段

2. **`routers/extraction_rules.py`** 重构：同上模式，映射 3 个 sheet

3. **`routers/reconciliation_rules_excel.py`** 重构：同上模式，映射 3 个 sheet

4. `SheetConfig` 的 JSONB 展开规则：
   - `ext_element_rule.column_names` → 展开为 `列名1`~`列名18`
   - `ext_naming_rule.keywords` → 展开为 `表格内容关键词`（& 连接）
   - `ext_naming_rule.table_names` → 展开为 `表格名称1`~`表格名称6`
   - `ext_rule_31.column_names` → 展开为 `列名1`~`列名21`
   - 读取时展开，写入时折叠

### 验证
- 单元测试：`tests/test_fund_info_router.py` / `tests/test_extraction_rules_router.py` / `tests/test_recon_rules_router.py`
- 每个测试覆盖 list/add/update/delete/import/export 端点

---

## T4：UFA 运行时重构

**依赖**：T1, T2
**产出**：移除运行时 Excel 读取代码路径

### 步骤

1. **`src/fund_extractor/pipeline/orchestrator.py`** 小改：
   - `ExtractPipeline.__init__` 增加 `config_loader=None` 可选参数
   - 若 `config_loader is not None`：直接使用，跳过 `ConfigLoader(rules_dir)`
   - 若为 None：走原 Excel 路径（CLI 兼容）

2. **`app/services/ufa/extract_pipeline_service.py`** 改：
   - `run_extract_pipeline` 签名：`rules_dir: Path` → `config_loader`
   - 创建 `ExtractPipeline(config_loader=config_loader)` 而非 `ExtractPipeline(rules_dir)`

3. **`app/services/channel_u_service.py`** 改：
   - `_extract_ufa_fields` 中创建 `DbConfigLoader(db)` + `load_all()`
   - 传给 `run_extract_pipeline(config_loader=config_loader)`
   - 移除 `settings.resolved_ufa_rules_dir()` 调用和 `rules_dir` 变量
   - 移除 "UFA_RULES_DIR 未配置" 的错误分支

4. **`app/services/ufa/rules_manager.py`** 大改：
   - 删除 `_load_snapshot()` 方法（Excel 模式）
   - 删除 `_load_legacy_snapshot()` 方法（legacy 模式）
   - 删除 `load_at_startup` 中的 `source = getattr(settings, "RULE_SOURCE", ...)` 分支
   - 重写 `_load_snapshot_from_db()`：使用 `DbConfigLoader` 加载全部配置
   - `reload()` 简化为调用 `_load_snapshot_from_db()`
   - `status_dict()` 中 `rules_dir` 恒为 None
   - `UFARulesSnapshot.rules_dir` 类型保持 `Path | None`，值为 None

5. **`app/main.py`** 改：
   - `lifespan` 中 `load_at_startup` 调用移除 `rules_dir` 参数
   - 健康检查端点移除 `rules_source` / `ufa_rules_dir` 字段
   - 保留 `reconciliation_current` / `reconciliation_cross` / `extraction_tables` / `fund_count`

### 验证
- 单元测试：`tests/test_rules_manager_db_only.py` — 启动 rules_manager 不依赖 Excel
- 单元测试：`tests/test_channel_u_db_config.py` — channel_u 使用 DbConfigLoader 提取

---

## T5：数据迁移脚本

**依赖**：T1
**产出**：`scripts/migrate_to_standalone_tables.py`

### 步骤

1. 新建 `backend/scripts/migrate_to_standalone_tables.py`：

   ```python
   def main():
       db = SessionLocal()
       
       # 1. 从 Excel 导入（无 DB 存量的表）
       import_fund_category_info(db)      # docs/rule_engine/基金信息表.xlsx → "基金类别信息"
       import_fund_table_info(db)          # 同上 → "基金表格信息"
       import_ext_naming_rules(db)         # docs/rule_engine/表格提取规则表.xlsx → "表格命名规则（关键词）"
       import_recon_current_rules(db)      # docs/rule_engine/勾稽规则表.xlsx → "当期勾稽"
       import_recon_cross_rules(db)        # 同上 → "跨期勾稽"
       
       # 2. 从 DB 子表迁移（有存量的表）
       migrate_ext_element_rules(db)       # extraction_rule (share_count IS NULL) → ext_element_rule
       migrate_ext_rule_31(db)             # extraction_rule (share_count IS NOT NULL) → ext_rule_31
       migrate_recon_audit_detail(db)      # reconciliation_rule + unified_rule JOIN → recon_audit_detail
       
       # 3. 数据校验
       verify_counts(db)
       
       db.commit()
   ```

2. 每个 import/migrate 函数处理字段映射（见设计文档 §5.1）

3. `--verify-only` 模式：只运行 `verify_counts()`，比对各表记录数与预期

### 验证
- 运行迁移脚本
- `--verify-only` 确认记录数
- 健康检查确认 `reconciliation_current` / `extraction_tables` / `fund_count` 数值正确

---

## T6：代码清理

**依赖**：T3, T4
**产出**：删除 Excel 读取代码路径 + 清理配置

### 步骤

1. **`app/core/excel_crud.py`**：
   - 删除 `add_row_to_sheet()` / `update_row_in_sheet()` / `delete_row_from_sheet()`
   - 保留 `read_sheet_data()` / `export_sheet_to_bytes()` / `import_rows_from_upload()`

2. **`app/services/ufa/config/fund_registry.py`**：
   - `load()` 方法体替换为 `pass`（或删除 `pd.read_excel` 调用，保留方法签名）
   - 保留类定义和数据结构

3. **`app/services/ufa/config/extraction_rules.py`**：
   - `load()` / `_load_rule_31()` 方法体替换为 `pass`
   - 保留类定义

4. **`app/services/ufa/config/reconciliation_rules.py`**：
   - `load()` / `_load_standardized_rules()` / `_load_raw_rules()` 方法体替换为 `pass`
   - 保留类定义

5. **`app/core/config.py`**：
   - 删除 `RULE_SOURCE` 字段
   - 删除 `UFA_RULES_DIR` 字段
   - 删除 `resolved_ufa_rules_dir()` 方法
   - 保留 `UFA_RULES_FAIL_FAST`

6. **`.env` / `.env.example`**：
   - 删除 `RULE_SOURCE=excel`
   - 删除 `UFA_RULES_DIR=...`
   - 保留 `UFA_RULES_FAIL_FAST`

7. 全局搜索确认无残留引用：
   ```bash
   cd backend && grep -r "RULE_SOURCE" --include="*.py" | grep -v ".pyc"
   cd backend && grep -r "UFA_RULES_DIR" --include="*.py" | grep -v ".pyc"
   cd backend && grep -r "resolved_ufa_rules_dir" --include="*.py" | grep -v ".pyc"
   ```

### 验证
- 后端启动无 ImportError / NameError
- `curl http://localhost:8000/api/health` 响应中无 `rules_source` / `ufa_rules_dir` 字段

---

## T7：前端适配

**依赖**：T3
**产出**：前端 API 参数类型 + RulesView 适配

### 步骤

1. **`frontend/src/api/fundInfo.ts`**：
   - `updateFundInfoRow(sheet, rowIndex: number, data)` → `updateFundInfoRow(sheet, recordId: string, data)`
   - `deleteFundInfoRow(sheet, rowIndex: number)` → `deleteFundInfoRow(sheet, recordId: string)`
   - URL 路径 `/rows/${rowIndex}` → `/rows/${recordId}`

2. **`frontend/src/api/extractionRules.ts`**：同上

3. **`frontend/src/api/reconRules.ts`**：同上

4. **`frontend/src/views/RulesView.vue`**：
   - 3 个模块的编辑/删除函数中，将 `rowIndex` 传参改为 `row.id`
   - `openFundInfoEditModal(row, (page-1)*pageSize+idx)` → `openFundInfoEditModal(row, row.id)`
   - `openFundInfoDeleteModal(row, (page-1)*pageSize+idx)` → `openFundInfoDeleteModal(row, row.id)`
   - 同理修改 extraction 和 reconciliation 模块
   - 类型注解：`fundInfoEditingIndex: ref<number>` → `ref<string>`

### 验证
- 前端测试：`fundInfo.spec.ts` / `extractionRules.spec.ts` / `reconRules.spec.ts`
- 手动验证：打开规则引擎页面 → 切换到各 tab → 编辑/删除一条记录 → 确认 DB 中数据正确更新

---

## T8：测试编写

**依赖**：T1~T7 各阶段并行编写
**产出**：7 个后端测试 + 3 个前端测试

### 后端测试文件

| 文件 | 覆盖内容 |
|------|---------|
| `tests/test_standalone_rule_tables.py` | 8 张表的 ORM create/read/update/delete |
| `tests/test_db_config_loader.py` | DbConfigLoader 从 DB 加载 → 验证 FundRegistry/ExtractionRules/ReconciliationRules |
| `tests/test_fund_info_router.py` | fund_info 路由 list/add/update/delete/import/export |
| `tests/test_extraction_rules_router.py` | extraction_rules 路由同上 |
| `tests/test_recon_rules_router.py` | reconciliation_rules_excel 路由同上 |
| `tests/test_rules_manager_db_only.py` | rules_manager 启动不依赖 Excel |
| `tests/test_channel_u_db_config.py` | channel_u 使用 DbConfigLoader 端到端 |

### 前端测试文件

| 文件 | 覆盖内容 |
|------|---------|
| `frontend/src/api/__tests__/fundInfo.spec.ts` | update/delete 参数 string 类型 |
| `frontend/src/api/__tests__/extractionRules.spec.ts` | 同上 |
| `frontend/src/api/__tests__/reconRules.spec.ts` | 同上 |

### 运行测试
```bash
cd backend && pytest tests/test_standalone_rule_tables.py tests/test_db_config_loader.py tests/test_fund_info_router.py tests/test_extraction_rules_router.py tests/test_recon_rules_router.py tests/test_rules_manager_db_only.py tests/test_channel_u_db_config.py -v
cd frontend && npx vitest run src/api/__tests__/fundInfo.spec.ts src/api/__tests__/extractionRules.spec.ts src/api/__tests__/reconRules.spec.ts
```

---

## T9：集成验证

**依赖**：T1~T8 全部完成
**产出**：端到端验证通过

### 验证清单

1. **数据迁移验证**：
   ```bash
   cd backend && python scripts/migrate_to_standalone_tables.py --verify-only
   ```

2. **健康检查**：
   ```bash
   curl -s http://localhost:8000/api/health | python -m json.tool
   # 预期：无 rules_source / ufa_rules_dir 字段
   # 预期：reconciliation_current ≈ 280, reconciliation_cross ≈ 922, extraction_tables ≈ 112, fund_count ≈ 285
   ```

3. **后端全量测试**：
   ```bash
   cd backend && pytest -x --tb=short
   ```

4. **前端构建+测试**：
   ```bash
   cd frontend && npx vue-tsc -b --noEmit && npm run build && npm test
   ```

5. **UI 手动验证**：
   - 打开 http://localhost:5173 → 规则引擎页面
   - 4 个 tab 均能加载数据
   - 基金信息 tab：编辑一条记录 → 确认 DB 更新
   - 数据提取 tab：新增一条记录 → 确认 DB 插入
   - 钩稽公式 tab：删除一条记录 → 确认 DB 删除
   - 导入 Excel → 确认 DB 新增记录
   - 导出 Excel → 确认下载文件内容正确

6. **运行时验证**：
   - 上传一份测试报告 → 触发审核流水线
   - 确认通道 U 正常执行（提取 + 勾稽）
   - 确认无 Excel 文件读取日志

7. **全局搜索确认无残留 Excel 读取**：
   ```bash
   cd backend && grep -rn "pd.read_excel\|openpyxl.load_workbook" app/ --include="*.py" | grep -v "excel_crud\|__pycache__"
   # 预期：仅 excel_crud.py 中的 import/export 解析函数
   ```

---

## 执行顺序

```
T1 (迁移+ORM) ──── T2 (DbConfigLoader) ──── T4 (UFA重构) ──── T6 (代码清理)
  │                                          │
  ├──── T3 (路由重构) ───────────────────────┘
  │      │
  │      └──── T7 (前端适配)
  │
  └──── T5 (数据迁移脚本)

T8 (测试) ── 与 T2~T7 并行编写

T9 (集成验证) ── 最后执行
```

建议执行顺序：T1 → T2 → T3+T4 并行 → T5 → T7 → T6 → T8 → T9
