# 设计：field_missing 噪音归因（原文证据法）

日期：2026-08-05
状态：已批准（目标=只消除噪音；信号=原文证据法；存量=自然更替）

## 1. 背景与问题

问题中心（`audit_issue`）51 条问题中 48 条（94%）为 `[提取缺失]`，全部来自通道 U 勾稽结果的 `field_missing` 状态（59 条勾稽行：跨期 53 + 当期 6），淹没了 3 条真正的 `failed` 勾稽不平衡。

`field_missing` 不在 `_RECON_SKIP_STATUSES`（`pass/skipped/formula_parse_failed`，定义于 `channel_u_service`）中，因此全部经 `_reconciliation_results_to_issues()` 进入问题中心（severity=info）。

### 根因（已对本地数据库逐条核实）

系统把两种本质不同的情况混为一个 `field_missing` 状态：

1. **规则对该基金不适用（约 47/59）**：历史报告 run 存在，引擎"历史缺失跳过"守卫（`_filter_rules_for_context` 中 `needed_history.issubset(available_prefixes)` 分支）不触发，但字段在该基金报告中从来不存在：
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
    ├─ split_field_token(token) → (prefix | None, bare_address)
    ├─ extract_search_terms(bare_address) → SearchTerms(table_term, item_terms)
    ├─ normalize_search_text / table_term_variants / field_is_disclosed
    ├─ SearchCorpus / SectionText / 章节定位与空披露判定（locate_section / classify_section）
    └─ attribute_field_missing_results(results, *, self_prefix_tokens,
         history_run_ids, current_run_id, corpus_resolver) → dict 计数（就地改写 results）
         corpus_resolver: Callable[[run_id], SearchCorpus]，由引擎注入，内部按 run_id 缓存

backend/src/fund_extractor/reconciliation/engine.py  (改)
    ├─ ReconciliationEngine.__init__ 新增可选参数
    │     raw_text_resolver: Callable[[str], SearchCorpus] | None = None   # run_id → 检索语料
    └─ reconcile_run：评估循环后、write_reconciliation_results 前做归因改写

backend/app/services/ufa/pg_data_loader.py  (改)
    └─ PostgresDataLoader 新增 load_search_corpus(run_id) -> SearchCorpus
         (ufa_extraction_run.report_id → report.parsed_structure.sections[] 的
          (title, full_text) 配对 + report.raw_text；未归一化，归一化在归因模块内做)

backend/app/services/channel_u_service.py  (改)
    ├─ 构造 ReconciliationEngine 时传入 raw_text_resolver=data_loader.load_search_corpus
    └─ _merge_attribution_stats 合并 current/cross 归因计数 → extract_run.summary
```

设计决策：

1. **归因算法为纯函数**，DB 访问经 `raw_text_resolver` 注入。`reconcile_run_from_rules_dir`、sqlite DataLoader、脚本与现有测试不传 resolver 时行为完全不变（向后兼容）。
2. **改写只发生 `field_missing → skipped` 一个方向**；其余状态及所有稽核判定路径不变。
3. **汇总指标逐字节零变化**（GPT 审核 3.1 已核实）：`_summarize` 原本就把 `field_missing` 计入 `rules_skipped` 桶，改写后 `rules_passed`/`rules_failed`/`rules_skipped`/`final_status` 全部不变。这是"不影响现有稽核逻辑"的结构性保证。改写后的 `skipped` 复用现有管道：`_RECON_SKIP_STATUSES` 已含 `skipped`，问题生成层、导出器天然兼容，零改动。

## 4. 归因算法

对每条 `field_missing` 结果的每个缺失字段 token（如 `去年报_7.4.7.18 其他费用_账户维护费_本年度`）：

**Step 1 — 确定来源报告**（剥离前缀 → 映射 raw_text）：

- 前缀 ∈ 本期自身前缀（`_self_period_prefix_tokens(meta)`，**含季报别名**，如本期为 Q4 时 `{"4季度报", "四季报"}`；GPT 审核 P1——仅用 canonical 会让 `四季报_` 别名落入 prefix_unmapped 保守保留，丧失本期语料归因）或无前缀 → 本期 run；
- 前缀 ∈ 已解析历史前缀（`history_runs` 的 key）→ 对应历史 run；
- 前缀无法映射（防御性分支）→ 保守保留问题，不归因。

**Step 2 — 提取搜索词**（两级）：

- 去前导章节号（`^\d+(\.\d+)*\s*`）→ `其他费用_账户维护费_本年度`；
- 按 `_` 切分：首段为**表级词**（`其他费用` / `报告期末按行业分类的境内股票投资组合`），其余为**条目词**；
- 条目词剔除通用段，**停用表固化如下**（GPT 审核 5.2）：`本年度/上年度/前年度/本期/上期/本年/上年/合计/小计/其中/（份额一/二/…）/（元）/公允价值（元）/公允价值/金额/数量`。停用表与 Step 3 的"去前导通用前缀"表**统一为模块级常量并交叉引用注释**（GPT 审核 二.4），单测共同覆盖，防止两份词表漂移。

**Step 3 — 检索语料与三级判定**（方案三：结构化章节语料 + 空披露识别，取代原"raw_text ∪ 标题"——实证发现标题 union 会把债券基金/FOF 季报中"明确声明未持有"的空章节误判为有披露）：

**语料结构**：`SearchCorpus = (sections, raw_text)`。`sections` 取自 `report.parsed_structure.sections[]` 的 `(title, full_text)` 配对；`raw_text` 为报告全文。语料与搜索词统一归一化：去除全部空白字符、换行、markdown 表格竖线 `|`（实证：raw_text 中表格为 markdown 渲染，如 `| 账户维护费 | 36,000.00 |`）。

**表级词候选变体**（沿用，实证：同一表格在不同报告类型中措辞不同——001071 中报标题为"7.2 报告期末按行业分类的股票投资组合"，无"境内"二字）：

1. 全词；
2. 去前导通用前缀（`报告期末/期末/报告期内/本期`）后的核心词；
3. 核心词去除 `境内/境外`。

**判定顺序（字段级）**：

1. **章节定位**：先用裸地址前导章节号**带边界地**匹配 section 标题（`5.2` 可锚 `5.2 报告期末…`，不得锚 `5.2.1 …`——编号后下一字符不能是数字或 `.`，否则单数字编号如 `6` 会误锚 `6.4.7.8`；PDF 解析产物的 `§5.2.1` 前导视为等价编号，实证 428/4151 章节为 `§` 编号）；未命中再用表级词变体匹配 section 标题，**分层择优**：标题文本（剥编号后）与变体**完全相等** > **前缀命中** > **子串命中**，同层按文档序（对抗审查 A2：防止 `其他费用说明` 抢在 `其他费用` 前命中）。**地域词护栏**：字段地址表级词含 `境内/境外` 时，含对立地域词的候选章节一律拒绝（对抗审查 A3：防止境内字段锚到境外空章节；无地域词的标题不受影响，001071 中报措辞变体仍可达）。注意：章节号跨基金会漂移——012896 的"其他费用"章节号为 7.4.7.19/7.4.7.20 而字段地址写 7.4.7.18，故章节号只做优先锚点，不做唯一依据。
2. **命中章节 → 看 full_text 三级判定**（判定范围 = 命中章节**及其子孙章节**——实证：`5.2 报告期末按行业分类的股票投资组合` 父章节 full_text 为空、内容在 5.2.1/5.2.2，不看子孙会把股票基金的真缺口误判为空披露；无编号标题不扩展子树，退化为单章节判定——实证真无编号章节仅 40/4151 且为封面/目录类）：
   - **空披露**：子树**逐章节**判定——每个章节的 full_text 归一化并剥离脚注段（`注：…`，对抗审查 A5：表格小字"注：—表示不适用"不构成空披露）后，**均为空或短负面声明**（长度 ≤ 30 且含负面模式 `未持有/不适用/未发生/不存在/独立成句的"无"`；长度阈值防止长正文中偶然出现"未持有"误判）→ 字段语义为零/不适用，勾稽无意义 → skip 方向。**禁止合并后判定**（对抗审查 A1：合并会把一个子章节的实质内容稀释进另一个子章节的负面声明，误杀有数据章节）；
   - 任一章节非空且非短负面声明（条目词检索用子树合并语料，条目出现在任一子孙章节即算命中）：
     - 有条目词且任一条目词命中 → **有披露** → 保留（真缺口）；
     - 有条目词但均未命中 → **条目未披露** → skip 方向；
     - 无条目词可判（停用表滤空）→ **保守视为有披露** → 保留（证据不足不 skip，仅负面声明才构成 skip 证据）；
3. **未命中章节或 sections 整体缺失**（实证存在：1 份 2025 年报 sections 为空但 raw_text 完整）→ **退回 raw_text 两级检索**（原算法，**仅当 raw_text 非空时启用**）：表级词变体命中 **且**（无条目词 或 任一条目词命中）→ 有披露；否则无披露 → skip 方向。**sections 非空但定位失败且 raw_text 为空** → 保守保留（`section_not_located`，对抗审查 A4：此时 raw_text 兜底必判无披露，会把"标题措辞完全对不上但确有披露"的字段误 skip）。

**Step 4 — 字段级与行级归因**：

- 字段判定为"有披露"（三级判定第 2 条或 raw_text 兜底命中）→ 该字段为真缺口；
- 整行所有缺失字段均为 skip 方向（无披露 或 空披露）→ 改写 `skipped`：
  - 任一字段为空披露 → `attribution_reason=disclosed_empty`，message 如 `源报告章节「5.2.1 报告期末按行业分类的境内股票投资组合」声明未持有/为空披露，勾稽不适用，跳过`；同行走漏字段同时存在空披露与无披露时，message 并列两种依据；
  - 否则 → `attribution_reason=source_not_disclosed`，message 如 `源报告未披露「账户维护费」，规则不适用，跳过`；
- 任一字段"有披露" → 保持 `field_missing`。

**归因依据写侧结构化**（GPT 审核 二.1、三.2）：**每条经过归因处理的 `field_missing` 行**都在 `ReconciliationResult` 写 `attribution_reason` 枚举字段，与 message 文本并行；`pg_sink` 随 `missing_fields` 一同持久化到 extra。取值语义：

- `source_not_disclosed` / `disclosed_empty` — skip 方向，**改写为 skipped**；
- `prefix_unmapped` / `raw_text_empty` / `token_empty` / `resolver_error` / `section_not_located` — **保守保留**（与 §6 边界表一一对应），标记"这条为什么保留"，便于排查。其中 `raw_text_empty` 的实际语义为"sections 与 raw_text 均空（整个 SearchCorpus 为空）"，保留历史名称不改名（对抗审查 B8）。
- 正常保留（字段确有披露的真缺口）行 `attribution_reason=None`。

读侧（前端筛选、`_reconciliation_results_to_issues` 兜底）由此有结构化数据可读，1.2 闭环。

**代码字段样本**（GPT 审核 2.1，已实证）：`中报_2.1 基金基本情况_下属分级基金的交易代码_（份额一）` → 章节"2.1 基金基本情况"定位命中、full_text 有实质内容但条目词"下属分级基金的交易代码"不存在 → skip，正确。

**算法对现网样本的覆盖**（59 条设计基线 + 116 条新数据均已逐类验证）：

| 案例 | 判定路径 | 归因 |
|---|---|---|
| 债券基金/FOF `5.2.1 股票投资组合`（20 条） | 章节命中，full_text="本基金本报告期末未持有股票。" → 空披露 | skip（`disclosed_empty`） |
| FOF `账户维护费`/`基金转换费收入`（10+ 条） | 章节"其他费用"命中，full_text 有审计费用、无该条目词 → 条目未披露 | skip |
| 单份额基金 `下属分级基金的交易代码`（代码字段缺失） | 章节命中，full_text 无该条目词 | skip |
| 份额后缀 `报告期期初基金份额总额_（份额一）` | 章节 full_text 含条目词 → 有披露 | 保留（真缺口） |
| 007213 `去年报_账户维护费_本年度`（2023 run 确有该字段） | 章节 full_text 含条目词 | 保留（真缺口） |
| 001071 中报 `报告期末按行业分类的股票投资组合`（措辞变体，无"境内"） | 表级词变体 3 命中（章节或 raw_text 兜底均可达） | 保留（措辞变体不误 skip） |

**误判方向安全性**：保守保留分支（前缀无法映射/语料空/词空/resolver 异常/章节定位失败）不变；空披露判定要求"子树逐章节均为短负面声明"（禁止合并后判定，防止实质内容被稀释误杀）+ 脚注剥离 + 地域词护栏，误命中方向仅噪音漏消。剩余固有限制：sections 缺失且 raw_text 缺失该内容（解析层失败）时，归因与提取同样不可见——属解析层问题，另案处理；raw_text 兜底沿用"表级词 AND 条目词"双命中，若章节标题措辞与表级词完全对不上但条目确已披露，存在理论误 skip 面（概率极低，放宽会把"条目出现在别的表"误判有披露，维持现状）；长负面声明（>30 字符，实证库中 21 个含"未持有"章节超限）不判空披露——属漏消方向（安全），后续可按空披露句式扩充另案处理。

## 5. 数据流与接线

`reconcile_run` 内插入点（`engine.py` 评估循环与 `sink.write_reconciliation_results` 之间）：

```
评估循环结束
  → attribute_field_missing_results(results,
      self_prefix_tokens=self._self_period_prefix_tokens(meta),   # 含别名
      history_run_ids={prefix: meta.run_id for prefix, meta in history_runs.items()},
      current_run_id=extract_run_id,
      corpus_resolver=self._raw_text_resolver)   # None → 跳过归因，零行为变化
  → sink.write_reconciliation_results(...)      # 落库即终态
  → _summarize(results)                          # 汇总计数逐字节不变（field_missing 本就在 skipped 桶）
  → ReconciliationSummary(..., attribution=归因计数 dict)
```

**current/cross 计数合并**（GPT 审核 P5）：`run_channel_u` 对 current 与 cross 各调一次 `reconcile_run`，两个 `summary.attribution` 由 `_merge_attribution_stats` 逐项相加合并（全 None 时返回 None），写入 `extract_run.summary["field_missing_attribution"]`。现状跨期 `reconcile_run` 返回值被丢弃，实施时需接住。

- **检索语料解析**：`run_id → ufa_extraction_run.report_id → SearchCorpus(sections=parsed_structure.sections[] 的 (title, full_text), raw_text=report.raw_text)`；归因器内部按 run_id 做 dict 缓存（同一历史报告被多条规则复用）。
- **语料为空的 run 不参与归因**：sections 缺失 **且** raw_text 为空/None 时，其来源字段一律保守保留（防止解析失败把真缺口误消）；仅缺 sections 或仅缺 raw_text 时按 §4 Step 3 的判定顺序正常归因（各自有兜底路径）。
- **可观测性**（GPT 审核 1.3、二.2、三.1）：每次 reconcile_run 结束记一条 log（`scope、field_missing 总数、改写 skipped 数、保留数`），同时把这三个计数写入 `ufa_extraction_run.summary`（现成 JSONB 字段，`channel_u_service` 已有写入先例；`ufa_reconciliation_run` 无 JSON 列，不为其加迁移）。**回传路径**：`ReconciliationSummary` 扩展 `attribution: dict` 字段（含 `field_missing_total/attributed_skipped/retained`，默认 None），由 engine 填充、`channel_u_service` 取出写入 `extract_run.summary`——dataclass 加默认字段，现有消费者零影响。不新增 API（YAGNI）。
- **当期 scope 同样生效**：本期前缀/无前缀 → 本期语料，同一算法覆盖 6 条 current 样本。
- **代码字段缺失**（`_try_code_string_equality` 产出）走同一路径，`missing_fields` 同为字段 token，无需特判。

## 6. 边界与错误处理

| 边界 | 行为 |
|---|---|
| `raw_text_resolver` 为 None（脚本/sqlite/旧测试） | 不归因，行为与现状完全一致 |
| 某 run 语料为空（sections 缺失且 raw_text 空） | 该 run 来源字段保守保留（不 skip，`raw_text_empty`） |
| 某 run 仅缺 sections 或仅缺 raw_text | 按 §4 Step 3 判定顺序走可用语料 + 兜底路径，正常归因 |
| 章节命中且子树逐章节均为空/短负面声明（剥离脚注后 ≤30 字符 + 负面模式） | 空披露 → skip 方向（`disclosed_empty`） |
| sections 非空但章节定位失败且 raw_text 为空 | 保守保留（`section_not_located`，对抗审查 A4） |
| 候选章节标题含与字段地址对立的地域词（境内/境外） | 拒绝该候选，继续匹配（地域词护栏，对抗审查 A3） |
| 章节 full_text 含表格脚注（`注：—表示不适用`） | 负面判定前剥离脚注段，不因注释误判空披露（对抗审查 A5） |
| 前缀无法映射到任何 run | 保守保留（`prefix_unmapped`） |
| token 剥离后无有效条目词 | 章节路径：以章节 full_text 三级判定为准；raw_text 兜底：退化为仅表级词检索；表级词也为空则保守保留（`token_empty`） |
| 一行缺失多字段、分属不同报告 | 逐字段各自归因，全部为 skip 方向（无披露/空披露）才改写 |
| resolver 抛异常 | catch + log warning，该行保持 `field_missing`，不阻断 reconcile run（`resolver_error`） |
| `is_new_fund` 规则 | 评估前已被 `_filter_rules_for_context` skip，不进入归因 |
| 账务勾稽 / 审计报告勾稽（`run_accounting_reconciliation` 等） | **显式 out-of-scope**（GPT 审核 6.2）：该路径不产生 `field_missing` 行（已核实，库中 recon 结果仅 cross/current 两个 scope），归因器只挂在 engine 评估路径上 |
| 存量 48 条噪音问题 | 不清理，随报告重审自然更替（用户已确认） |

**附带小加固（可选，GPT 审核 1.2）**：`_reconciliation_results_to_issues` 中 table lookup 兜底目前解析 `row.message` 文本（`"缺失" in message` → split），而 `pg_sink` 已把 `missing_fields` 结构化持久化到 extra。可在实施时顺手改为优先读结构化字段（几行改动）；不改也不影响本设计正确性（被改写的 skipped 行在早退分支前已返回，不触发该解析）。

## 7. 测试与验证

**单测（纯函数，不碰 DB）**，表驱动：

- 前缀剥离：历史前缀/本期前缀/无前缀；
- 搜索词提取：章节号剥离、**停用表逐条固化断言**（GPT 审核 5.2）、份额后缀、单位；
- 语料归一化：markdown 竖线、换行、空白；
- 表级词变体：全词/去前缀核心词/去"境内"（001071 中报措辞变体用例，GPT 审核 2.2）；
- **章节定位**：章节号精确锚定；章节号漂移（地址 7.4.7.18 vs 章节 7.4.7.20）回退表级词变体匹配；
- **空披露判定**：full_text 空 → 空披露；"本基金本报告期末未持有股票。" → 空披露；长正文含"未持有" → 不判空披露（长度阈值）；full_text 有内容无条目词 → 条目未披露；含条目词 → 有披露；
- **raw_text 兜底**：sections 缺失时表在+条目在→保留；表在+条目不在→skip；表不在→skip；语料全空→保留；
- 代码字段用例：`下属分级基金的交易代码`（GPT 审核 2.1）；
- 行级归因：多字段混合（一真一假→保留；全为 skip 方向→改写；空披露行 reason=disclosed_empty）。

**引擎层测试**：fake resolver 注入，`field_missing` 行被改写为 `skipped` 且 message 含依据；**回归不变量固化为专门断言**（GPT 审核 5.1）：resolver=None 时，同一输入的结果与现状逐字节一致。

**属性测试（nice-to-have，GPT 审核 5.3）**：任意 field_missing 行，若其缺失字段在对应 run 的 store 中本就不存在且语料检索不命中，则必被改写——不阻塞实施。

**回归验证**：`test_ufa_reconciliation_engine.py`、`test_channel_u_service.py`、`test_recon_pass_rate_improvement.py` 等现有套件全部通过且不修改断言——证明 pass/failed 判定零影响。

**重跑验证（实证闭环）**：实现对 007213、012896 相关报告重跑通道 U，核验：

- `field_missing` 大幅下降（设计基线 59 条 → 个位数；新数据 116 条 → 预期保留约 20 条真缺口，以干跑脚本实测为准）；
- 3 条真 `failed` 结果不变；
- 5.2.1 类行的改写依据为 `disclosed_empty`（章节声明未持有），而非字符串碰巧缺席；
- 问题中心 `[提取缺失]` 不再出现"债券基金缺股票投资组合"类噪音。

## 8. 不做的事（YAGNI）

- 不清理存量噪音问题、不写 backfill 脚本；
- 不改问题中心前端展示/分组；
- 不治理 partial 提取 run 的覆盖率（另案）；
- 不改 `_missing_collection_table_issues` 的表级判定逻辑（本设计只作用于字段级 `field_missing`）。
