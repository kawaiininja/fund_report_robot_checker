# Excel 数据迁移至数据库 — 系统架构重构设计文档

> 日期：2026-07-16
> 状态：已确认，待实现
> 范围：规则引擎页面下"基金信息"、"数据提取"、"钩稽公式"三个模块的 Excel 数据源迁移至 DB

---

## 1. 背景与目标

### 1.1 当前问题

规则引擎页面下四个模块的数据源状态不一致：

| 模块 | UI 数据源 | 运行时数据源 | DB 有对应表？ |
|------|----------|-------------|--------------|
| 报告分类 | DB（`unified_rule` + `classification_rule`） | DB | ✅ 已完全 DB 化 |
| 基金信息 | Excel（`docs/rule_engine/基金信息表.xlsx`） | Excel（`UFA_RULES_DIR/基金信息表.xlsx`，不同路径副本） | ❌ |
| 数据提取 | Excel（`docs/rule_engine/表格提取规则表.xlsx`） | Excel（`UFA_RULES_DIR/表格提取规则表.xlsx`，不同路径副本） | ⚠️ 有 `extraction_rule` 子表 112 条但 UI 不读 |
| 钩稽公式 | Excel（`docs/rule_engine/勾稽规则表.xlsx`） | Excel（`UFA_RULES_DIR/勾稽规则表.xlsx`，不同路径副本） | ⚠️ 有 `reconciliation_rule` 子表 1386 条但运行时用 Excel（`RULE_SOURCE=excel`） |

存在三套数据源（UI Excel / 运行时 Excel / DB 子表）需手动同步，极易不一致。

### 1.2 重构目标

1. **DB 作为唯一数据源**：运行时严禁任何从 Excel 读取规则的代码路径
2. **UI ↔ DB 双向强一致性**：UI 界面的任何数据更新必须实时同步并持久化到 DB
3. **独立业务表**：为每个模块下的不同表单（sheet）分别创建独立 DB 表
4. **保留 Excel 导入导出**：作为 UI 数据管理工具（上传文件→解析→写 DB / 查 DB→生成 xlsx 下载），不参与运行时

### 1.3 关键决策

| 决策点 | 选择 | 理由 |
|--------|------|------|
| 表架构 | 方案 B：全新独立业务表 | 表结构与 Excel sheet 一一对应，不挂载到 unified_rule 体系 |
| Excel 导入导出 | 保留 | 运行时只读 DB，但导入导出作为批量数据管理工具保留 |
| 存量数据 | 从 DB 子表迁移 | extraction_rule(112) 和 reconciliation_rule(1386) 从 DB 迁移；其余从 Excel 导入 |
| 迁移策略 | 一次性全量迁移 | 单个 Alembic 迁移 + 单个数据迁移脚本，所有路由和 UFA 加载器同时重构 |
| 表 4 与表 5 | 保持独立 | 字段重合率仅 18%，查找维度/消费方/业务语义根本不同 |

---

## 2. 新 DB 表 Schema

共 8 张新表，单个 Alembic 迁移 `015_create_standalone_rule_tables` 一次性创建。所有表使用 UUID 主键（遵循项目约定），附带 `created_at` / `updated_at` 审计字段。

### 2.1 基金信息模块（2 张表）

#### 表 1：`fund_category_info` ← Excel sheet "基金类别信息"

| 列名 | 类型 | 约束 | 说明 |
|------|------|------|------|
| `id` | UUID | PK | 主键 |
| `fund_code` | String(10) | NOT NULL, INDEX | 基金代码 |
| `fund_name` | String(100) | NOT NULL | 基金名称 |
| `establish_date` | String(10) | NULL | 成立日期 (YYYY-MM-DD) |
| `created_at` | DateTime(tz) | server_default | |
| `updated_at` | DateTime(tz) | onupdate | |

#### 表 2：`fund_table_info` ← Excel sheet "基金表格信息"

| 列名 | 类型 | 约束 | 说明 |
|------|------|------|------|
| `id` | UUID | PK | |
| `fund_code` | String(10) | NOT NULL, INDEX | |
| `report_type` | String(10) | NOT NULL | 年报/中报/季报 |
| `collected_sheet_names` | Text | | 采集到的 sheet 名称（逗号分隔） |
| `created_at` / `updated_at` | | | |

### 2.2 数据提取模块（3 张表）

#### 表 3：`ext_element_rule` ← Excel sheet "表格要素提取规则"

| 列名 | 类型 | 约束 | 说明 |
|------|------|------|------|
| `id` | UUID | PK | |
| `report_type` | String(10) | NOT NULL, INDEX | 年报/中报/季报/审计报告 |
| `table_name` | String(100) | NOT NULL | 表格名称 |
| `total_cols` | String(10) | | 总列数，X=动态 |
| `item_col` | String(5) | | 项目所在列 A/B/C |
| `data_start_col` | String(5) | | 数据起始列 |
| `item_start_row` | Integer | | 项目起始行 |
| `column_names` | JSONB | | 列名数组 ["列名1", "列名2", ...] |
| `split_col` | String(5) | NULL | 分割列 |
| `split_keyword` | String(50) | NULL | 分割关键词 |
| `created_at` / `updated_at` | | | |

#### 表 4：`ext_naming_rule` ← Excel sheet "表格命名规则（关键词）"

| 列名 | 类型 | 约束 | 说明 |
|------|------|------|------|
| `id` | UUID | PK | |
| `report_type` | String(10) | NOT NULL, INDEX | |
| `keywords` | JSONB | NOT NULL | 关键词数组 ["关键词1", "关键词2"]（原 & 分隔） |
| `table_names` | JSONB | NOT NULL | 匹配表名数组 ["表名1", ..., "表名6"] |
| `created_at` / `updated_at` | | | |

#### 表 5：`ext_rule_31` ← Excel sheet "3.1 主要会计数据和财务指标提取规则"

| 列名 | 类型 | 约束 | 说明 |
|------|------|------|------|
| `id` | UUID | PK | |
| `share_count` | Integer | NOT NULL | 2.1 基金基本情况列数 |
| `column_names` | JSONB | NOT NULL | 列名数组 ["列名1", ..., "列名21"] |
| `created_at` / `updated_at` | | | |

> 表 3 与表 5 不合并。字段重合率仅 18%（11 个业务字段中仅 `column_names` 和 `total_cols` 共用），查找维度（静态二维 `(report_type, table_name)` vs 动态一维 `share_count`）、消费方（`FieldExtractor` vs `SpecialTables31`）、业务语义（通用表格结构 vs 3.1 专属双行表头矩阵展开）根本不同。

### 2.3 钩稽公式模块（3 张表）

#### 表 6：`recon_audit_detail` ← Excel sheet "审计明细"（标准化公式，权威源）

| 列名 | 类型 | 约束 | 说明 |
|------|------|------|------|
| `id` | UUID | PK | |
| `rule_sheet` | String(20) | NOT NULL, INDEX | 当期勾稽/跨期勾稽 |
| `rule_no` | String(20) | NOT NULL | 序号 |
| `standardized_formula` | Text | NOT NULL | 标准化公式 |
| `raw_formula` | Text | NULL | 原公式 |
| `problem_type` | String(50) | NULL | 问题类型 |
| `severity` | String(20) | NULL | 严重级别 |
| `applicable_fund_types` | JSONB | | 适用基金类型 |
| `excluded_fund_types` | JSONB | | 不适用基金类型 |
| `applicable_report_types` | JSONB | | 适用报告类型 |
| `created_at` / `updated_at` | | | |

#### 表 7：`recon_current_rule` ← Excel sheet "当期勾稽"（原始规则 + 元数据）

| 列名 | 类型 | 约束 | 说明 |
|------|------|------|------|
| `id` | UUID | PK | |
| `rule_no` | String(20) | NOT NULL | 序号 |
| `formula` | Text | NOT NULL | 勾稽公式（原始） |
| `skip_new_fund` | Boolean | default false | 不适用新基金 |
| `skip_cross` | Boolean | default false | 不适用跨期 |
| `applicable_fund_types` | JSONB | | 适用基金类型 |
| `excluded_fund_types` | JSONB | | 不适用基金类型 |
| `applicable_fund_codes` | JSONB | | 适用基金代码 |
| `excluded_fund_codes` | JSONB | | 不适用基金代码 |
| `remark` | Text | NULL | 备注 |
| `created_at` / `updated_at` | | | |

#### 表 8：`recon_cross_rule` ← Excel sheet "跨期勾稽"

字段结构与 `recon_current_rule` 完全相同，独立建表以对应不同 sheet。

---

## 3. 路由重构

### 3.1 核心变更

3 个 Excel CRUD 路由改为 SQLAlchemy ORM 查询新 DB 表。API 响应格式保持不变，前端无需改动（仅 `row_index` → `record_id` 一处变更）。

### 3.2 Sheet → Table 映射

每个路由内部维护 sheet 名称到 ORM Model 的映射：

```python
# routers/fund_info.py
SHEET_TABLE_MAP = {
    "基金类别信息": FundCategoryInfo,
    "基金表格信息": FundTableInfo,
}

# routers/extraction_rules.py
SHEET_TABLE_MAP = {
    "表格要素提取规则": ExtElementRule,
    "表格命名规则（关键词）": ExtNamingRule,
    "3.1 主要会计数据和财务指标提取规则": ExtRule31,
}

# routers/reconciliation_rules_excel.py
SHEET_TABLE_MAP = {
    "审计明细": ReconAuditDetail,
    "当期勾稽": ReconCurrentRule,
    "跨期勾稽": ReconCrossRule,
}
```

### 3.3 列名映射（DB 列名 ↔ Excel 表头中文）

每个 sheet 定义一个 `SheetConfig`，包含 ORM Model、列映射、JSONB 展开规则：

```python
@dataclass
class SheetConfig:
    model: type
    column_map: dict[str, str]       # DB列名 → Excel表头
    expand_fields: dict[str, str]    # 需展开为 列名1~列名N 的 JSONB 字段
    expand_max: int                  # 最大展开数
```

读取时 JSONB 数组展开为 `列名1`~`列名N`；写入时 `列名1`~`列名N` 折叠为 JSONB 数组。

### 3.4 端点变更

| 端点 | 当前实现 | 重构后 |
|------|---------|--------|
| `GET /sheets` | `openpyxl.load_workbook` 读 sheet 名 | 返回 `SHEET_TABLE_MAP.keys()` + 各表 `count()` |
| `GET ""` (list) | 读 Excel → 内存分页 | `db.query(Model).filter(...).offset().limit()` |
| `POST /rows` | `add_row_to_sheet(path, sheet, data)` | `db.add(Model(**mapped_data))` + `db.commit()` |
| `PUT /rows/{row_index}` | `update_row_in_sheet(path, sheet, idx, data)` | `PUT /rows/{record_id}` → `db.query().filter(id==record_id).update()` |
| `DELETE /rows/{row_index}` | `delete_row_from_sheet(path, sheet, idx)` | `DELETE /rows/{record_id}` → `db.query().filter(id==record_id).delete()` |
| `GET /export` | 读 Excel sheet → 返回文件 | 查询 DB → `openpyxl` 生成 xlsx → 返回文件 |
| `POST /import` | 解析上传 Excel → 写回 Excel 文件 | 解析上传 Excel → `db.add_all()` → `db.commit()` |

### 3.5 API 契约唯一变更：`row_index` → `record_id`

```
# 当前
PUT  /api/fund-info/rows/3?sheet=基金类别信息
DELETE /api/fund-info/rows/3?sheet=基金类别信息

# 重构后
PUT  /api/fund-info/rows/{record_id}?sheet=基金类别信息
DELETE /api/fund-info/rows/{record_id}?sheet=基金类别信息
```

前端适配（改动极小）：
- list 响应中每行增加 `id` 字段（UUID 字符串）
- 编辑/删除时传 `row.id` 替代 `row_index`
- 涉及 3 个前端 API 文件的 `updateXxxRow` / `deleteXxxRow` 参数类型从 `number` 改为 `string`

### 3.6 导入导出保留策略

| 功能 | 实现方式 | Excel 依赖 |
|------|---------|-----------|
| 导入 | `openpyxl` 解析上传文件 → 字段映射 → `db.add_all()` | 仅解析上传文件，不读本地 Excel |
| 导出 | `db.query()` → 字段逆映射 → `openpyxl.Workbook()` 生成 xlsx | 仅生成下载文件，不写本地 Excel |

`excel_crud.py` 中的 `read_sheet_data` / `export_sheet_to_bytes` / `import_rows_from_upload` 保留解析/生成逻辑；`add_row_to_sheet` / `update_row_in_sheet` / `delete_row_from_sheet`（直接操作 Excel 文件的部分）删除。

---

## 4. UFA 运行时重构

### 4.1 当前运行时 Excel 读取链路（两条独立路径）

```
路径1: rules_manager._load_snapshot(rules_dir)
  → ReconciliationRules(path).load()  ← 读 勾稽规则表.xlsx
  → FundRegistry(path).load()         ← 读 基金信息表.xlsx
  → ExtractionRules(path).load()      ← 读 表格提取规则表.xlsx

路径2: channel_u_service._extract_ufa_fields()
  → run_extract_pipeline(rules_dir=...)
    → ExtractPipeline(rules_dir)
      → ConfigLoader(rules_dir).load_all()
        → FundRegistry(config_dir).load()     ← 读 基金信息表.xlsx
        → NamingRules(config_dir).load()       ← 读 表格提取规则表.xlsx
        → ExtractionRules(config_dir).load()   ← 读 表格提取规则表.xlsx
        → ReconciliationRules(config_dir).load() ← 读 勾稽规则表.xlsx
```

### 4.2 新建 `DbConfigLoader`（依赖注入）

在 `app/services/ufa/db_config_loader.py` 创建 DB 版配置加载器，实现与 `fund_extractor.config.loader.ConfigLoader` 相同接口，但从新 DB 表查询数据：

```python
class DbConfigLoader:
    """DB-backed ConfigLoader — 替代 Excel 版 ConfigLoader。"""

    def __init__(self, db: Session):
        self._db = db
        self._fund_registry: FundRegistry | None = None
        self._naming_rules: NamingRules | None = None
        self._extraction_rules: ExtractionRules | None = None
        self._reconciliation_rules: ReconciliationRules | None = None
        self._loaded = False

    def load_all(self) -> None:
        self._fund_registry = self._load_fund_registry_from_db()
        self._naming_rules = self._load_naming_rules_from_db()
        self._extraction_rules = self._load_extraction_rules_from_db()
        self._reconciliation_rules = self._load_reconciliation_rules_from_db()
        self._loaded = True

    # 接口与 ConfigLoader 完全一致
    def get_fund_registry(self) -> FundRegistry: ...
    def get_naming_rules(self, report_type) -> NamingRules: ...
    def get_extraction_rules(self) -> ExtractionRules: ...
    def get_reconciliation_rules(self) -> ReconciliationRules: ...
```

加载策略：查询 DB 表 → 构造 `fund_extractor.config` 包中的同名类实例 → 直接填充内部数据结构（跳过其 `load()` 方法，该方法读 Excel）。

### 4.3 `ExtractPipeline` 接受注入的 ConfigLoader

`fund_extractor/pipeline/orchestrator.py` 最小改动——`__init__` 增加可选参数：

```python
class ExtractPipeline:
    def __init__(self, rules_dir: Path | None = None, *, config_loader=None):
        if config_loader is not None:
            self.loader = config_loader
            self._external_loader = True
        else:
            self.rules_dir = Path(rules_dir)
            self.loader = ConfigLoader(self.rules_dir)
            self._external_loader = False
        self._initialized = False
```

- 运行时（channel_u_service）：传入 `DbConfigLoader(db)` → 不读 Excel
- CLI 工具（`fund_extractor.cli`）：不传 `config_loader`，走原 Excel 路径 → CLI 不受影响

### 4.4 `run_extract_pipeline` 签名变更

```python
# 当前
def run_extract_pipeline(*, file_path, fund_code, report_type, period, rules_dir: Path) -> ...

# 重构后
def run_extract_pipeline(*, file_path, fund_code, report_type, period, config_loader) -> ...
```

`channel_u_service._extract_ufa_fields` 改为创建 `DbConfigLoader(db)` 并传入管道。

### 4.5 `rules_manager.py` 简化

**删除的代码：**

| 删除项 | 说明 |
|--------|------|
| `_load_snapshot()` 方法 | Excel 加载模式，读 `UFA_RULES_DIR/*.xlsx` |
| `_load_legacy_snapshot()` 方法 | 内置规则模式 |
| `RULE_SOURCE` 分支逻辑 | `source == "db"/"excel"/"legacy"` 三分支 |
| `FundRegistry(path)` / `ExtractionRules(path)` / `ReconciliationRules(path)` 调用 | Excel 加载器实例化 |

**重写后的 `load_at_startup`：**

```python
def load_at_startup(self, *, fail_fast: bool = False) -> UFARulesSnapshot:
    """启动加载 — 唯一数据源为 DB。"""
    with self._lock:
        snapshot = self._load_snapshot_from_db()
        self._snapshot = snapshot
        if fail_fast and snapshot.parse_errors:
            raise RuntimeError(...)
        return snapshot

def _load_snapshot_from_db(self) -> UFARulesSnapshot:
    """从 DB 新独立表加载全部配置，构建 UFA 快照。"""
    from app.core.database import SessionLocal
    db = SessionLocal()
    try:
        config_loader = DbConfigLoader(db)
        config_loader.load_all()

        fund_registry = config_loader.get_fund_registry()
        extraction_rules = config_loader.get_extraction_rules()
        recon_rules = config_loader.get_reconciliation_rules()

        reconciliation_by_scope = {
            "当期勾稽": recon_rules.get_rules("current"),
            "跨期勾稽": recon_rules.get_rules("cross"),
        }
        all_rules = [*builtin_reconciliation_rules(),
                     *recon_rules.get_rules("all")]
        ast_cache = self._build_ast_cache(all_rules)

        return UFARulesSnapshot(
            loaded_at=datetime.now(timezone.utc),
            rules_dir=None,
            reconciliation_by_scope=reconciliation_by_scope,
            ast_cache=ast_cache,
            fund_registry=fund_registry,
            extraction_rules=extraction_rules,
            parse_errors=self._collect_parse_errors(all_rules, ast_cache) if ast_cache else [],
            load_warnings=[],
        )
    finally:
        db.close()
```

### 4.6 配置变量清理

| 环境变量 | 处理 | 理由 |
|----------|------|------|
| `RULE_SOURCE` | 删除 | 不再有 db/excel/legacy 三模式，唯一源为 DB |
| `UFA_RULES_DIR` | 删除 | 运行时不再读 Excel 目录 |
| `UFA_RULES_FAIL_FAST` | 保留 | 仍有用（DB 加载失败时是否中止启动） |
| `resolved_ufa_rules_dir()` 方法 | 删除 | 无调用方 |

### 4.7 fund_extractor CLI 工具不受影响

CLI（`python -m fund_extractor.cli extract-only`）仍使用 `ConfigLoader(rules_dir)` 读 Excel，因为：
- CLI 是独立开发工具，不连接数据库
- `ExtractPipeline.__init__` 的 `config_loader` 参数是可选的，不传时走原 Excel 路径
- 不违反"运行时严禁从 Excel 读取规则"的要求（CLI 不在运行时范畴）

### 4.8 变更影响总结

| 文件 | 变更类型 | 说明 |
|------|---------|------|
| `app/services/ufa/db_config_loader.py` | 新建 | DB 版 ConfigLoader |
| `app/services/ufa/extract_pipeline_service.py` | 改 | `rules_dir` → `config_loader` 参数 |
| `app/services/channel_u_service.py` | 改 | 创建 `DbConfigLoader(db)` 传入管道 |
| `app/services/ufa/rules_manager.py` | 大改 | 删除 Excel/legacy 模式，简化为 DB-only |
| `src/fund_extractor/pipeline/orchestrator.py` | 小改 | `__init__` 增加可选 `config_loader` |
| `app/core/config.py` | 改 | 删除 `RULE_SOURCE` / `UFA_RULES_DIR` |
| `app/main.py` | 改 | `lifespan` 中移除 `rules_dir` 传参 |

---

## 5. 数据迁移与代码清理

### 5.1 数据迁移方案

单个 Alembic 迁移 `015_create_standalone_rule_tables` 创建全部 8 张表。随后执行一次性数据迁移脚本 `scripts/migrate_to_standalone_tables.py`，采用混合来源策略。

**迁移来源矩阵：**

| 目标新表 | 数据来源 | 记录数 | 迁移方式 |
|----------|---------|--------|---------|
| `fund_category_info` | Excel `基金信息表.xlsx` | ~285 | pandas 读 Excel → insert |
| `fund_table_info` | Excel `基金信息表.xlsx` | ~500 | pandas 读 Excel → insert |
| `ext_element_rule` | DB `extraction_rule` 子表（share_count IS NULL） | ~106 | SQL 查询 → 字段映射 → insert |
| `ext_rule_31` | DB `extraction_rule` 子表（share_count IS NOT NULL） | ~6 | SQL 查询 → 字段映射 → insert |
| `ext_naming_rule` | Excel `表格提取规则表.xlsx` | ~40 | pandas 读 Excel → insert |
| `recon_audit_detail` | DB `reconciliation_rule` 子表 + `unified_rule` JOIN | ~1386 | SQL JOIN → 字段映射 → insert |
| `recon_current_rule` | Excel `勾稽规则表.xlsx` "当期勾稽" sheet | ~280 | pandas 读 Excel → insert |
| `recon_cross_rule` | Excel `勾稽规则表.xlsx` "跨期勾稽" sheet | ~922 | pandas 读 Excel → insert |

**extraction_rule → ext_element_rule / ext_rule_31 字段映射：**

```
JOIN unified_rule ON rule_id → 获取公共字段

IF share_count IS NULL → ext_element_rule:
  report_type      ← extraction_rule.report_type
  table_name       ← extraction_rule.table_name
  total_cols       ← extraction_rule.total_cols
  item_col         ← extraction_rule.item_col
  data_start_col   ← extraction_rule.data_start_col
  item_start_row   ← extraction_rule.item_start_row
  column_names     ← extraction_rule.column_names (JSONB 直接传递)
  split_col        ← extraction_rule.split_col
  split_keyword    ← extraction_rule.split_keyword

IF share_count IS NOT NULL → ext_rule_31:
  share_count      ← extraction_rule.share_count
  column_names     ← extraction_rule.column_names
```

**reconciliation_rule → recon_audit_detail 字段映射：**

```
JOIN unified_rule ON rule_id → 获取公共字段

  rule_sheet              ← reconciliation_rule.rule_sheet
  rule_no                 ← reconciliation_rule.rule_no
  standardized_formula    ← reconciliation_rule.formula
  raw_formula             ← reconciliation_rule.raw_formula
  problem_type            ← reconciliation_rule.problem_type
  severity                ← unified_rule.severity
  applicable_fund_types   ← unified_rule.applicable_fund_types (JSONB)
  excluded_fund_types     ← unified_rule.excluded_fund_types (JSONB)
  applicable_report_types ← (从 remark 解析或置空)
```

### 5.2 旧表处理

| 对象 | 处理 | 理由 |
|------|------|------|
| `extraction_rule` 子表 | **DROP**（解耦完成后） | 运行时/UI 已迁至 `ext_*`；统一 API 硬切为仅 classification |
| `reconciliation_rule` 子表 | **DROP**（解耦完成后） | 运行时/UI 已迁至 `recon_*` + `recon_audit_detail` |
| `comparison_rule` 子表 | **DROP**（无数据且无代码路径时） | 从未接入 Rules 页与运行时 |
| `unified_rule` 中 extraction/reconciliation 记录 | 归档后 DELETE | 避免分类树/统一列表双源；报告分类仍用 `unified_rule` + `classification_rule` |

#### 5.2.1 解耦验收（硬切）

1. **运行时零读影子子表**：`DbConfigLoader` / `rules_manager` 不 import `ExtractionRule` / `ReconciliationRule` / `ComparisonRule`。
2. **统一列表默认不含 extraction/reconciliation**：`GET /api/rules/unified` 聚合结果不含这两种 `rule_kind`（来自 `unified_rule` 的影子行亦不返回）。
3. **统一详情拒绝影子 kind**：`GET /api/rules/unified/{id}` 对 `extraction` / `reconciliation` / `comparison` 返回 `410 Gone`，提示改用 `/api/extraction-rules` 或 `/api/recon-rules`。
4. **分类树仅 classification**：`GET /api/rule-categories` 工作台节点仅含 `rule_kind=classification`。
5. **写入路径唯一**：提取/勾稽批量导入写入独立业务表；`003`/`005` 脚本 deprecated，不再写影子子表。
6. **护栏测试**：`backend/tests/test_dual_track_decouple_guards.py`。

### 5.3 代码清理

**删除的代码：**

| 文件 | 删除内容 | 保留内容 |
|------|---------|---------|
| `app/core/excel_crud.py` | `add_row_to_sheet()` / `update_row_in_sheet()` / `delete_row_from_sheet()` | `read_sheet_data()` / `export_sheet_to_bytes()` / `import_rows_from_upload()` |
| `app/services/ufa/rules_manager.py` | `_load_snapshot()` / `_load_legacy_snapshot()` / `RULE_SOURCE` 分支 | `_load_snapshot_from_db()`（重写）/ `reload()` / `status()` |
| `app/services/ufa/config/fund_registry.py` | `load()` 方法中的 Excel 读取逻辑 | 类定义（被 `DbConfigLoader` 复用数据结构） |
| `app/services/ufa/config/extraction_rules.py` | `load()` / `_load_rule_31()` 中的 Excel 读取逻辑 | 类定义（同上） |
| `app/services/ufa/config/reconciliation_rules.py` | `load()` / `_load_standardized_rules()` 中的 Excel 读取逻辑 | 类定义（同上） |
| `app/core/config.py` | `RULE_SOURCE` / `UFA_RULES_DIR` / `resolved_ufa_rules_dir()` | `UFA_RULES_FAIL_FAST` |
| `.env` / `.env.example` | `RULE_SOURCE=excel` / `UFA_RULES_DIR=...` | `UFA_RULES_FAIL_FAST` |

> UFA config 加载器类的类定义和数据结构保留，因为 `DbConfigLoader` 需要创建这些类的实例并填充数据。只删除其 `load()` 方法中的 `pd.read_excel` / `openpyxl.load_workbook` 调用。

---

## 6. 测试策略

### 6.1 后端测试（pytest）

| 测试文件 | 测试内容 |
|----------|---------|
| `tests/test_standalone_rule_tables.py`（新建） | 8 张新表的 ORM CRUD 测试 |
| `tests/test_db_config_loader.py`（新建） | `DbConfigLoader` 从 DB 加载配置 → 验证数据正确性 |
| `tests/test_fund_info_router.py`（新建） | `fund_info.py` 路由 DB CRUD 端点测试 |
| `tests/test_extraction_rules_router.py`（新建） | `extraction_rules.py` 路由 DB CRUD 端点测试 |
| `tests/test_recon_rules_router.py`（新建） | `reconciliation_rules_excel.py` 路由 DB CRUD 端点测试 |
| `tests/test_rules_manager_db_only.py`（新建） | `rules_manager` 仅 DB 模式启动测试 |
| `tests/test_channel_u_db_config.py`（新建） | `channel_u_service` 使用 `DbConfigLoader` 端到端测试 |

### 6.2 前端测试（Vitest）

| 测试文件 | 测试内容 |
|----------|---------|
| `frontend/src/api/__tests__/fundInfo.spec.ts`（改） | `updateFundInfoRow` / `deleteFundInfoRow` 参数 `number` → `string` |
| `frontend/src/api/__tests__/extractionRules.spec.ts`（新建） | 同上 |
| `frontend/src/api/__tests__/reconRules.spec.ts`（新建） | 同上 |

### 6.3 迁移验证

```bash
# 迁移后数据校验
cd backend && python scripts/migrate_to_standalone_tables.py --verify-only

# 健康检查确认 RULE_SOURCE 已移除
curl -s http://localhost:8000/api/health | python -m json.tool
# 预期：无 rules_source / ufa_rules_dir 字段
```

---

## 7. 新增/修改文件清单

### 7.1 新建文件

| 文件 | 说明 |
|------|------|
| `backend/alembic/versions/015_create_standalone_rule_tables.py` | Alembic 迁移：创建 8 张新表 |
| `backend/scripts/migrate_to_standalone_tables.py` | 一次性数据迁移脚本 |
| `backend/app/services/ufa/db_config_loader.py` | DB 版 ConfigLoader |
| `backend/tests/test_standalone_rule_tables.py` | 新表 ORM CRUD 测试 |
| `backend/tests/test_db_config_loader.py` | DbConfigLoader 测试 |
| `backend/tests/test_fund_info_router.py` | 基金信息路由 DB CRUD 测试 |
| `backend/tests/test_extraction_rules_router.py` | 数据提取路由 DB CRUD 测试 |
| `backend/tests/test_recon_rules_router.py` | 钩稽公式路由 DB CRUD 测试 |
| `backend/tests/test_rules_manager_db_only.py` | rules_manager DB-only 测试 |
| `backend/tests/test_channel_u_db_config.py` | channel_u DB 配置端到端测试 |

### 7.2 修改文件

| 文件 | 变更 |
|------|------|
| `backend/app/models/models.py` | 新增 8 个 ORM Model 类 |
| `backend/app/routers/fund_info.py` | Excel CRUD → DB ORM CRUD |
| `backend/app/routers/extraction_rules.py` | Excel CRUD → DB ORM CRUD |
| `backend/app/routers/reconciliation_rules_excel.py` | Excel CRUD → DB ORM CRUD |
| `backend/app/services/ufa/rules_manager.py` | 删除 Excel/legacy 模式，重写为 DB-only |
| `backend/app/services/ufa/extract_pipeline_service.py` | `rules_dir` → `config_loader` 参数 |
| `backend/app/services/channel_u_service.py` | 创建 `DbConfigLoader(db)` 传入管道 |
| `backend/app/services/ufa/config/fund_registry.py` | 删除 `load()` 中 Excel 读取 |
| `backend/app/services/ufa/config/extraction_rules.py` | 删除 `load()` 中 Excel 读取 |
| `backend/app/services/ufa/config/reconciliation_rules.py` | 删除 `load()` 中 Excel 读取 |
| `backend/app/core/config.py` | 删除 `RULE_SOURCE` / `UFA_RULES_DIR` / `resolved_ufa_rules_dir()` |
| `backend/app/core/excel_crud.py` | 删除 Excel 文件 CRUD 函数，保留解析/生成函数 |
| `backend/app/main.py` | `lifespan` 移除 `rules_dir` 传参 |
| `backend/src/fund_extractor/pipeline/orchestrator.py` | `__init__` 增加可选 `config_loader` |
| `backend/.env` / `backend/.env.example` | 删除 `RULE_SOURCE` / `UFA_RULES_DIR` |
| `frontend/src/api/fundInfo.ts` | `updateXxxRow` / `deleteXxxRow` 参数 `number` → `string` |
| `frontend/src/api/extractionRules.ts` | 同上 |
| `frontend/src/api/reconRules.ts` | 同上 |
| `frontend/src/views/RulesView.vue` | 编辑/删除时传 `row.id` 替代 `row_index` |

### 7.3 不修改的文件

| 文件 | 理由 |
|------|------|
| `backend/src/fund_extractor/config/*` | CLI 工具专用，保留 Excel 读取（`ExtractPipeline` 不传 `config_loader` 时走原路径） |
| `backend/src/fund_extractor/cli.py` | CLI 入口，不连接数据库 |
| `backend/app/routers/rules.py` | 报告分类模块已 DB 化，无需改动 |
| `backend/app/services/rule_registry_service.py` | 统一规则聚合服务，仍读 `unified_rule` 表（报告分类用） |
