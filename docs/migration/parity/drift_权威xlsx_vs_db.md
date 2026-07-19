# 规则导入与漂移校验首跑报告（2026-07-19）

**背景**：P5 比对的地基是规则三方一致（源配置表 ↔ 权威 xlsx ↔ DB）。首跑发现
源配置表为更新版本（当期 源451/DB280、跨期 源606/DB922 等，详见
`drift_权威xlsx_vs_db_修复前.md`），用户决定：
**以源配置表为最新版规则，按 DB 表结构导入 DB**。

## 执行流水线

1. DB 快照：`pg_dump --data-only`（规则表）→ `/tmp/p5_rules_import/db_snapshot_20260719.sql`
2. 源配置表 4 个 xlsx 副本跑合并迁移脚本（要素/命名/审计命名/基金表格 4 个拆分 sheet 合并器）
3. 勾稽规则表表头 `报告类型` → `适用报告类型`（对齐 DB 列映射）
4. 覆盖 `docs/rule_engine/` 权威 xlsx → 跑 `migrate_to_standalone_tables.py`（清空重导）
5. 补导 `ext_account_rule`（15 条，迁移脚本未覆盖）与 `recon_audit_detail` 种子（1057 条）
6. 权威 xlsx 从 DB 导出重生（保证表头与 DB 导出逐字一致）
7. 漂移校验 + L1 公式门禁复跑

## 导入后行数（= 源配置表行数）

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

## 源↔DB 语义核验结果

逐 sheet 多重集比对：数值与文本内容零丢失。仅有的差异全部为良性归一：

- 勾稽表 `排除新基金`：源空单元格 → DB 布尔 False → 导出显示「否」（语义相同）
- 命名规则关键词：源 `收入 &利息`（& 前带空格）→ 导入按 `&` 拆分去空白后重组（关键词集合相同）
- 账务提取规则 `提取方式`：源空 → DB 默认值「逐行」（语义相同）

## 已知的两项处置

1. **基金全称列未导入**：源 `基金类别信息` 含第 4 列「基金全称」，DB `fund_category_info`
   无此字段（3 列结构）。按「按 DB 表结构导入」原则丢弃。若后续需要，先加列再补导。
2. **畸形公式修复（1 条）**：源当期勾稽序号 102 公式无 `=`（源引擎对无比较符公式
   恒判通过，等同死配置；L1 门禁要求 100% 可解析）。已在 DB 与权威 xlsx 中改为
   显式 `… = 0`（还原作者本意的真实校验；recon_audit_detail 同步更新）。

## 门禁结果

- 漂移校验 `check_rules_drift.py`：**10/10 sheet 一致，exit=0** ✅
- L1 公式门禁 `test_formula_compat.py`：**2/2 通过（2122 条公式全部可解析）** ✅
