# 任务 61：7.4.7.2 交易性金融资产附注表提取修复报告

## 状态
DONE

## 一句话总结
修复了 Channel U / fund_extractor 对 `split_col/split_keyword` 表的期间后缀顺序与多级项目列合并问题，使 7.4.7.2 交易性金融资产的 72 个源 key 全部对齐、current scope 19 条勾稽结论不一致清零。

## 根因
`FieldExtractor` 在两种语义上与源程序（`app_web_v4.py compress_one`）不一致：
1. **期间后缀顺序错误**：`_period_key` 把分段期间放在列名前，生成 `本年度_成本`；源程序及 golden key 要求 `成本本年度`。
2. **未合并多级项目列**：7.4.7.2 实际表格有 6 列（A=大类、B=子类、C-F=数据），而 DB 规则 `total_cols=5`、`data_start_col=B`。源程序通过 `merge_ab_columns` 把 A+B 合并为项目列后再提取；目标侧未做此处理，导致：
   - 项目名只剩 `债券`，缺失 `债券交易所市场/债券银行间市场`。
   - 把 B 列（子类）当成数据列，产生 `列6` 与列错位（如 `公允价值` 取到 `应计利息` 的值）。

## 修复内容
只修改目标代码，未改源项目。

### 修改文件
- `backend/src/fund_extractor/extraction/field_extractor.py`

### 关键改动
1. `_period_key`：split 表的 period 由 `f"{segment_period}_{column_name}"` 改为 `f"{column_name}{segment_period}"`，与源 key 形态一致。
2. 新增 `_extra_item_columns`：对 `split_col/split_keyword` 表，若实际列数大于规则 `total_cols`，把差额视为项目层级列。
3. `_resolve_item`：当存在额外项目列时，把 `item_col` 后连续多列直接拼接（去重、无下划线），复现源 `merge_ab_columns` 语义。
4. `extract`/`_extract_segment`：使用 `effective_data_start = data_start + extra_item_cols` 提取数据，保持 `source_col` 指向原始列坐标。

该修复不硬编码 7.4.7.2，对所有走 `split_col/split_keyword` 且列数超规则的表生效。

## 本地验证

### 1. 目标 harness 提取
```bash
cd backend
PARITY_PASSWORD=admin123 PYTHONPATH=. python scripts/parity/target_harness.py \
  --annual "《000072_华安稳健回报混合型证券投资基金2025年年度报告》.docx" \
  --audit "华安_F000072-02_华安稳健回报_年审报告_20251231.docx" \
  --period-end 2025-12-31 --fund-code 000072 --fund-name 华安稳健回报 \
  --out /tmp/target_after_fix.json
```
结果：`extraction=2591 keys, recon=968 rules`

### 2. 7.4.7.2 源 key 对齐检查
```python
src_7472 = {k: v for k, v in src['extraction'].items() if '7.4.7.2' in k}
tgt_7472 = {k: v for k, v in tgt['extraction'].items() if '7.4.7.2' in k}
```
- 源 key 数：72
- 目标 key 数：72
- 缺失：0
- 数值不一致：0（仅有 raw 字符串格式差异，如 `'-'` vs `'0'`，数值相同）

### 3. 比对报告
```bash
PYTHONPATH=. python scripts/parity/compare_parity.py \
  docs/migration/parity/source_golden_华安2025_v1.json \
  /tmp/target_after_fix.json --out /tmp/report_after.md
```
- 勾稽结论不一致：**0 条**（修复前 19 条）
- 报告总结论：`待确认`（其余 scope 的字段差异不在本次任务范围内）

### 4. 测试
```bash
python -m pytest tests/test_field_extractor.py tests/test_audit_extraction_golden.py \
  tests/test_compare_parity.py tests/test_formula_compat.py tests/test_account_extraction_golden.py -q
```
结果：**全部通过**（30 passed）。

全仓测试（排除 collection 错误的 `test_channel_u_e2e.py`）：29 failed、8 errors，均为历史 PG/env 相关基线失败，未引入新失败。

## 提交
```
fix(extract): split_col/split_keyword 表期间后缀与多级项目列合并
```

## 疑虑
- 该修复依赖“split 表实际列数 > total_cols 时差值即项目层级列”这一启发式规则。当前 DB 中仅 7.4.7.2/6.4.7.2 年报/中报规则符合此模式，未发现副作用；若未来出现因数据列扩展导致的列数超标，可能误判。可考虑在规则表中显式配置 `item_end_col` 以替代启发式。

---

# 代码审查后修复（追加）

## 审查问题
针对 commit `0f895f9` 的 `backend/src/fund_extractor/extraction/field_extractor.py` 进行代码审查，发现以下问题并全部处理：
1. **缺单测**：`FieldExtractor` 的 split 表项目层级合并、期间后缀顺序、常规 split 表行为、total_cols 匹配等场景无单测覆盖。
2. **启发式护栏不足**：`_extra_item_columns` 仅按“实际列数 - total_cols”推断项目层级列，可能在数据列扩展或拖尾空单元格时误判。
3. **表头判断使用合并后项目名**：`_extract_segment` 用合并后的 `item`（如 `项目成本`）判断是否在 `_HEADER_ITEMS` 中，可能绕过过滤。
4. **`_period_key` generic 分支顺序不一致**：`列N` 分支生成 `本年度_列6`，与主分支 `列名+期间` 顺序不统一。

## 修复内容

### 修改文件
- `backend/src/fund_extractor/extraction/field_extractor.py`
- `backend/tests/test_field_extractor.py`

### 关键改动
1. **新增单测**（`backend/tests/test_field_extractor.py`）：
   - `TestSplitTableItemHierarchy`：构造 A/B 两级项目 + C-F 数据的合成表格，断言产出 key 含合并项目名（如 `债券交易所市场`）与正确期间后缀（`成本本年度`/`公允价值上年度`），且无 `列6` 等未命名列 key。
   - `TestHeuristicGuardrail`：覆盖 `total_cols` 匹配、标签列合并、空单元格拖尾拒绝、稀疏数据列拒绝、完整提取回退等场景。
   - `TestHeaderFilter`：验证表头过滤使用合并前 `row[item_col]`，避免 `项目成本` 绕过过滤。
   - `TestPeriodKey`：直接断言期间后缀顺序为 `列名+期间`，generic 分支统一为 `列N+期间`。
2. **启发式护栏**（`_extra_item_columns`）：
   - 仅对 `split_col/split_keyword` 表且 `actual_cols > total_cols` 时进入启发式。
   - 新增数据行（`rows >= item_start`）校验：候选层级列需过半数数据行非空，且非空单元格中过半数为非数值文本。
   - 不满足条件时返回 0，按原逻辑处理，避免把数值数据列或空列误判为项目层级。
   - 代码注释中写明启发式依据，并指出未来应在规则表 schema 中显式配置 `item_end_col` 以替代启发式。
3. **表头判断修复**（`_extract_segment`）：
   - 同时读取 `raw_item = row[item_col]` 与合并后的 `item`。
   - 表头过滤使用 `raw_item in _HEADER_ITEMS`，列名重复过滤仍使用合并后的 `item in col_name_set`。
4. **generic 分支统一**（`_period_key`）：
   - 无列名且多数据列时，由 `f"{segment_period}_列{col_idx + 1}"` 改为 `f"列{col_idx + 1}{segment_period}"`，与主分支顺序一致。

## 本地验证

### 1. 指定测试
```bash
cd backend
python -m pytest tests/test_field_extractor.py tests/test_compare_parity.py tests/test_formula_compat.py -q
```
结果：**38 passed**。

### 2. Golden 测试
```bash
python -m pytest tests/test_audit_extraction_golden.py tests/test_account_extraction_golden.py -q
```
结果：**10 passed**。

### 3. 相关回归
```bash
python -m pytest tests/test_field_extractor.py tests/test_compare_parity.py tests/test_formula_compat.py \
  tests/test_audit_extraction_golden.py tests/test_account_extraction_golden.py tests/test_audit_extract.py \
  tests/test_account_extractor.py tests/test_extraction_pipeline.py tests/test_extractor_naming_integration.py \
  tests/test_audit_recon.py tests/test_accounting_recon.py -q
```
结果：**92 passed**，无新增失败。

## 提交
```
fix(extract): 补充 FieldExtractor split 表单测并加固项目层级启发式
```

## 疑虑
- `_is_numeric_text` 仅做简单清洗后 `float()` 判断，对极特殊文本（如带中文数字、科学计数法 E  notation、括号负数）可能分类不准；但当前场景用于区分“交易所市场”类标签与“123.45”类数据，足够安全。
- 启发式仍依赖列数差值，未来应在规则表中增加 `item_end_col` 以彻底消除误判空间。
