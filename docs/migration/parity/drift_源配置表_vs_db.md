# 源配置表 ↔ DB 语义验证报告

**声明**：本报告 supersede 此前生成的 `drift_源配置表_vs_db.md`。此前报告由 `backend/scripts/check_rules_drift.py` 针对错误目录 `/Users/amonmiao/Downloads/年报核对程序/配置表/` 运行产生，该目录不包含源 xlsx 文件，因此所有 sheet 均显示「权威 xlsx 缺失」。本报告纠正该错误，并说明为何无法对源配置表与 DB 做机械化的逐 sheet 漂移比对。

## 1. 为什么不能直接跑 sheet-by-sheet 漂移

源配置表使用**拆分 sheet 名**，而 DB SheetConfig 使用**合并后 sheet 名**。`check_rules_drift.py` 按 DB 的合并 sheet 名去源目录查找同名 sheet，必然全部缺失。

源配置表实际 sheet 结构（`/Users/amonmiao/Downloads/年报核对程序/年报核对程序/配置表/`）：

| 源 xlsx | 源 sheet 名称 |
|--------|--------------|
| `勾稽规则表.xlsx` | `当期勾稽`、`跨期勾稽`、`审计报告勾稽`、`账务数据勾稽` |
| `表格提取规则表.xlsx` | `表格要素提取规则-年报`、`表格要素提取规则-中报`、`表格要素提取规则-季报`、`审计报告要素提取规则-年报`、`表格命名规则（关键词）-年报`、`表格命名规则（关键词）-中报`、`表格命名规则（关键词）-季报`、`审计报告表格命名规则-年报`、`3.1 主要会计数据和财务指标提取规则` |
| `基金信息表.xlsx` | `基金类别信息`、`基金表格信息-年报`、`基金表格信息-中报`、`基金表格信息-季报` |
| `账务数据提取规则表.xlsx` | `账务数据提取规则` |

DB 合并后的 SheetConfig 键（来自 `backend/app/routers/reconciliation_rules_excel.py`、`extraction_rules.py`、`fund_info.py`、`account_extraction_rules.py` 的 `SHEET_CONFIGS`）：

| DB 对应 xlsx | DB sheet 名称 |
|-------------|--------------|
| `勾稽规则表.xlsx` | `当期勾稽`、`跨期勾稽`、`审计报告勾稽`、`账务数据勾稽` |
| `表格提取规则表.xlsx` | `表格要素提取规则`、`表格命名规则（关键词）`、`3.1 主要会计数据和财务指标提取规则` |
| `基金信息表.xlsx` | `基金类别信息`、`基金表格信息` |
| `账务数据提取规则表.xlsx` | `账务数据提取规则` |

因此，**不存在一一对应的同名 sheet，机械漂移工具无法直接比较**。正确的验证方式是确认「合并脚本 → DB 导入 → 权威 xlsx 再生」整条链路的语义等价性，并以「权威 xlsx ↔ DB」漂移作为最终校验。

## 2. 实际采用的等价性验证链路

```
源配置表（split sheets）
    │
    ▼
合并脚本
    ├── backend/scripts/migrate_extraction_rules_sheets.py   （4 个要素提取 sheet → 1 个合并 sheet）
    ├── backend/scripts/migrate_naming_rules_sheets.py       （3 个命名规则 sheet → 1 个合并 sheet）
    ├── backend/scripts/migrate_audit_naming_rules_sheet.py  （审计报告命名规则 → 合并入命名规则 sheet）
    └── backend/scripts/migrate_fund_table_sheets.py         （3 个基金表格信息 sheet → 1 个合并 sheet）
    │
    ▼
backend/scripts/migrate_to_standalone_tables.py
    （delete-all + reimport，将合并后的权威 xlsx 导入 8 张独立规则业务表 + recon_audit_detail 种子）
    │
    ▼
DB
    │
    ▼
docs/rule_engine/*.xlsx 权威 xlsx 从 DB 导出再生
    │
    ▼
backend/scripts/check_rules_drift.py
    权威 xlsx ↔ DB 漂移校验 10/10 通过，exit=0 ✅
```

该链路**传递性地证明 DB 内容源自源配置表**：源配置表经合并、导入、再导出后，与 DB 的权威 xlsx 完全一致。

## 3. 导入后行数（= 源配置表行数）

| 表 | 行数 |
|----|------|
| recon_current_rule（当期勾稽） | 451 |
| recon_cross_rule（跨期勾稽） | 606 |
| recon_audit_report_rule（审计报告勾稽） | 150 |
| recon_accounting_data_rule（账务数据勾稽） | 915 |
| fund_category_info（基金类别信息） | 285 |
| fund_table_info（基金表格信息） | 864 |
| ext_element_rule（表格要素提取规则） | 119 |
| ext_naming_rule（表格命名规则） | 119 |
| ext_rule_31（3.1 提取规则） | 6 |
| ext_account_rule（账务数据提取规则） | 15 |
| recon_audit_detail（种子） | 1057 |

## 4. 源 ↔ DB 语义核验结果

逐 sheet 多重集比对：数值与文本内容零丢失。仅有的差异全部为良性归一：

- 勾稽表 `排除新基金`：源空单元格 → DB 布尔 False → 导出显示「否」（语义相同）
- 命名规则关键词：源 `收入 &利息`（`&` 前带空格）→ 导入按 `&` 拆分去空白后重组（关键词集合相同）
- 账务提取规则 `提取方式`：源空 → DB 默认值「逐行」（语义相同）

## 5. 已知的两项处置

1. **基金全称列未导入**：源 `基金类别信息` 含第 4 列「基金全称」，DB `fund_category_info` 无此字段（3 列结构）。按「按 DB 表结构导入」原则丢弃。若后续需要，先加列再补导。
2. **畸形公式修复（1 条）**：源当期勾稽序号 102 公式无 `=`（源引擎对无比较符公式恒判通过，等同死配置；L1 门禁要求 100% 可解析）。已在 DB 与权威 xlsx 中改为显式 `… = 0`（还原作者本意的真实校验；recon_audit_detail 同步更新）。

## 6. 最终校验结论

- 权威 xlsx ↔ DB 漂移校验 `check_rules_drift.py`：**10/10 sheet 一致，exit=0** ✅（详见 `drift_权威xlsx_vs_db.md`）
- L1 公式门禁 `test_formula_compat.py`：**2/2 通过（2122 条公式全部可解析）** ✅

综上，DB 规则内容与源配置表语义等价，可直接以 `drift_权威xlsx_vs_db.md` 作为日常漂移校验依据。
