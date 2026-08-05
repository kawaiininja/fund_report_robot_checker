# 设计：field_missing 噪音归因（原文证据法）

日期：2026-08-05
状态：已批准（目标=只消除噪音；信号=原文证据法；存量=自然更替）

## 1. 背景与问题

问题中心（`audit_issue`）51 条问题中 48 条（94%）为 `[提取缺失]`，全部来自通道 U 勾稽结果的 `field_missing` 状态（59 条勾稽行：跨期 53 + 当期 6），淹没了 3 条真正的 `failed` 勾稽不平衡。

`field_missing` 不在 `_RECON_SKIP_STATUSES`（`pass/skipped/formula_parse_failed`，见 `channel_u_service.py:433`）中，因此全部经 `_reconciliation_results_to_issues()` 进入问题中心（severity=info）。

### 根因（已对本地数据库逐条核实）

系统把两种本质不同的情况混为一个 `field_missing` 状态：

1. **规则对该基金不适用（约 47/59）**：历史报告 run 存在，引擎"历史缺失跳过"守卫（`engine.py:598`）不触发，但字段在该基金报告中从来不存在：
   - 债券基金 007213、FOF 012896 的所有季报/年报提取 run 中 `5.2.1 股票投资组合` 字段数为 0（源报告无此表）；
   - 012896 三期年报 run 各 1800+ 字段，`账户维护费`/`基金转换费收入` 字段数为 0（该基金无此费用行）；
   - 代码字段跨期缺失（007213，10 条）：历史 run 无对应代码字段。
2. **份额后缀不匹配（6 条当期）**：单份额基金提取结果无 `（份额一）` 后缀字段，规则却引用带后缀地址（数据在报告中存在，属提取寻址问题）。
3. **真提取缺口（个案）**：007213 的 2023 年报 run 确有 `7.4.7.18 账户维护费_本年度` 但仍报缺失。

### 治理目标（已与用户确认）

- **只消除噪音**：把"源报告无此披露项"的伪缺失归因为 `skipped`，不进问题中心；真缺口（源报告有披露但没提取到）保留为 `field_missing` 照常进问题中心。
- **不对现有正确稽核逻辑产生负面影响**：`pass/failed/evaluation_failed` 判定、tolerance、子集口径等路径零触碰。
- **存量 48 条噪音问题不清理**，随报告重审自然更替。

## 2. 方案总览（方案 1：引擎评估后归因）

在 `ReconciliationEngine.reconcile_run` 评估完成后、结果写入 sink 前，对 `field_missing` 行做原文证据归因：缺失字段的标签在来源报告的 `raw_text` 中检索不到 → 该字段"源报告无披露"；整行所有缺失字段都无披露 → 改写为 `skipped`；任一字段有披露 → 保持 `field_missing`。

## 3. 架构与组件

```
backend/src/fund_extractor/reconciliation/missing_field_attribution.py  (新增，纯函数，无 DB)
    ├─ strip_field_prefix(token, known_prefixes) → (prefix | None, bare_address)
    ├─ extract_search_terms(bare_address) → SearchTerms(table_term, item_terms)
    └─ attribute_missing_fields(missing_fields, raw_text_of) → Attribution
         raw_text_of: Callable[[field_token], str | None] 由调用方按前缀映射提供

backend/src/fund_extractor/reconciliation/engine.py  (改)
    ├─ ReconciliationEngine.__init__ 新增可选参数
    │     raw_text_resolver: Callable[[str], str] | None = None   # run_id → raw_text
    └─ reconcile_run：评估循环后、write_reconciliation_results 前做归因改写

backend/app/services/ufa/pg_data_loader.py  (改)
    └─ PostgresDataLoader 新增 load_raw_text(run_id) -> str
         (ufa_extraction_run.report_id → report.raw_text or "")

backend/app/services/channel_u_service.py  (改)
    └─ 构造 ReconciliationEngine 时传入 raw_text_resolver=data_loader.load_raw_text
```

设计决策：

1. **归因算法为纯函数**，DB 访问经 `raw_text_resolver` 注入。`reconcile_run_from_rules_dir`、sqlite DataLoader、脚本与现有测试不传 resolver 时行为完全不变（向后兼容）。
2. **改写只发生 `field_missing → skipped` 一个方向**；其余状态及所有稽核判定路径不变。
3. 改写后的 `skipped` 复用现有管道：`_RECON_SKIP_STATUSES` 已含 `skipped`，问题生成层、导出器、`_summarize` 统计天然兼容，零改动。

## 4. 归因算法

对每条 `field_missing` 结果的每个缺失字段 token（如 `去年报_7.4.7.18 其他费用_账户维护费_本年度`）：

**Step 1 — 确定来源报告**（剥离前缀 → 映射 raw_text）：

- 前缀 ∈ 本期自身前缀（`_self_period_canonical_prefixes(meta)`）或无前缀 → 本期 run；
- 前缀 ∈ 已解析历史前缀（`history_runs` 的 key）→ 对应历史 run；
- 前缀无法映射（防御性分支）→ 保守保留问题，不归因。

**Step 2 — 提取搜索词**（两级）：

- 去前导章节号（`^\d+(\.\d+)*\s*`）→ `其他费用_账户维护费_本年度`；
- 按 `_` 切分：首段为**表级词**（`其他费用` / `报告期末按行业分类的境内股票投资组合`），其余为**条目词**；
- 条目词剔除通用段（最小停用表）：`本年度/上年度/前年度/本期/上期/合计/小计/其中/（份额X）/（元）` 等。

**Step 3 — 两级原文检索**：字段判定"源报告有披露" ⟺ 表级词 ∈ raw_text **且**（无条目词 或 任一条目词 ∈ raw_text）。

**Step 4 — 行级归因**：

- 所有缺失字段均"无披露" → 整行改写 `skipped`，message 注明依据，如 `源报告未披露「账户维护费」，规则不适用，跳过`；
- 任一字段"有披露" → 保持 `field_missing`。

**算法对现网 59 条样本的覆盖**（设计阶段已逐条验证）：

| 案例 | 检索结果 | 归因 |
|---|---|---|
| 债券基金 `5.2.1 股票投资组合`（16 条） | 表级词不在原文 | skip |
| FOF `账户维护费`/`基金转换费收入`（10+ 条） | 表级词在、条目词不在 | skip |
| 单份额基金 `下属分级基金的交易代码`（代码字段缺失） | 条目词不在 | skip |
| 份额后缀 `报告期期初基金份额总额_（份额一）`（6 条当期） | 表+条目词都在 | 保留（真缺口） |
| 007213 `去年报_账户维护费_本年度`（2023 run 确有该字段） | 条目词在原文 | 保留（真缺口） |

**误判方向安全性**：检索词偏宽 → 误命中 → 仅噪音漏消（保留问题）；绝不把"原文确有披露但没提取到"的真缺口误 skip（字段不在原文则本无可提取之物）。

## 5. 数据流与接线

`reconcile_run` 内插入点（`engine.py` 评估循环与 `sink.write_reconciliation_results` 之间）：

```
评估循环结束
  → attribute_field_missing_results(results,
      self_canonical=self._self_period_canonical_prefixes(meta),
      history_runs=history_runs,               # prefix → ExtractionRunMeta（含 run_id）
      current_run_id=extract_run_id,
      raw_text_resolver=self._raw_text_resolver)   # None → 原样返回，零行为变化
  → sink.write_reconciliation_results(...)      # 落库即终态
  → _summarize(results)                          # skipped 计数自然包含被改写行
```

- **raw_text 解析**：`run_id → ufa_extraction_run.report_id → report.raw_text`；归因器内部按 run_id 做 dict 缓存（同一历史报告被多条规则复用）。
- **raw_text 为空/None 的 run 不参与归因**：其来源字段一律保守保留（防止解析失败把真缺口误消）。
- **当期 scope 同样生效**：本期前缀/无前缀 → 本期 raw_text，同一算法覆盖 6 条 current 样本。
- **代码字段缺失**（`_try_code_string_equality` 产出）走同一路径，`missing_fields` 同为字段 token，无需特判。

## 6. 边界与错误处理

| 边界 | 行为 |
|---|---|
| `raw_text_resolver` 为 None（脚本/sqlite/旧测试） | 不归因，行为与现状完全一致 |
| 某 run 的 raw_text 为空 | 该 run 来源字段保守保留（不 skip） |
| 前缀无法映射到任何 run | 保守保留 |
| token 剥离后无有效条目词 | 退化为仅表级词检索；表级词也为空则保守保留 |
| 一行缺失多字段、分属不同报告 | 逐字段各自归因，全部无披露才 skip |
| resolver 抛异常 | catch + log warning，该行保持 `field_missing`，不阻断 reconcile run |
| `is_new_fund` 规则 | 评估前已被 `_filter_rules_for_context` skip，不进入归因 |
| 存量 48 条噪音问题 | 不清理，随报告重审自然更替（用户已确认） |

## 7. 测试与验证

**单测（纯函数，不碰 DB）**，表驱动：

- 前缀剥离：历史前缀/本期前缀/无前缀；
- 搜索词提取：章节号剥离、通用段停用、份额后缀、单位；
- 两级检索：表在+条目在→保留；表在+条目不在→skip；表不在→skip；raw_text 空→保留；
- 行级归因：多字段混合（一真一假→保留；全假→skip）。

**引擎层测试**：fake resolver 注入，`field_missing` 行被改写为 `skipped` 且 message 含依据；resolver=None 时结果与现状逐字节一致（回归保护）。

**回归验证**：`test_ufa_reconciliation_engine.py`、`test_channel_u_service.py`、`test_recon_pass_rate_improvement.py` 等现有套件全部通过且不修改断言——证明 pass/failed 判定零影响。

**重跑验证（实证闭环）**：实现对 007213、012896 相关报告重跑通道 U，核验：

- `field_missing` 从 59 条降到个位数（只剩真缺口：份额后缀 6 条 + 007213 账户维护费个案）；
- 3 条真 `failed` 结果不变；
- 问题中心 `[提取缺失]` 不再出现"债券基金缺股票投资组合"类噪音。

## 8. 不做的事（YAGNI）

- 不清理存量噪音问题、不写 backfill 脚本；
- 不改问题中心前端展示/分组；
- 不治理 partial 提取 run 的覆盖率（另案）；
- 不改 `_missing_collection_table_issues` 的表级判定逻辑（本设计只作用于字段级 `field_missing`）。
