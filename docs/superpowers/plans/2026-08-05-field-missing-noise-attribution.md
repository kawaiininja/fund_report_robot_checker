# field_missing 噪音归因（原文证据法）实施计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 把"源报告无此披露项"的伪 `field_missing` 勾稽结果归因为 `skipped`（不进问题中心），真提取缺口保留，消除问题中心 94% 的提取缺失噪音。

**Architecture:** 纯函数归因模块（`fund_extractor.reconciliation.missing_field_attribution`，无 DB）+ 引擎评估后挂载点（`ReconciliationEngine.reconcile_run`，`raw_text_resolver` 可选注入，None 时行为与现状逐字节一致）+ 应用层接线（`PostgresDataLoader.load_search_corpus`、`pg_sink` 持久化 `attribution_reason`、`channel_u_service` 传 resolver 并把归因计数写入 `extract_run.summary`）。

**Tech Stack:** Python 3 / SQLAlchemy / pytest（SQLite 内存库 + 事务回滚）。设计文档：`docs/superpowers/specs/2026-08-05-field-missing-noise-attribution-design.md`。

## Global Constraints

- **单方向改写**：只允许 `field_missing → skipped`；`pass/failed/evaluation_failed/formula_parse_failed` 及其判定逻辑（tolerance、子集口径、代码字段比对）一律不碰。
- **回归不变量**：`ReconciliationEngine` 不传 `raw_text_resolver` 时，输出与现状逐字节一致（固化为 Task 3 的专门测试）。
- **汇总指标零变化**：`_summarize` 本就把 `field_missing` 计入 `rules_skipped` 桶，改写后 `rules_*`/`final_status` 不变——不允许"修复"这个行为。
- 所有 pytest 命令在 `backend/` 目录下运行（`cd backend && python -m pytest ...`）。
- 每个 commit 只 `git add` 本任务列出的文件；工作区存在无关的 frontend 改动，严禁 `git add -A`/`git add .`。
- commit message 遵循仓库惯例：`type(scope): 中文描述`（如 `feat(formula): …`）。
- 误判方向安全：任何不确定分支（前缀无法映射、语料为空、词为空、resolver 异常）一律**保守保留** `field_missing`，不得 skip。

---

### Task 1: 归因纯函数模块——语料归一化与搜索词

**Files:**
- Create: `backend/src/fund_extractor/reconciliation/missing_field_attribution.py`
- Test: `backend/tests/test_missing_field_attribution.py`

**Interfaces:**
- Consumes: 无（纯 stdlib）。
- Produces（后续任务依赖的签名）:
  - `GENERIC_SEGMENTS: frozenset[str]` / `LEADING_GENERIC_PREFIXES: tuple[str, ...]` / `PREFIX_ALIAS_TO_CANONICAL: dict[str, str]`
  - `split_field_token(token: str) -> tuple[str | None, str]` — 返回 (前缀或 None, 裸地址)
  - `extract_search_terms(bare_address: str) -> SearchTerms`（dataclass：`table_term: str`, `item_terms: tuple[str, ...]`）
  - `normalize_search_text(text: str) -> str`
  - `table_term_variants(table_term: str) -> list[str]`
  - `field_is_disclosed(terms: SearchTerms, corpus_norm: str) -> bool`

- [ ] **Step 1: 写失败测试**

创建 `backend/tests/test_missing_field_attribution.py`：

```python
"""field_missing 归因纯函数测试（表驱动，不碰 DB）。"""

from fund_extractor.reconciliation.missing_field_attribution import (
    SearchTerms,
    extract_search_terms,
    field_is_disclosed,
    normalize_search_text,
    split_field_token,
    table_term_variants,
)


class TestSplitFieldToken:
    def test_history_alias_prefix(self):
        assert split_field_token("去年报_7.4.7.18 其他费用_账户维护费_本年度") == (
            "去年报",
            "7.4.7.18 其他费用_账户维护费_本年度",
        )

    def test_history_canonical_prefix(self):
        assert split_field_token("4季度报_5.2.1 表_合计") == ("4季度报", "5.2.1 表_合计")

    def test_self_alias_prefix(self):
        assert split_field_token("四季报_6 开放式基金份额变动_合计") == (
            "四季报",
            "6 开放式基金份额变动_合计",
        )

    def test_no_prefix(self):
        assert split_field_token("7.1 资产负债表_股票投资_本年度") == (
            None,
            "7.1 资产负债表_股票投资_本年度",
        )

    def test_prefix_inside_address_not_stripped(self):
        # 前缀必须出现在 token 开头才剥离
        assert split_field_token("7.1 去年报_字段") == (None, "7.1 去年报_字段")


class TestExtractSearchTerms:
    def test_strips_section_number_and_generic_segments(self):
        terms = extract_search_terms("7.4.7.18 其他费用_账户维护费_本年度")
        assert terms.table_term == "其他费用"
        assert terms.item_terms == ("账户维护费",)

    def test_table_only_after_stopwords(self):
        terms = extract_search_terms(
            "5.2.1 报告期末按行业分类的境内股票投资组合_合计_公允价值（元）"
        )
        assert terms.table_term == "报告期末按行业分类的境内股票投资组合"
        assert terms.item_terms == ()

    def test_share_suffix_dropped(self):
        terms = extract_search_terms("6 开放式基金份额变动_报告期期初基金份额总额_（份额一）")
        assert terms.table_term == "开放式基金份额变动"
        assert terms.item_terms == ("报告期期初基金份额总额",)

    def test_all_generic_item_segments(self):
        terms = extract_search_terms("8.1 期末基金资产组合情况_权益投资_金额")
        assert terms.table_term == "期末基金资产组合情况"
        assert terms.item_terms == ("权益投资",)

    def test_empty_address(self):
        assert extract_search_terms("") == SearchTerms("", ())
        assert extract_search_terms("7.4.7") == SearchTerms("", ())


class TestNormalizeSearchText:
    def test_strips_whitespace_and_markdown_pipes(self):
        assert normalize_search_text("| 账户维护费 | 36,000.00 |\n其他") == "账户维护费36,000.00其他"

    def test_none_and_empty(self):
        assert normalize_search_text("") == ""
        assert normalize_search_text(None) == ""


class TestTableTermVariants:
    def test_full_term_only_when_no_prefix_no_region(self):
        assert table_term_variants("其他费用") == ["其他费用"]

    def test_strips_leading_generic_prefix(self):
        variants = table_term_variants("报告期末按行业分类的境内股票投资组合")
        assert variants[0] == "报告期末按行业分类的境内股票投资组合"
        assert "按行业分类的境内股票投资组合" in variants

    def test_strips_region_marker(self):
        variants = table_term_variants("报告期末按行业分类的境内股票投资组合")
        assert "按行业分类的股票投资组合" in variants

    def test_no_duplicate_variants(self):
        variants = table_term_variants("期末基金资产组合情况")
        assert len(variants) == len(set(variants))


class TestFieldIsDisclosed:
    def test_table_and_item_hit(self):
        corpus = normalize_search_text("7.4.7.18 其他费用 | 账户维护费 | 100 |")
        assert field_is_disclosed(SearchTerms("其他费用", ("账户维护费",)), corpus) is True

    def test_table_hit_item_miss(self):
        corpus = normalize_search_text("7.4.7.18 其他费用 | 审计费用 | 100 |")
        assert field_is_disclosed(SearchTerms("其他费用", ("账户维护费",)), corpus) is False

    def test_table_miss(self):
        corpus = normalize_search_text("7.4.7.18 其他费用 | 账户维护费 | 100 |")
        assert field_is_disclosed(
            SearchTerms("报告期末按行业分类的境内股票投资组合", ()), corpus
        ) is False

    def test_variant_hit_wording_without_region(self):
        # 001071 中报实证：标题为「报告期末按行业分类的股票投资组合」（无"境内"）
        corpus = normalize_search_text("7.2 报告期末按行业分类的股票投资组合 44")
        assert field_is_disclosed(
            SearchTerms("报告期末按行业分类的境内股票投资组合", ()), corpus
        ) is True

    def test_region_variant_does_not_cross_match(self):
        # 变体 3 不得命中"境外"表（连续子串语义）
        corpus = normalize_search_text("报告期末按行业分类的境外股票投资组合")
        assert field_is_disclosed(
            SearchTerms("报告期末按行业分类的境内股票投资组合", ()), corpus
        ) is False

    def test_empty_table_term_conservative_keep(self):
        assert field_is_disclosed(SearchTerms("", ()), "任何语料") is True

    def test_empty_corpus(self):
        assert field_is_disclosed(SearchTerms("其他费用", ("账户维护费",)), "") is False
```

- [ ] **Step 2: 跑测试确认全部失败**

Run: `cd backend && python -m pytest tests/test_missing_field_attribution.py -v`
Expected: 全部 FAIL（`ModuleNotFoundError`）

- [ ] **Step 3: 实现模块**

创建 `backend/src/fund_extractor/reconciliation/missing_field_attribution.py`：

```python
"""field_missing 归因（原文证据法）：判定缺失字段在源报告中是否有披露。

纯函数模块，无 DB 访问。检索语料由调用方以字符串形式提供。

误判方向约定：任何不确定情形（空前缀/空语料/空搜索词）由调用方保守保留，
本模块仅在证据充分时返回 "无披露"。
"""

from __future__ import annotations

import re
from dataclasses import dataclass

# 条目词通用段停用表（GPT 审核 5.2 固化）。
# 与下方 LEADING_GENERIC_PREFIXES 互有重叠是有意的：前者作用于 "_" 切分后的
# 条目段，后者作用于表级词的开头；修改任一张表时同步检查另一张（审核 二.4）。
GENERIC_SEGMENTS = frozenset({
    "本年度", "上年度", "前年度", "本期", "上期", "本年", "上年",
    "合计", "小计", "其中",
    "（元）", "公允价值（元）", "公允价值", "金额", "数量",
})

# 表级词前导通用前缀（用于生成检索变体 2）
LEADING_GENERIC_PREFIXES = ("报告期末", "期末", "报告期内", "本期")

# 公式前缀 → 引擎 canonical 前缀。
# 与 engine.ReconciliationEngine.CROSS_PERIOD_PREFIX_ALIASES 保持一致（审核 二.4）；
# 另含 canonical 自身的恒等映射，供 split/映射统一查表。
PREFIX_ALIAS_TO_CANONICAL = {
    "去年报": "去年年报",
    "前年报": "前年年报",
    "四季报": "4季度报",
    "三季报": "3季度报",
    "二季报": "2季度报",
    "一季报": "1季度报",
    "去年年报": "去年年报",
    "前年年报": "前年年报",
    "中报": "中报",
    "4季度报": "4季度报",
    "3季度报": "3季度报",
    "2季度报": "2季度报",
    "1季度报": "1季度报",
}

_SHARE_SUFFIX_RE = re.compile(r"^（份额[一二三四五六七八九十]）$")
_SECTION_NO_RE = re.compile(r"^\d+(\.\d+)*\s*")
_WS_PIPE_RE = re.compile(r"[\s|]+")


@dataclass(frozen=True)
class SearchTerms:
    table_term: str
    item_terms: tuple[str, ...]


def split_field_token(token: str) -> tuple[str | None, str]:
    """剥离字段 token 的跨期/本期前缀，返回 (prefix, 裸地址)。"""
    for prefix in sorted(PREFIX_ALIAS_TO_CANONICAL, key=len, reverse=True):
        if token.startswith(prefix + "_"):
            return prefix, token[len(prefix) + 1:]
    return None, token


def extract_search_terms(bare_address: str) -> SearchTerms:
    """裸地址 → 两级搜索词：首段为表级词，其余非通用段为条目词。"""
    text = _SECTION_NO_RE.sub("", bare_address or "").strip()
    segments = [s.strip() for s in text.split("_") if s.strip()]
    if not segments:
        return SearchTerms("", ())
    item_terms = tuple(s for s in segments[1:] if not _is_generic_segment(s))
    return SearchTerms(segments[0], item_terms)


def normalize_search_text(text: str | None) -> str:
    """归一化检索语料/搜索词：去全部空白与 markdown 表格竖线。"""
    return _WS_PIPE_RE.sub("", text or "")


def table_term_variants(table_term: str) -> list[str]:
    """表级词检索变体：全词 → 去前导通用前缀 → 核心词去「境内/境外」。"""
    variants: list[str] = []
    core = table_term
    for prefix in LEADING_GENERIC_PREFIXES:
        if core.startswith(prefix) and len(core) > len(prefix):
            core = core[len(prefix):]
            break
    no_region = core.replace("境内", "").replace("境外", "")
    for candidate in (table_term, core, no_region):
        if candidate and candidate not in variants:
            variants.append(candidate)
    return variants


def field_is_disclosed(terms: SearchTerms, corpus_norm: str) -> bool:
    """字段是否"源报告有披露"。

    表级词命中 且（无条目词 或 任一条目词命中）→ True。
    空表级词无法判定，保守返回 True（调用方据此保留问题）。
    corpus_norm 必须已经过 normalize_search_text。
    """
    if not terms.table_term:
        return True
    if not corpus_norm:
        return False
    table_hit = any(
        normalize_search_text(variant) in corpus_norm
        for variant in table_term_variants(terms.table_term)
    )
    if not table_hit:
        return False
    if not terms.item_terms:
        return True
    return any(
        normalize_search_text(item) in corpus_norm for item in terms.item_terms
    )


def _is_generic_segment(segment: str) -> bool:
    return segment in GENERIC_SEGMENTS or bool(_SHARE_SUFFIX_RE.fullmatch(segment))
```

- [ ] **Step 4: 跑测试确认全部通过**

Run: `cd backend && python -m pytest tests/test_missing_field_attribution.py -v`
Expected: 全部 PASS

- [ ] **Step 5: Commit**

```bash
git add backend/src/fund_extractor/reconciliation/missing_field_attribution.py backend/tests/test_missing_field_attribution.py
git commit -m "feat(formula): field_missing 归因纯函数模块（语料归一化/两级搜索词/表级词变体）"
```

---

### Task 2: 行级归因器 + `ReconciliationResult.attribution_reason`

**Files:**
- Modify: `backend/src/fund_extractor/reconciliation/models.py`（`ReconciliationResult` 加字段）
- Modify: `backend/src/fund_extractor/reconciliation/missing_field_attribution.py`（追加行级函数）
- Test: `backend/tests/test_missing_field_attribution.py`（追加测试类）

**Interfaces:**
- Consumes: Task 1 全部函数；`ReconciliationResult`（`models.py`，dataclass，含 `status/missing_fields/message`）。
- Produces:
  - `REASON_SOURCE_NOT_DISCLOSED / REASON_PREFIX_UNMAPPED / REASON_RAW_TEXT_EMPTY / REASON_TOKEN_EMPTY / REASON_RESOLVER_ERROR: str`
  - `attribute_field_missing_results(results, *, self_prefix_tokens, history_run_ids, current_run_id, corpus_resolver) -> dict`（就地改写 results；返回 `{"field_missing_total": int, "attributed_skipped": int, "retained": int}`）
  - `ReconciliationResult.attribution_reason: str | None = None`

- [ ] **Step 1: 写失败测试**

在 `backend/tests/test_missing_field_attribution.py` 末尾追加：

```python
from decimal import Decimal

from fund_extractor.reconciliation.missing_field_attribution import (
    REASON_RAW_TEXT_EMPTY,
    REASON_SOURCE_NOT_DISCLOSED,
    attribute_field_missing_results,
)
from fund_extractor.reconciliation.models import ReconciliationResult


def _missing_result(formula: str, missing: list[str]) -> ReconciliationResult:
    return ReconciliationResult(
        formula=formula,
        status="field_missing",
        left_value=Decimal("0"),
        right_value=Decimal("0"),
        missing_fields=missing,
    )


class TestAttributeFieldMissingResults:
    def test_all_fields_undisclosed_flips_to_skipped(self):
        result = _missing_result(
            "7.4.7.2 交易性金融资产_股票_公允价值本年度 = 去年报_7.4.7.18 其他费用_账户维护费_本年度",
            ["去年报_7.4.7.18 其他费用_账户维护费_本年度"],
        )
        corpora = {"run-hist": "7.4.7.18 其他费用 | 审计费用 | 100 |"}
        stats = attribute_field_missing_results(
            [result],
            self_prefix_tokens=set(),
            history_run_ids={"去年年报": "run-hist"},
            current_run_id="run-cur",
            corpus_resolver=corpora.get,
        )
        assert result.status == "skipped"
        assert result.attribution_reason == REASON_SOURCE_NOT_DISCLOSED
        assert "账户维护费" in result.message
        assert result.missing_fields  # 保留原缺失字段，便于追溯
        assert stats == {"field_missing_total": 1, "attributed_skipped": 1, "retained": 0}

    def test_disclosed_field_is_kept(self):
        result = _missing_result(
            "A = 7.4.7.18 其他费用_账户维护费_本年度",
            ["7.4.7.18 其他费用_账户维护费_本年度"],
        )
        corpora = {"run-cur": "| 账户维护费 | 36,000.00 |"}
        stats = attribute_field_missing_results(
            [result],
            self_prefix_tokens=set(),
            history_run_ids={},
            current_run_id="run-cur",
            corpus_resolver=corpora.get,
        )
        assert result.status == "field_missing"
        assert result.attribution_reason is None
        assert stats == {"field_missing_total": 1, "attributed_skipped": 0, "retained": 1}

    def test_unmapped_prefix_conservative_keep(self):
        # 去年报_ 前缀无对应历史 run（防御分支）→ 保留并标记原因
        result = _missing_result("A = 去年报_X 表_字段", ["去年报_X 表_字段"])
        stats = attribute_field_missing_results(
            [result],
            self_prefix_tokens=set(),
            history_run_ids={},
            current_run_id="run-cur",
            corpus_resolver=lambda rid: "",
        )
        assert result.status == "field_missing"
        assert result.attribution_reason == "prefix_unmapped"
        assert stats["retained"] == 1

    def test_empty_corpus_conservative_keep(self):
        result = _missing_result("A = 去年报_X 表_字段", ["去年报_X 表_字段"])
        stats = attribute_field_missing_results(
            [result],
            self_prefix_tokens=set(),
            history_run_ids={"去年年报": "run-hist"},
            current_run_id="run-cur",
            corpus_resolver=lambda rid: "",
        )
        assert result.status == "field_missing"
        assert result.attribution_reason == REASON_RAW_TEXT_EMPTY

    def test_resolver_error_conservative_keep(self):
        def boom(run_id):
            raise RuntimeError("db down")

        result = _missing_result("A = 去年报_X 表_字段", ["去年报_X 表_字段"])
        stats = attribute_field_missing_results(
            [result],
            self_prefix_tokens=set(),
            history_run_ids={"去年年报": "run-hist"},
            current_run_id="run-cur",
            corpus_resolver=boom,
        )
        assert result.status == "field_missing"
        assert result.attribution_reason == "resolver_error"
        assert stats["retained"] == 1

    def test_self_prefix_uses_current_run_corpus(self):
        result = _missing_result(
            "中报_2.1 基金基本情况_基金主代码_（份额一） = 中报_2.1 基金基本情况_下属分级基金的交易代码_（份额一）",
            ["中报_2.1 基金基本情况_下属分级基金的交易代码_（份额一）"],
        )
        # 本期报告有"基金基本情况"表但无"下属分级基金的交易代码"行 → skip
        corpora = {"run-cur": "2.1 基金基本情况 基金主代码 040008"}
        stats = attribute_field_missing_results(
            [result],
            self_prefix_tokens={"中报"},
            history_run_ids={},
            current_run_id="run-cur",
            corpus_resolver=corpora.get,
        )
        assert result.status == "skipped"
        assert result.attribution_reason == REASON_SOURCE_NOT_DISCLOSED
        assert stats["attributed_skipped"] == 1

    def test_mixed_fields_all_must_be_undisclosed(self):
        # 一个字段无披露、一个字段有披露 → 整行保留
        result = _missing_result(
            "A = B",
            [
                "去年报_7.4.7.18 其他费用_账户维护费_本年度",
                "7.4.7.18 其他费用_审计费用_本年度",
            ],
        )
        corpora = {
            "run-hist": "7.4.7.18 其他费用 | 审计费用 |",  # 历史报告无账户维护费
            "run-cur": "7.4.7.18 其他费用 | 审计费用 |",  # 本期有审计费用（有披露）
        }
        stats = attribute_field_missing_results(
            [result],
            self_prefix_tokens=set(),
            history_run_ids={"去年年报": "run-hist"},
            current_run_id="run-cur",
            corpus_resolver=corpora.get,
        )
        assert result.status == "field_missing"
        assert result.attribution_reason is None
        assert stats == {"field_missing_total": 1, "attributed_skipped": 0, "retained": 1}

    def test_multi_report_fields_all_undisclosed_flips(self):
        # 多字段分属不同历史报告、各自语料均无披露 → 整行 skip（GPT 审核 P8）
        result = _missing_result(
            "A = B",
            [
                "去年报_7.4.7.18 其他费用_账户维护费_本年度",
                "前年报_7.4.7.16 其他收入_基金转换费收入_本年度",
            ],
        )
        corpora = {
            "run-hist1": "7.4.7.18 其他费用 | 审计费用 |",   # 无账户维护费
            "run-hist2": "7.4.7.16 其他收入 | 利息收入 |",   # 无基金转换费收入
        }
        stats = attribute_field_missing_results(
            [result],
            self_prefix_tokens=set(),
            history_run_ids={"去年年报": "run-hist1", "前年年报": "run-hist2"},
            current_run_id="run-cur",
            corpus_resolver=corpora.get,
        )
        assert result.status == "skipped"
        assert result.attribution_reason == REASON_SOURCE_NOT_DISCLOSED
        assert "账户维护费" in result.message and "基金转换费收入" in result.message
        assert stats == {"field_missing_total": 1, "attributed_skipped": 1, "retained": 0}

    def test_empty_table_term_conservative_keep_token_empty(self):
        # token 剥离章节号后无任何有效词 → token_empty 保守保留（GPT 审核 P6）
        result = _missing_result("A = 去年报_7.4.7", ["去年报_7.4.7"])
        stats = attribute_field_missing_results(
            [result],
            self_prefix_tokens=set(),
            history_run_ids={"去年年报": "run-hist"},
            current_run_id="run-cur",
            corpus_resolver=lambda rid: "非空语料，避免误入 raw_text_empty 分支",
        )
        assert result.status == "field_missing"
        assert result.attribution_reason == "token_empty"
        assert stats["retained"] == 1

    def test_non_field_missing_rows_untouched(self):
        failed = ReconciliationResult(formula="A = B", status="failed")
        stats = attribute_field_missing_results(
            [failed],
            self_prefix_tokens=set(),
            history_run_ids={},
            current_run_id="run-cur",
            corpus_resolver=lambda rid: "",
        )
        assert failed.status == "failed"
        assert failed.attribution_reason is None
        assert stats == {"field_missing_total": 0, "attributed_skipped": 0, "retained": 0}
```

- [ ] **Step 2: 跑测试确认失败**

Run: `cd backend && python -m pytest tests/test_missing_field_attribution.py -v`
Expected: 新测试 FAIL（`ImportError: cannot import name 'REASON_RAW_TEXT_EMPTY'` 等）

- [ ] **Step 3: models.py 加字段 + 实现行级归因器**

`backend/src/fund_extractor/reconciliation/models.py`，`ReconciliationResult` 的 `placeholder_fields` 之后追加一个字段：

```python
    placeholder_fields: list[str] = field(default_factory=list)
    # field_missing 归因结果（None=未经归因或正常保留的真缺口）：
    # source_not_disclosed（已改写 skipped）/ prefix_unmapped / raw_text_empty /
    # token_empty / resolver_error（保守保留原因）。
    attribution_reason: str | None = None
```

`backend/src/fund_extractor/reconciliation/missing_field_attribution.py` 末尾追加：

```python
# ---- 行级归因（Task 2） ----

from collections.abc import Callable  # noqa: E402

from ..observability.errors import ReconStatus  # noqa: E402
from .models import ReconciliationResult  # noqa: E402

REASON_SOURCE_NOT_DISCLOSED = "source_not_disclosed"
REASON_PREFIX_UNMAPPED = "prefix_unmapped"
REASON_RAW_TEXT_EMPTY = "raw_text_empty"
REASON_TOKEN_EMPTY = "token_empty"
REASON_RESOLVER_ERROR = "resolver_error"


def attribute_field_missing_results(
    results: list[ReconciliationResult],
    *,
    self_prefix_tokens: set[str],
    history_run_ids: dict[str, str],
    current_run_id: str,
    corpus_resolver: Callable[[str], str],
) -> dict:
    """对 field_missing 行做原文证据归因（就地改写）。

    整行所有缺失字段在各自来源报告语料中均无披露 → 改写 skipped；
    任一字段有披露 → 保持 field_missing（真缺口，attribution_reason=None）；
    不确定分支（前缀无法映射/语料为空/词为空/resolver 异常）→ 保守保留并标记原因。
    返回计数 {"field_missing_total", "attributed_skipped", "retained"}。
    """
    stats = {"field_missing_total": 0, "attributed_skipped": 0, "retained": 0}
    corpus_cache: dict[str, str] = {}

    def _corpus_for(run_id: str) -> str:
        if run_id not in corpus_cache:
            corpus_cache[run_id] = normalize_search_text(corpus_resolver(run_id))
        return corpus_cache[run_id]

    for result in results:
        if result.status != "field_missing" or not result.missing_fields:
            continue
        stats["field_missing_total"] += 1

        keep_reason: str | None = None
        undisclosed_labels: list[str] = []
        for token in result.missing_fields:
            prefix, bare = split_field_token(token)
            if prefix is None or prefix in self_prefix_tokens:
                run_id = current_run_id
            else:
                canonical = PREFIX_ALIAS_TO_CANONICAL.get(prefix, prefix)
                run_id = history_run_ids.get(canonical)
                if run_id is None:
                    keep_reason = keep_reason or REASON_PREFIX_UNMAPPED
                    break
            try:
                corpus = _corpus_for(run_id)
            except Exception:
                keep_reason = keep_reason or REASON_RESOLVER_ERROR
                break
            if not corpus:
                keep_reason = keep_reason or REASON_RAW_TEXT_EMPTY
                break
            terms = extract_search_terms(bare)
            if not terms.table_term:
                keep_reason = keep_reason or REASON_TOKEN_EMPTY
                break
            if field_is_disclosed(terms, corpus):
                keep_reason = None
                undisclosed_labels = []
                break  # 有披露 → 真缺口，整行保留
            label = terms.item_terms[0] if terms.item_terms else terms.table_term
            if label not in undisclosed_labels:
                undisclosed_labels.append(label)
        else:
            # 循环未被 break：全部缺失字段均无披露 → 改写 skipped
            labels = "、".join(undisclosed_labels[:3])
            result.status = ReconStatus.SKIPPED.value
            result.attribution_reason = REASON_SOURCE_NOT_DISCLOSED
            result.message = f"源报告未披露「{labels}」，规则不适用，跳过"
            stats["attributed_skipped"] += 1
            continue

        if keep_reason is not None:
            result.attribution_reason = keep_reason
        stats["retained"] += 1

    return stats
```

- [ ] **Step 4: 跑测试确认全部通过**

Run: `cd backend && python -m pytest tests/test_missing_field_attribution.py -v`
Expected: 全部 PASS（Task 1 + Task 2 共 20+ 条）

- [ ] **Step 5: Commit**

```bash
git add backend/src/fund_extractor/reconciliation/missing_field_attribution.py backend/src/fund_extractor/reconciliation/models.py backend/tests/test_missing_field_attribution.py
git commit -m "feat(formula): 行级归因器 + ReconciliationResult.attribution_reason"
```

---

### Task 3: 引擎接线（resolver 注入 + 汇总回传）与回归不变量

**Files:**
- Modify: `backend/src/fund_extractor/reconciliation/models.py`（`ReconciliationSummary` 加字段）
- Modify: `backend/src/fund_extractor/reconciliation/engine.py`（`__init__` 加参数；`reconcile_run` 评估循环后插入归因；summary 填充）
- Test: `backend/tests/test_field_missing_attribution_engine.py`（新建）

**Interfaces:**
- Consumes: Task 2 的 `attribute_field_missing_results`；`ReconciliationEngine._self_period_prefix_tokens(meta)`（现有私有方法）；`reconcile_run` 内局部变量 `results/meta/history_runs/extract_run_id/scope`。
- Produces:
  - `ReconciliationEngine(..., raw_text_resolver: Callable[[str], str] | None = None)`
  - `ReconciliationSummary.attribution: dict | None = None`（含 `field_missing_total/attributed_skipped/retained`）

- [ ] **Step 1: 写失败测试**

创建 `backend/tests/test_field_missing_attribution_engine.py`：

```python
"""引擎层 field_missing 归因接线测试（PG loader/sink + SQLite 内存库）。"""

from decimal import Decimal

from app.models.models import (
    UFAExtractionRun,
    UFAFieldValue,
    UFAReconciliationResult,
)
from app.services.ufa.pg_data_loader import PostgresDataLoader
from app.services.ufa.pg_sink import PostgresReconciliationSink
from fund_extractor.reconciliation.engine import ReconciliationEngine
from fund_extractor.reconciliation.models import ReconciliationRule

from tests.conftest import seed_fund, seed_report

_LHS = "7.4.7.18 其他费用_审计费用_本年度"
_RHS = "7.4.7.18 其他费用_账户维护费_本年度"
_FORMULA = f"{_LHS} = {_RHS}"


def _seed_report_with_gap(db, raw_text: str):
    """种子：LHS 有值 100，RHS 不提取 → 评估必出 field_missing。"""
    fund = seed_fund(db, code="007213")
    report = seed_report(db, fund=fund, report_type="年报")
    report.raw_text = raw_text
    db.commit()

    extract_run = UFAExtractionRun(
        report_id=report.id,
        fund_code="007213",
        report_type="年报",
        period="2025",
        source_file="x.docx",
        status="success",
    )
    db.add(extract_run)
    db.flush()
    db.add(UFAFieldValue(
        run_id=extract_run.id,
        report_id=report.id,
        category="7.4.7.18 其他费用",
        ufa_address=_LHS,
        label=_LHS,
        raw_value="100",
        numeric_value=Decimal("100"),
        extra={"table_name": "7.4.7.18 其他费用", "project": _LHS,
               "period_label": "本年度", "ufa": _LHS},
    ))
    db.flush()
    return report, extract_run


def _run_engine(db, report, extract_run, resolver=None):
    kwargs = {}
    if resolver is not None:
        kwargs["raw_text_resolver"] = resolver
    engine = ReconciliationEngine(
        data_loader=PostgresDataLoader(db),
        sink=PostgresReconciliationSink(db, report.id),
        **kwargs,
    )
    summary = engine.reconcile_run(
        extract_run_id=str(extract_run.id),
        rules=[ReconciliationRule(formula=_FORMULA, rule_no="T-01", rule_sheet="当期勾稽")],
        scope="current",
    )
    engine.close()
    row = (
        db.query(UFAReconciliationResult)
        .filter_by(run_id=summary.recon_run_id)
        .one()
    )
    return summary, row


def test_undisclosed_missing_field_flips_to_skipped(db):
    report, extract_run = _seed_report_with_gap(db, "7.4.7.18 其他费用 只有审计费用，没有目标行")
    summary, row = _run_engine(
        db, report, extract_run,
        resolver=lambda run_id: report.raw_text,
    )
    assert row.status == "skipped"
    assert row.extra["attribution_reason"] == "source_not_disclosed"
    assert "账户维护费" in row.message
    assert summary.attribution == {
        "field_missing_total": 1,
        "attributed_skipped": 1,
        "retained": 0,
    }
    # 汇总指标零变化不变量：field_missing 本就在 skipped 桶
    assert summary.rules_failed == 0
    assert summary.rules_skipped == 1


def test_disclosed_missing_field_is_kept(db):
    report, extract_run = _seed_report_with_gap(db, "| 审计费用 | 100 |\n| 账户维护费 | 36,000.00 |")
    summary, row = _run_engine(
        db, report, extract_run,
        resolver=lambda run_id: report.raw_text,
    )
    assert row.status == "field_missing"
    assert (row.extra or {}).get("attribution_reason") is None
    assert summary.attribution == {
        "field_missing_total": 1,
        "attributed_skipped": 0,
        "retained": 1,
    }


def test_no_resolver_regression_invariant(db):
    """不传 resolver：结果与现状逐字节一致（回归保护，GPT 审核 5.1 固化）。"""
    report, extract_run = _seed_report_with_gap(db, "任何语料都无所谓")
    summary, row = _run_engine(db, report, extract_run)  # 不传 resolver
    assert row.status == "field_missing"
    assert (row.extra or {}).get("attribution_reason") is None
    assert summary.attribution is None


def test_rules_filtered_pre_evaluation_never_enter_attribution(db):
    """评估前被过滤的规则（新基金豁免/历史缺失）不产生 field_missing，归因计数为 0
    （GPT 审核 P10：is_new_fund 路径回归）。"""
    from datetime import date

    fund = seed_fund(db, code="012896")
    fund.established_date = date(2025, 6, 1)  # 距 period_end(2026-03-31) < 365 天 → 新基金
    db.commit()
    report = seed_report(db, fund=fund, report_type="年报")
    report.raw_text = "任何语料"
    db.commit()

    extract_run = UFAExtractionRun(
        report_id=report.id, fund_code="012896", report_type="年报",
        period="2026", source_file="x.docx", status="success",
    )
    db.add(extract_run)
    db.flush()

    engine = ReconciliationEngine(
        data_loader=PostgresDataLoader(db),
        sink=PostgresReconciliationSink(db, report.id),
        raw_text_resolver=lambda run_id: report.raw_text,
    )
    summary = engine.reconcile_run(
        extract_run_id=str(extract_run.id),
        rules=[ReconciliationRule(formula="A = 去年年报_A", rule_no="NF-01", rule_sheet="跨期勾稽")],
        scope="cross",
        is_new_fund=True,
    )
    engine.close()
    assert summary.attribution == {
        "field_missing_total": 0,
        "attributed_skipped": 0,
        "retained": 0,
    }
```

- [ ] **Step 2: 跑测试确认失败**

Run: `cd backend && python -m pytest tests/test_field_missing_attribution_engine.py -v`
Expected: FAIL（`TypeError: ReconciliationEngine.__init__() got an unexpected keyword argument 'raw_text_resolver'`）

- [ ] **Step 3: models.py + engine.py 接线**

`backend/src/fund_extractor/reconciliation/models.py`，`ReconciliationSummary` 的 `status: str` 之后追加：

```python
    status: str
    # field_missing 归因计数（resolver 未启用时为 None）：
    # {"field_missing_total", "attributed_skipped", "retained"}
    attribution: dict | None = None
```

`backend/src/fund_extractor/reconciliation/engine.py`：

（a）顶部 import 区，`from collections.abc import Iterable` 改为：

```python
from collections.abc import Callable, Iterable
```

（b）`__init__` 签名加参数并保存：

```python
    def __init__(
        self,
        db_path: Path | None = None,
        *,
        tolerance: Decimal | str = Decimal("0.01"),
        data_loader: DataLoader | None = None,
        sink: ReconciliationSink | None = None,
        evaluator: FormulaEvaluator | None = None,
        raw_text_resolver: Callable[[str], str] | None = None,
    ):
```

在 `self._ast_cache: FormulaAstCache | None = None` 之后加：

```python
        # field_missing 归因语料解析器（run_id → 检索语料）。None = 归因关闭，
        # 行为与引入本特性前完全一致（回归不变量）。
        self._raw_text_resolver = raw_text_resolver
```

（c）`reconcile_run` 中，评估循环（`for rule in rule_list:` 整段）结束之后、`if results:` 写盘之前，插入：

```python
        attribution_stats = None
        if self._raw_text_resolver is not None:
            from .missing_field_attribution import attribute_field_missing_results

            try:
                attribution_stats = attribute_field_missing_results(
                    results,
                    self_prefix_tokens=self._self_period_prefix_tokens(meta),
                    history_run_ids={
                        prefix: history.run_id
                        for prefix, history in history_runs.items()
                    },
                    current_run_id=extract_run_id,
                    corpus_resolver=self._raw_text_resolver,
                )
            except Exception:
                logger.warning(
                    "[Reconcile] scope=%s field_missing 归因异常，保持原状",
                    scope, exc_info=True,
                )
                attribution_stats = None
            if attribution_stats and attribution_stats["field_missing_total"]:
                logger.info(
                    "[Reconcile] scope=%s field_missing 归因: 总 %d, 改写 skipped %d, 保留 %d",
                    scope,
                    attribution_stats["field_missing_total"],
                    attribution_stats["attributed_skipped"],
                    attribution_stats["retained"],
                )
```

（d）`reconcile_run` 末尾的 `return ReconciliationSummary(...)` 加一个字段：

```python
        return ReconciliationSummary(
            recon_run_id=recon_run_id,
            extract_run_id=extract_run_id,
            rules_total=summary_counts["rules_total"],
            rules_passed=summary_counts["rules_passed"],
            rules_failed=summary_counts["rules_failed"],
            rules_skipped=summary_counts["rules_skipped"],
            status=final_status,
            attribution=attribution_stats,
        )
```

注意：`attribution_stats` 需在 `attribution_stats = None` 初始化处对当前与跨期两次调用各自生效——本插入点位于单次 `reconcile_run` 调用内，两次调用（current/cross）各自返回自己的 `summary.attribution`，由 Task 4 的 service 层合并。

- [ ] **Step 4: 跑测试确认通过**

Run: `cd backend && python -m pytest tests/test_field_missing_attribution_engine.py -v`
Expected: 4 条全部 PASS

- [ ] **Step 5: 跑现有引擎回归套件**

Run: `cd backend && python -m pytest tests/test_ufa_reconciliation_engine.py tests/test_recon_pass_rate_improvement.py tests/test_formula_semantics.py -v`
Expected: 全部 PASS 且**不需要修改任何现有断言**（证明 pass/failed 判定零影响）

- [ ] **Step 6: Commit**

```bash
git add backend/src/fund_extractor/reconciliation/models.py backend/src/fund_extractor/reconciliation/engine.py backend/tests/test_field_missing_attribution_engine.py
git commit -m "feat(formula): 引擎挂载 field_missing 归因（raw_text_resolver 注入 + summary.attribution 回传）"
```

---

### Task 4: 应用层接线（语料加载 / sink 持久化 / service 合并落库）

**Files:**
- Modify: `backend/app/services/ufa/pg_data_loader.py`（加 `load_search_corpus`）
- Modify: `backend/app/services/ufa/pg_sink.py`（extra 持久化 `attribution_reason`）
- Modify: `backend/app/services/channel_u_service.py`（传 resolver；合并归因计数写入 `extract_run.summary`）
- Test: `backend/tests/test_field_missing_attribution_app.py`（新建）

**Interfaces:**
- Consumes: `PostgresDataLoader.db: Session`；`UFAExtractionRun.report_id`；`Report.raw_text` / `Report.parsed_structure`；Task 3 的 `ReconciliationSummary.attribution`。
- Produces:
  - `PostgresDataLoader.load_search_corpus(run_id: str) -> str`（raw_text ∪ section_titles 原始文本，未归一化——归一化在归因模块内做）
  - `pg_sink.write_reconciliation_results` 将 `result.attribution_reason` 写入 `extra["attribution_reason"]`（非 None 时）
  - `channel_u_service._merge_attribution_stats(stats_list: Iterable[dict | None]) -> dict | None`

- [ ] **Step 1: 写失败测试**

创建 `backend/tests/test_field_missing_attribution_app.py`：

```python
"""应用层接线测试：语料加载 / sink 持久化 / 归因计数合并。"""

from app.models.models import UFAExtractionRun, UFAReconciliationResult
from app.services.channel_u_service import _merge_attribution_stats
from app.services.ufa.pg_data_loader import PostgresDataLoader
from app.services.ufa.pg_sink import PostgresReconciliationSink
from fund_extractor.reconciliation.models import ReconciliationResult

from tests.conftest import seed_fund, seed_report


def test_load_search_corpus_unions_raw_text_and_section_titles(db):
    fund = seed_fund(db, code="001071")
    report = seed_report(db, fund=fund, report_type="年报")
    report.raw_text = "正文包含账户维护费"
    report.parsed_structure = {"sections": [{"title": "7.2 报告期末按行业分类的股票投资组合"}]}
    db.commit()

    extract_run = UFAExtractionRun(
        report_id=report.id, fund_code="001071", report_type="年报",
        period="2025", source_file="x.docx", status="success",
    )
    db.add(extract_run)
    db.flush()

    corpus = PostgresDataLoader(db).load_search_corpus(str(extract_run.id))
    assert "账户维护费" in corpus
    assert "按行业分类的股票投资组合" in corpus  # 章节标题兜底


def test_load_search_corpus_missing_run_returns_empty(db):
    import uuid
    assert PostgresDataLoader(db).load_search_corpus(str(uuid.uuid4())) == ""


def test_sink_persists_attribution_reason(db):
    fund = seed_fund(db, code="001071")
    report = seed_report(db, fund=fund, report_type="年报")
    extract_run = UFAExtractionRun(
        report_id=report.id, fund_code="001071", report_type="年报",
        period="2025", source_file="x.docx", status="success",
    )
    db.add(extract_run)
    db.flush()

    sink = PostgresReconciliationSink(db, report.id)
    run_id = sink.begin_reconciliation_run(str(extract_run.id), scope="current")
    sink.write_reconciliation_results(run_id, [
        ReconciliationResult(
            formula="A = B", status="skipped",
            missing_fields=["B"],
            attribution_reason="source_not_disclosed",
            message="源报告未披露「B」，规则不适用，跳过",
        ),
        ReconciliationResult(formula="C = D", status="failed", message="不平衡"),
    ])
    rows = (
        db.query(UFAReconciliationResult)
        .filter_by(run_id=run_id)
        .order_by(UFAReconciliationResult.formula)
        .all()
    )
    by_formula = {r.formula: r for r in rows}
    assert by_formula["A = B"].extra["attribution_reason"] == "source_not_disclosed"
    assert (by_formula["C = D"].extra or {}).get("attribution_reason") is None


def test_merge_attribution_stats():
    assert _merge_attribution_stats([None, None]) is None
    assert _merge_attribution_stats([
        {"field_missing_total": 10, "attributed_skipped": 8, "retained": 2},
        None,
        {"field_missing_total": 5, "attributed_skipped": 5, "retained": 0},
    ]) == {"field_missing_total": 15, "attributed_skipped": 13, "retained": 2}
```

- [ ] **Step 2: 跑测试确认失败**

Run: `cd backend && python -m pytest tests/test_field_missing_attribution_app.py -v`
Expected: FAIL（`AttributeError: 'PostgresDataLoader' object has no attribute 'load_search_corpus'` / `ImportError: _merge_attribution_stats`）

- [ ] **Step 3: 三处实现**

（a）`backend/app/services/ufa/pg_data_loader.py`：import 区把 `from app.models.models import UFAExtractionRun, UFAFieldValue` 改为

```python
from app.models.models import Report, UFAExtractionRun, UFAFieldValue
```

类内 `load_combined_store` 之后追加：

```python
    def load_search_corpus(self, run_id: str) -> str:
        """field_missing 归因检索语料：raw_text ∪ 章节标题（未归一化）。

        run/报告缺失或语料为空时返回 ""——归因器对空语料保守保留，不 skip。
        """
        run = self.db.query(UFAExtractionRun).filter(UFAExtractionRun.id == run_id).first()
        if run is None:
            return ""
        report = self.db.query(Report).filter(Report.id == run.report_id).first()
        if report is None:
            return ""
        parts = [report.raw_text or ""]
        sections = (report.parsed_structure or {}).get("sections") or []
        for section in sections:
            if isinstance(section, dict) and section.get("title"):
                parts.append(str(section["title"]))
        return "\n".join(part for part in parts if part)
```

（b）`backend/app/services/ufa/pg_sink.py`，`write_reconciliation_results` 中 `extra_data` 组装处（`if result.placeholder_fields:` 块之后）追加：

```python
            if result.attribution_reason:
                extra_data["attribution_reason"] = result.attribution_reason
```

（c）`backend/app/services/channel_u_service.py`：

- `run_channel_u` 中 engine 构造改为：

```python
    engine = ReconciliationEngine(
        data_loader=data_loader,
        sink=sink,
        tolerance=tolerance_val,
        raw_text_resolver=data_loader.load_search_corpus,
    )
```

- 接住跨期 summary（当前代码 `engine.reconcile_run(...)` 跨期调用的返回值被丢弃）：

```python
    cross_summary = None
    if cross_rules:
        cross_summary = engine.reconcile_run(
            extract_run_id=str(extract_run.id),
            rules=cross_rules,
            scope="cross",
            fund_type=fund_type,
            is_new_fund=is_new_fund,
            disabled_rule_codes=disabled_rule_codes,
            fund_registry=rules_manager.get_fund_registry(),
            ast_cache=rules_manager.get_ast_cache(),
        )
```

- `extract_run.summary = {...}` 赋值处（含 `"fields_persisted"` 那段）改为：

```python
    attribution = _merge_attribution_stats([
        summary.attribution,
        cross_summary.attribution if cross_summary else None,
    ])
    extract_run.summary = {
        **(extract_run.summary or {}),
        "fields_persisted": field_count,
        "issues": len(issues),
        "reconciliation_engine": "ast",
        "extraction_engine": pipeline_summary.get("engine", "extract_pipeline"),
        **({"field_missing_attribution": attribution} if attribution else {}),
    }
```

- 文件末尾追加合并辅助函数：

```python
def _merge_attribution_stats(stats_list) -> dict | None:
    """合并 current/cross 两个 scope 的 field_missing 归因计数。

    两次调用均未启用归因（全 None）时返回 None，extract_run.summary 不写该键。
    """
    merged = {"field_missing_total": 0, "attributed_skipped": 0, "retained": 0}
    seen = False
    for stats in stats_list:
        if not stats:
            continue
        seen = True
        for key in merged:
            merged[key] += int(stats.get(key, 0))
    return merged if seen else None
```

- [ ] **Step 4: 跑测试确认通过**

Run: `cd backend && python -m pytest tests/test_field_missing_attribution_app.py -v`
Expected: 4 条全部 PASS

- [ ] **Step 5: 跑 service 层回归**

Run: `cd backend && python -m pytest tests/test_channel_u_service.py -v`
Expected: 全部 PASS 且不修改现有断言

- [ ] **Step 6: Commit**

```bash
git add backend/app/services/ufa/pg_data_loader.py backend/app/services/ufa/pg_sink.py backend/app/services/channel_u_service.py backend/tests/test_field_missing_attribution_app.py
git commit -m "feat(formula): 应用层接线 field_missing 归因（语料加载/持久化/计数落 extract_run.summary）"
```

---

### Task 5: 本地库干跑验证 + 全量回归

**Files:**
- Create: `backend/scripts/field_missing_attribution_dry_run.py`

**Interfaces:**
- Consumes: 之前任务的全部产物；`scripts/recon_diagnostic.py` 的 DB session 引导方式。
- Produces: 干跑脚本（只读，不写库），输出每条现存 `field_missing` 行的预测归因与汇总。

- [ ] **Step 1: 写干跑脚本**

先打开 `backend/scripts/recon_diagnostic.py` 复制其 DB session 引导方式（保持脚本间一致；若其不用 `SessionLocal`，以其为准）。创建 `backend/scripts/field_missing_attribution_dry_run.py`：

```python
"""field_missing 归因干跑验证（只读，不写库）。

对本地库现存全部 field_missing 勾稽行，用真实 raw_text 重放归因算法，
预测重跑后每行的新状态，打印明细与汇总。用于实施后的实证闭环。

用法（必须从 backend/ 目录运行，否则触发配置加载的生产校验）：
    cd backend && python scripts/field_missing_attribution_dry_run.py
"""

from __future__ import annotations

import uuid

from app.core.database import SessionLocal  # 与 recon_diagnostic.py 保持一致
from app.models.models import (
    UFAExtractionRun,
    UFAReconciliationResult,
    UFAReconciliationRun,
)
from app.services.ufa.pg_data_loader import PostgresDataLoader
from app.services.ufa.pg_sink import PostgresReconciliationSink
from fund_extractor.reconciliation.engine import ReconciliationEngine
from fund_extractor.reconciliation.missing_field_attribution import (
    attribute_field_missing_results,
)
from fund_extractor.reconciliation.models import ReconciliationResult


def main() -> None:
    db = SessionLocal()
    try:
        loader = PostgresDataLoader(db)
        # sink 仅用于满足 engine 构造签名（reconcile_run 不被调用，不会写盘）
        engine = ReconciliationEngine(
            data_loader=loader,
            sink=PostgresReconciliationSink(db, uuid.uuid4()),
            raw_text_resolver=loader.load_search_corpus,
        )
        rows = (
            db.query(UFAReconciliationResult, UFAExtractionRun)
            .join(
                UFAReconciliationRun,
                UFAReconciliationResult.run_id == UFAReconciliationRun.id,
            )
            .join(
                UFAExtractionRun,
                UFAReconciliationRun.extract_run_id == UFAExtractionRun.id,
            )
            .filter(UFAReconciliationResult.status == "field_missing")
            .all()
        )
        stats = {"total": 0, "flip": 0, "keep": 0, "keep_reasons": {}}
        for row, extract_run in rows:
            stats["total"] += 1
            missing = (row.extra or {}).get("missing_fields") or [
                part.strip()
                for part in (row.message or "").replace("缺失字段:", "").split(",")
                if part.strip()
            ]
            meta = loader.load_run_meta(str(extract_run.id))
            self_canonical = engine._self_period_canonical_prefixes(meta)
            prefixes = engine._extract_cross_period_prefixes([row.formula]) - self_canonical
            history = loader.resolve_cross_period_runs(meta, prefixes)
            sim = ReconciliationResult(
                formula=row.formula, status="field_missing", missing_fields=missing,
            )
            attribute_field_missing_results(
                [sim],
                self_prefix_tokens=engine._self_period_prefix_tokens(meta),
                history_run_ids={p: m.run_id for p, m in history.items()},
                current_run_id=str(extract_run.id),
                corpus_resolver=loader.load_search_corpus,
            )
            tag = f"{extract_run.fund_code}/{extract_run.period}"
            if sim.status == "skipped":
                stats["flip"] += 1
                print(f"[FLIP] {tag} {row.rule_code} -> skipped ({sim.message})")
            else:
                stats["keep"] += 1
                reason = sim.attribution_reason or "disclosed"
                stats["keep_reasons"][reason] = stats["keep_reasons"].get(reason, 0) + 1
                print(f"[KEEP] {tag} {row.rule_code} ({reason})")
        print(
            f"\n汇总: 共 {stats['total']} 条 field_missing, "
            f"预测改写 skipped {stats['flip']} 条, 保留 {stats['keep']} 条 "
            f"{stats['keep_reasons']}"
        )
    finally:
        db.close()


if __name__ == "__main__":
    main()
```

- [ ] **Step 2: 跑干跑脚本，核对预测**

Run: `cd backend && python scripts/field_missing_attribution_dry_run.py`
Expected（对照设计阶段实证基线）：

- 含 `5.2.1 报告期末按行业分类的境内股票投资组合` 的 16 条 → 全部 `[FLIP]`；
- 012896 的 `账户维护费`/`基金转换费收入` 相关行 → `[FLIP]`；
- 007213 的 `下属分级基金的交易代码` 代码字段行 → `[FLIP]`；
- 含 `（份额一）` 的 6 条当期行 → `[KEEP]`（原因 `disclosed`）；
- 007213 `去年报_7.4.7.18 其他费用_账户维护费_本年度`（2023 run 确有该字段）→ `[KEEP]`；
- 总预测：flip ≥ 50，keep ≤ 9。

如有偏差，回到 Task 1/2 修正算法（多半是停用表或前缀映射），**不得**通过放宽"保守保留"分支来凑数。

- [ ] **Step 3: 用 SQL 复核真 failed 不受影响、out-of-scope 无 field_missing**

Run:
```bash
docker exec audit-postgres psql -U audit -d auditdb -c \
  "SELECT status, count(*) FROM ufa_reconciliation_result GROUP BY 1 ORDER BY 2 DESC;" -c \
  "SELECT run.scope, r.status, count(*) FROM ufa_reconciliation_result r JOIN ufa_reconciliation_run run ON run.id=r.run_id GROUP BY 1,2 ORDER BY 1,2;"
```
Expected: `failed` 仍为 3 条；干跑脚本只读，各行计数与脚本运行前完全一致；`field_missing` 只出现在 `current`/`cross` 两个 scope（GPT 审核 P11——账务/审计报告勾稽 out-of-scope 的实证确认）。

- [ ] **Step 4: 全量后端回归**

Run: `cd backend && python -m pytest tests/ -x -q`
Expected: 全部 PASS（重点：`test_ufa_reconciliation_engine.py`、`test_channel_u_service.py`、`test_recon_pass_rate_improvement.py` 零断言修改）

- [ ] **Step 5: Commit**

```bash
git add backend/scripts/field_missing_attribution_dry_run.py
git commit -m "test(formula): field_missing 归因干跑验证脚本（本地库实证闭环）"
```

---

## 执行后人工确认（不占任务）

- 下次报告重审（通道 U 自然重跑）后，核对问题中心不再出现"债券基金缺股票投资组合"类 `[提取缺失]`；存量 48 条按既定决策自然更替，不清理。
- `ufa_extraction_run.summary.field_missing_attribution` 计数可在重跑后直接查询验证。

## 明确不纳入本计划（GPT 审核 P9）

- spec §6 的"附带小加固（可选）"——`_reconciliation_results_to_issues` 读侧由解析 `row.message` 改为优先读结构化 `extra["missing_fields"]`——**未纳入本计划**，与本特性正确性无关，后续可单独做。

---

# 修订任务（方案三：结构化章节语料 + 空披露识别，2026-08-06）

> 背景：Task 5 干跑在真实数据上发现"raw_text ∪ section_titles"语料会把债券基金/FOF 季报中**明确声明"未持有"的空章节**（`parsed_structure.sections[].full_text="本基金本报告期末未持有股票。"`）误判为"有披露"，20 条 5.2.1 噪音行被保留。用户已拍板走方案三（见 spec §4 Step 3 修订版）。R1-R3 修订已完成的 Task 1/2/4 实现并续跑 Task 5。规约以 spec 修订版为准；原 Task 1-5 正文中与本节冲突处，以本节为准。

### Task R1: 归因模块结构化语料与三级判定

**Files:**
- Modify: `backend/src/fund_extractor/reconciliation/missing_field_attribution.py`
- Modify: `backend/src/fund_extractor/reconciliation/models.py`（`attribution_reason` 注释补 `disclosed_empty`/`section_not_located`，对抗审查 B9）
- Test: `backend/tests/test_missing_field_attribution.py`（改造既有 resolver 用法 + 新增用例）

**Interfaces:**
- Consumes: 既有 `split_field_token/extract_search_terms/normalize_search_text/table_term_variants/field_is_disclosed`（全部保留，raw_text 兜底路径继续用）。
- Produces:
  - `SectionText(title: str, full_text: str)`（frozen dataclass）
  - `SearchCorpus(sections: tuple[SectionText, ...] = (), raw_text: str = "")`（frozen dataclass；`SearchCorpus.from_text(text: str)` 便捷构造；`is_empty() -> bool` = 无 sections 且 raw_text 归一化后为空）
  - `locate_section(sections, section_no, table_term) -> SectionText | None`（章节号**带边界**锚定：编号后下一字符不能是数字或 `.`，否则 `5.2` 会误锚 `5.2.1`、`6` 会误锚 `6.4.7.8`；兼容 `§` 前导编号。变体兜底**分层择优**：标题文本精确等于变体 > 前缀命中 > 子串命中，同层按文档序——对抗审查 A2。**地域词护栏**：表级词含 `境内/境外` 时拒绝含对立地域词的候选——对抗审查 A3）
  - `classify_section(sections, section, item_terms) -> str`（判定范围 = 命中章节**及其子孙章节**——实证：父章节 `5.2` full_text 为空、内容在子章节，不看子孙会把股票基金真缺口误判为空披露。**空披露逐章节判定**：子树各章节剥离脚注后均为空或短负面声明才判空，禁止合并后判——对抗审查 A1；条目词检索用子树合并语料）
  - `SECTION_EMPTY / SECTION_DISCLOSED / SECTION_ITEM_MISSING: str`
  - `REASON_DISCLOSED_EMPTY = "disclosed_empty"`；`REASON_SECTION_NOT_LOCATED = "section_not_located"`（sections 非空但定位失败且 raw_text 为空 → 保守保留，对抗审查 A4）
  - `attribute_field_missing_results` 签名不变，但 `corpus_resolver: Callable[[str], SearchCorpus]`（原 str 契约废止）

- [ ] **Step 1: 改造既有测试的 resolver 并新增失败测试**

`backend/tests/test_missing_field_attribution.py` 中 `TestAttributeFieldMissingResults` 的全部 `corpus_resolver=corpora.get` 改为 `corpus_resolver=lambda rid: SearchCorpus.from_text(corpora.get(rid, ""))`；`corpus_resolver=lambda rid: ""` 改为 `corpus_resolver=lambda rid: SearchCorpus()`。文件头部 import 块整体替换为（对抗审查 B3：下列符号缺一不可）：

```python
from fund_extractor.reconciliation.missing_field_attribution import (
    REASON_DISCLOSED_EMPTY,
    REASON_RAW_TEXT_EMPTY,
    REASON_SECTION_NOT_LOCATED,
    REASON_SOURCE_NOT_DISCLOSED,
    SECTION_DISCLOSED,
    SECTION_EMPTY,
    SECTION_ITEM_MISSING,
    SearchCorpus,
    SearchTerms,
    SectionText,
    attribute_field_missing_results,
    classify_section,
    extract_search_terms,
    field_is_disclosed,
    locate_section,
    normalize_search_text,
    split_field_token,
    table_term_variants,
)
```

新增测试类：

```python
class TestSectionLocationAndClassification:
    def test_locate_by_section_number(self):
        sections = (SectionText("5.2.1 报告期末按行业分类的境内股票投资组合", "x"),)
        assert locate_section(sections, "5.2.1", "任意表级词").title.startswith("5.2.1")

    def test_locate_section_number_boundary_no_child_anchor(self):
        # 自查 P-A：5.2 不得锚到 5.2.1；6 不得锚到 6.4.7.8
        sections = (
            SectionText("5.2 报告期末按行业分类的股票投资组合", ""),
            SectionText("5.2.1 报告期末按行业分类的境内股票投资组合", "x"),
        )
        assert locate_section(sections, "5.2", "不存在表词").title.startswith("5.2 ")
        sections2 = (SectionText("6.4.7.8 未分配利润", "x"),)
        assert locate_section(sections2, "6", "开放式基金份额变动") is None

    def test_locate_falls_back_to_title_variant_when_number_drifts(self):
        # 012896 实证：地址章节号 7.4.7.18 vs 报告章节号 7.4.7.20
        sections = (SectionText("7.4.7.20 其他费用", "x"),)
        found = locate_section(sections, "7.4.7.18", "其他费用")
        assert found is not None and "其他费用" in found.title

    def test_locate_returns_none_when_no_match(self):
        assert locate_section((SectionText("1.1 基本情况", "x"),), "5.2.1", "不存在表") is None

    def test_classify_empty_full_text(self):
        sections = (SectionText("5.2 报告期末按行业分类的股票投资组合", ""),)
        assert classify_section(sections, sections[0], ()) == SECTION_EMPTY

    def test_classify_negative_declaration(self):
        sections = (SectionText("5.2.1 报告期末按行业分类的境内股票投资组合", "本基金本报告期末未持有股票。"),)
        assert classify_section(sections, sections[0], ()) == SECTION_EMPTY

    def test_classify_parent_section_merges_descendants(self):
        # 自查 P-B：父章节空 full_text，子章节有实质内容 → 不得判空
        sections = (
            SectionText("5.2 报告期末按行业分类的股票投资组合", ""),
            SectionText("5.2.1 报告期末按行业分类的境内股票投资组合", "| 制造业 | 100 |\n| 合计 | 100 |"),
        )
        assert classify_section(sections, sections[0], ()) == SECTION_DISCLOSED

    def test_classify_long_text_with_negative_word_not_empty(self):
        sections = (SectionText("7.1 资产负债表", "股票投资 100 " * 10 + "其中未持有至到期投资 0"),)
        assert classify_section(sections, sections[0], ("股票投资",)) != SECTION_EMPTY

    def test_classify_item_present_disclosed(self):
        sections = (SectionText("7.4.7.18 其他费用", "| 账户维护费 | 36,000.00 |"),)
        assert classify_section(sections, sections[0], ("账户维护费",)) == SECTION_DISCLOSED

    def test_classify_item_missing(self):
        sections = (SectionText("7.4.7.20 其他费用", "| 审计费用 | 80,000.00 |"),)
        assert classify_section(sections, sections[0], ("账户维护费",)) == SECTION_ITEM_MISSING

    def test_classify_no_item_terms_conservative_disclosed(self):
        # 无条目词可判 + 非空非负面 → 保守视为有披露（证据不足不 skip）
        sections = (SectionText("5.2.1 报告期末按行业分类的境内股票投资组合", "| 制造业 | 100 |\n| 合计 | 100 |"),)
        assert classify_section(sections, sections[0], ()) == SECTION_DISCLOSED

    def test_classify_mixed_substantive_and_negative_siblings_not_empty(self):
        # 对抗审查 A1：子树一真一空，合并后 ≤30 且含负面词——逐章节判定不得判空
        sections = (
            SectionText("5.2 报告期末按行业分类的股票投资组合", ""),
            SectionText("5.2.1 报告期末按行业分类的境内股票投资组合", "股票投资明细"),
            SectionText("5.2.2 报告期末按行业分类的境外股票投资组合", "本基金本报告期末未持有股票。"),
        )
        assert classify_section(sections, sections[0], ()) != SECTION_EMPTY

    def test_classify_all_negative_siblings_is_empty(self):
        # 逐章节均为短负面声明 → 空披露（合并 >30 也不影响判定）
        sections = (
            SectionText("5.2 报告期末按行业分类的股票投资组合", ""),
            SectionText("5.2.1 报告期末按行业分类的境内股票投资组合", "本基金本报告期末未持有股票。"),
            SectionText("5.2.2 报告期末按行业分类的境外股票投资组合", "本基金本报告期末未持有股票。"),
        )
        assert classify_section(sections, sections[0], ()) == SECTION_EMPTY

    def test_classify_footnote_not_treated_as_negative(self):
        # 对抗审查 A5：表格小字"注：—表示不适用"剥离后不判空
        sections = (SectionText("7.4.7.18 其他费用", "| 审计费用 | 80,000.00 |\n注：—表示不适用"),)
        assert classify_section(sections, sections[0], ("账户维护费",)) == SECTION_ITEM_MISSING

    def test_locate_fallback_prefers_exact_title_over_prefix_collision(self):
        # 对抗审查 A2："其他费用说明" 不得抢在 "其他费用" 前命中（分层择优）
        sections = (
            SectionText("7.4.7.21 其他费用说明", "不适用"),
            SectionText("7.4.7.20 其他费用", "| 账户维护费 | 36,000.00 |"),
        )
        found = locate_section(sections, "7.4.7.18", "其他费用")
        assert found is not None and found.title.startswith("7.4.7.20")

    def test_locate_region_conflict_rejected(self):
        # 对抗审查 A3：境内字段不得锚到境外章节（即使其先出现）
        sections = (
            SectionText("5.2.2 报告期末按行业分类的境外股票投资组合", "本基金本报告期末未持有股票。"),
            SectionText("5.2.1 报告期末按行业分类的境内股票投资组合", "| 制造业 | 100 |"),
        )
        found = locate_section(sections, None, "报告期末按行业分类的境内股票投资组合")
        assert found is not None and found.title.startswith("5.2.1")

    def test_locate_section_sign_number_anchor(self):
        # PDF 解析产物 § 编号等价锚定（实证 428/4151 章节为 § 编号）
        sections = (SectionText("§5.2.1 报告期末按行业分类的境内股票投资组合", "x"),)
        found = locate_section(sections, "5.2.1", "任意表级词")
        assert found is not None and found.title.startswith("§5.2.1")


class TestAttributionWithStructuredCorpus:
    def test_negative_declaration_section_flips_with_disclosed_empty(self):
        result = _missing_result(
            "7.4.7.2 交易性金融资产_股票_公允价值本年度 = 四季报_5.2.1 报告期末按行业分类的境内股票投资组合_合计_公允价值（元）",
            ["四季报_5.2.1 报告期末按行业分类的境内股票投资组合_合计_公允价值（元）"],
        )
        corpus = SearchCorpus(
            sections=(SectionText("5.2.1 报告期末按行业分类的境内股票投资组合", "本基金本报告期末未持有股票。"),),
            raw_text="",
        )
        stats = attribute_field_missing_results(
            [result],
            self_prefix_tokens=set(),
            history_run_ids={"4季度报": "run-q4"},
            current_run_id="run-cur",
            corpus_resolver=lambda rid: corpus,
        )
        assert result.status == "skipped"
        assert result.attribution_reason == REASON_DISCLOSED_EMPTY
        assert "未持有" in result.message or "空披露" in result.message
        assert stats == {"field_missing_total": 1, "attributed_skipped": 1, "retained": 0}

    def test_item_missing_in_matched_section_flips_source_not_disclosed(self):
        result = _missing_result(
            "A = 去年报_7.4.7.18 其他费用_账户维护费_本年度",
            ["去年报_7.4.7.18 其他费用_账户维护费_本年度"],
        )
        corpus = SearchCorpus(
            sections=(SectionText("7.4.7.20 其他费用", "| 审计费用 | 80,000.00 |"),),
            raw_text="",
        )
        stats = attribute_field_missing_results(
            [result],
            self_prefix_tokens=set(),
            history_run_ids={"去年年报": "run-hist"},
            current_run_id="run-cur",
            corpus_resolver=lambda rid: corpus,
        )
        assert result.status == "skipped"
        assert result.attribution_reason == REASON_SOURCE_NOT_DISCLOSED
        assert stats["attributed_skipped"] == 1

    def test_sections_missing_falls_back_to_raw_text(self):
        result = _missing_result(
            "A = 7.4.7.18 其他费用_账户维护费_本年度",
            ["7.4.7.18 其他费用_账户维护费_本年度"],
        )
        # sections 为空（实证存在：2025 年报 sections 缺失），raw_text 有该表及条目 → 真缺口保留
        # （raw_text 兜底沿用"表级词 AND 条目词"双命中，语料必须同时含表级词）
        corpus = SearchCorpus(sections=(), raw_text="7.4.7.18 其他费用 | 账户维护费 | 36,000.00 |")
        stats = attribute_field_missing_results(
            [result],
            self_prefix_tokens=set(),
            history_run_ids={},
            current_run_id="run-cur",
            corpus_resolver=lambda rid: corpus,
        )
        assert result.status == "field_missing"
        assert stats["retained"] == 1

    def test_corpus_fully_empty_conservative_keep(self):
        result = _missing_result("A = B 表_字段", ["B 表_字段"])
        stats = attribute_field_missing_results(
            [result],
            self_prefix_tokens=set(),
            history_run_ids={},
            current_run_id="run-cur",
            corpus_resolver=lambda rid: SearchCorpus(),
        )
        assert result.status == "field_missing"
        assert result.attribution_reason == REASON_RAW_TEXT_EMPTY

    def test_section_not_located_and_raw_text_empty_conservative_keep(self):
        # 对抗审查 A4：sections 非空、定位失败、raw_text 空 → 保守保留（误 skip 护栏）
        result = _missing_result(
            "A = 去年报_7.4.7.18 其他费用_账户维护费_本年度",
            ["去年报_7.4.7.18 其他费用_账户维护费_本年度"],
        )
        corpus = SearchCorpus(
            sections=(SectionText("7.4.7.20 费用", "| 账户维护费 | 36,000.00 |"),),
            raw_text="",
        )
        stats = attribute_field_missing_results(
            [result],
            self_prefix_tokens=set(),
            history_run_ids={"去年年报": "run-hist"},
            current_run_id="run-cur",
            corpus_resolver=lambda rid: corpus,
        )
        assert result.status == "field_missing"
        assert result.attribution_reason == REASON_SECTION_NOT_LOCATED
        assert stats["retained"] == 1

    def test_mixed_empty_and_undisclosed_combined_message(self):
        # spec §4 Step 4：同行走漏字段同时存在空披露与无披露时 message 并列两种依据
        result = _missing_result(
            "A = 去年报_5.2.1 报告期末按行业分类的境内股票投资组合_合计_公允价值（元） + 去年报_7.4.7.18 其他费用_账户维护费_本年度",
            [
                "去年报_5.2.1 报告期末按行业分类的境内股票投资组合_合计_公允价值（元）",
                "去年报_7.4.7.18 其他费用_账户维护费_本年度",
            ],
        )
        corpus = SearchCorpus(
            sections=(
                SectionText("5.2.1 报告期末按行业分类的境内股票投资组合", "本基金本报告期末未持有股票。"),
                SectionText("7.4.7.20 其他费用", "| 审计费用 | 80,000.00 |"),
            ),
            raw_text="",
        )
        stats = attribute_field_missing_results(
            [result],
            self_prefix_tokens=set(),
            history_run_ids={"去年年报": "run-hist"},
            current_run_id="run-cur",
            corpus_resolver=lambda rid: corpus,
        )
        assert result.status == "skipped"
        assert result.attribution_reason == REASON_DISCLOSED_EMPTY
        assert "5.2.1" in result.message  # 空披露章节依据
        assert "账户维护费" in result.message  # 无披露条目依据并列
        assert stats == {"field_missing_total": 1, "attributed_skipped": 1, "retained": 0}
```

- [ ] **Step 2: 跑测试确认新增用例失败、既有用例因签名变化失败**

Run: `cd backend && JWT_SECRET=test-secret-for-pytest python -m pytest tests/test_missing_field_attribution.py -v`
Expected: 新增用例 FAIL（`ImportError: cannot import name 'SearchCorpus'` 等）；既有 attributor 用例 FAIL（resolver 契约变化）

- [ ] **Step 3: 实现结构化语料与三级判定**

`backend/src/fund_extractor/reconciliation/missing_field_attribution.py` 追加/修改：

`backend/src/fund_extractor/reconciliation/models.py` 的 `attribution_reason` 注释同步更新为：

```python
    # field_missing 归因结果（None=未经归因或正常保留的真缺口）：
    # disclosed_empty / source_not_disclosed（已改写 skipped）/
    # prefix_unmapped / raw_text_empty / token_empty / resolver_error /
    # section_not_located（保守保留原因）。
```

```python
# ---- 结构化语料与三级判定（方案三） ----

_SECTION_NO_EXTRACT_RE = re.compile(r"^§?(\d+(?:\.\d+)*)")  # 兼容 PDF 解析的 § 前导编号
# 空披露（负面声明）：短文本 + 负面词。长度阈值防止长正文偶然出现"未持有"误判。
# "无" 仅独立成句时命中（对抗审查 B7：裸"无"会误命中"无形资产/无法"）。
_NEGATIVE_DECLARATION_RE = re.compile(r"未持有|不适用|未发生|不存在|^无[。;；]?$")
_NEGATIVE_MAX_LEN = 30
# 表格脚注（对抗审查 A5）："注：—表示不适用"等注释不构成空披露，判定前剥离。
_FOOTNOTE_RE = re.compile(r"注[：:][^。]*")

_REGION_WORDS = ("境内", "境外")

SECTION_EMPTY = "section_empty"
SECTION_DISCLOSED = "section_disclosed"
SECTION_ITEM_MISSING = "section_item_missing"

REASON_DISCLOSED_EMPTY = "disclosed_empty"
REASON_SECTION_NOT_LOCATED = "section_not_located"


@dataclass(frozen=True)
class SectionText:
    title: str
    full_text: str


@dataclass(frozen=True)
class SearchCorpus:
    sections: tuple[SectionText, ...] = ()
    raw_text: str = ""

    @classmethod
    def from_text(cls, text: str) -> "SearchCorpus":
        return cls((), text or "")

    def is_empty(self) -> bool:
        return not self.sections and not normalize_search_text(self.raw_text)


def locate_section(
    sections: tuple[SectionText, ...],
    section_no: str | None,
    table_term: str,
) -> SectionText | None:
    """章节定位：章节号带边界锚定优先，表级词变体分层匹配兜底（章节号跨基金漂移）。

    边界规则（自查 P-A）：编号后下一字符不能是数字或 "."，
    否则 "5.2" 会误锚 "5.2.1"、"6" 会误锚 "6.4.7.8"。兼容 § 前导编号。
    分层兜底（对抗审查 A2）：标题文本（剥编号后）精确等于变体 > 前缀命中 > 子串命中，
    同层按文档序——防止 "其他费用说明" 抢在 "其他费用" 前命中。
    地域词护栏（对抗审查 A3）：表级词含 境内/境外 时拒绝含对立地域词的候选，
    防止境内字段锚到境外空章节；无地域词的标题不受影响。
    """
    def _title_norm(title: str) -> str:
        return normalize_search_text(title).lstrip("§")

    def _region_ok(title_norm: str) -> bool:
        for i, word in enumerate(_REGION_WORDS):
            if word in table_term and _REGION_WORDS[1 - i] in title_norm:
                return False
        return True

    if section_no:
        for section in sections:
            title_norm = _title_norm(section.title)
            if title_norm.startswith(section_no):
                rest = title_norm[len(section_no):]
                if (not rest or rest[0] not in "0123456789.") and _region_ok(title_norm):
                    return section
    variants = [normalize_search_text(v) for v in table_term_variants(table_term)]
    for rank in (0, 1, 2):  # 0=精确, 1=前缀, 2=子串；分层择优，同层文档序
        for section in sections:
            title_norm = _title_norm(section.title)
            if not _region_ok(title_norm):
                continue
            text = title_norm
            no = extract_section_no(title_norm)
            if no:
                text = title_norm[len(no):]
            hit = (
                any(v and text == v for v in variants) if rank == 0
                else any(v and text.startswith(v) for v in variants) if rank == 1
                else any(v and v in title_norm for v in variants)
            )
            if hit:
                return section
    return None


def classify_section(
    sections: tuple[SectionText, ...],
    section: SectionText,
    item_terms: tuple[str, ...],
) -> str:
    """命中章节的三级判定（判定范围 = 该章节及其子孙章节）。

    子树扩展（自查 P-B）：父章节（如 5.2）full_text 常为空、内容在子章节
    （5.2.1/5.2.2），不扩展会把股票基金真缺口误判为空披露；无编号标题不扩展。
    空披露逐章节判定（对抗审查 A1）：子树各章节剥离脚注后均为空或短负面声明
    才判空——禁止合并后判定（实质内容会被另一子章节的负面声明稀释误杀）。
    条目词检索用子树合并语料（条目出现在任一子孙章节即算命中）。
    """
    title_norm = normalize_search_text(section.title).lstrip("§")
    section_no = extract_section_no(title_norm)
    members = [section]
    if section_no:
        prefix = section_no + "."
        members += [
            other
            for other in sections
            if other is not section
            and normalize_search_text(other.title).lstrip("§").startswith(prefix)
        ]
    norms = [normalize_search_text(m.full_text) for m in members]
    if not any(norms):
        return SECTION_EMPTY

    def _is_empty_or_short_negative(text: str) -> bool:
        stripped = _FOOTNOTE_RE.sub("", text)
        return not stripped or (
            len(stripped) <= _NEGATIVE_MAX_LEN
            and bool(_NEGATIVE_DECLARATION_RE.search(stripped))
        )

    if all(_is_empty_or_short_negative(n) for n in norms):
        return SECTION_EMPTY
    body = "".join(norms)
    if not item_terms:
        return SECTION_DISCLOSED  # 无条目词可判 + 非空非全负面 → 保守视为有披露
    if any(normalize_search_text(term) in body for term in item_terms):
        return SECTION_DISCLOSED
    return SECTION_ITEM_MISSING


def extract_section_no(text: str) -> str | None:
    match = _SECTION_NO_EXTRACT_RE.match(text or "")
    return match.group(1) if match else None
```

`attribute_field_missing_results` 中字段判定段（原 `terms = extract_search_terms(bare)` 之后的 `field_is_disclosed` 调用处）改造为。**注意**（对抗审查 B4）：`empty_labels` 必须显式初始化——每个 result 的 for 循环前，与 `undisclosed_labels` 并列（位置与现有 `undisclosed_labels` 一致）：

```python
        keep_reason: str | None = None
        undisclosed_labels: list[str] = []
        empty_labels: list[str] = []
        for token in result.missing_fields:
            ...
            terms = extract_search_terms(bare)
            if not terms.table_term:
                keep_reason = keep_reason or REASON_TOKEN_EMPTY
                break
            verdict = None
            empty_section_title = None
            if corpus.sections:
                section = locate_section(corpus.sections, extract_section_no(bare), terms.table_term)
                if section is not None:
                    sec_verdict = classify_section(corpus.sections, section, terms.item_terms)
                    if sec_verdict == SECTION_DISCLOSED:
                        verdict = "disclosed"
                    elif sec_verdict == SECTION_EMPTY:
                        verdict = "empty"
                        empty_section_title = section.title
                    else:
                        verdict = "undisclosed"
            if verdict is None:
                # 无章节命中或 sections 缺失 → raw_text 兜底（原两级检索，仅当其非空）
                raw_norm = normalize_search_text(corpus.raw_text)
                if raw_norm:
                    verdict = (
                        "disclosed"
                        if field_is_disclosed(terms, raw_norm)
                        else "undisclosed"
                    )
                else:
                    # sections 非空但定位失败且 raw_text 为空 → 证据不足，保守保留
                    # （对抗审查 A4：否则 raw_text 兜底必判无披露，会误 skip）
                    keep_reason = keep_reason or REASON_SECTION_NOT_LOCATED
                    break
            if verdict == "disclosed":
                keep_reason = None
                break  # 有披露 → 真缺口，整行保留
            label = terms.item_terms[0] if terms.item_terms else terms.table_term
            if verdict == "empty":
                if empty_section_title and empty_section_title not in empty_labels:
                    empty_labels.append(empty_section_title)
            elif label not in undisclosed_labels:
                undisclosed_labels.append(label)
```

`_corpus_for` 缓存的直接是 `SearchCorpus`（不再归一化整个语料——归一化下沉到 locate/classify/field_is_disclosed 各自按需做）；`is_empty` 判断替代原 `if not corpus`；for-else 改写块改为（spec §4 Step 4：空披露与无披露并存时 **message 并列两种依据**——对抗审查 B2）：

```python
        else:
            # 循环未被 break：全部缺失字段均为 skip 方向 → 改写 skipped
            parts = []
            if empty_labels:
                titles = "、".join(empty_labels[:3])
                parts.append(f"章节「{titles}」声明未持有/为空披露")
            if undisclosed_labels:
                labels = "、".join(undisclosed_labels[:3])
                parts.append(f"未披露「{labels}」")
            result.attribution_reason = (
                REASON_DISCLOSED_EMPTY if empty_labels else REASON_SOURCE_NOT_DISCLOSED
            )
            result.message = f"源报告{'；'.join(parts)}，勾稽不适用，跳过"
            result.status = ReconStatus.SKIPPED.value
            stats["attributed_skipped"] += 1
            continue
```

注意 `corpus_cache` 的类型注解同步改为 `dict[str, SearchCorpus]`；`_corpus_for` 内不再调 `normalize_search_text(corpus_resolver(...))`，直接 `corpus_resolver(run_id)`。message 文案统一为"勾稽不适用"（原"规则不适用"微调，与 spec 示例一致；既有断言均为子串匹配，不受影响）。

- [ ] **Step 4: 跑测试确认全部通过**

Run: `cd backend && JWT_SECRET=test-secret-for-pytest python -m pytest tests/test_missing_field_attribution.py -v`
Expected: 全部 PASS（既有用例经 resolver 改造后语义不变 + 新增 23 条）

- [ ] **Step 5: Commit**

```bash
git add backend/src/fund_extractor/reconciliation/missing_field_attribution.py backend/src/fund_extractor/reconciliation/models.py backend/tests/test_missing_field_attribution.py
git commit -m "feat(formula): 归因三级判定（结构化章节语料 + 空披露识别 disclosed_empty）"
```

---

### Task R2: 应用层语料结构化（loader/engine 类型/测试适配）

**Files:**
- Modify: `backend/app/services/ufa/pg_data_loader.py`（`load_search_corpus` 返回 `SearchCorpus`）
- Modify: `backend/src/fund_extractor/reconciliation/engine.py`（resolver 类型注解）
- Modify: `backend/tests/test_field_missing_attribution_app.py`、`backend/tests/test_field_missing_attribution_engine.py`（resolver 适配）
- Modify: `backend/scripts/field_missing_attribution_dry_run.py`（FLIP 行输出归因原因）

**Interfaces:**
- Consumes: R1 的 `SearchCorpus/SectionText`。
- Produces: `PostgresDataLoader.load_search_corpus(run_id) -> SearchCorpus`（sections 缺失时返回 `SearchCorpus(sections=(), raw_text=...)`；run/report 缺失返回 `SearchCorpus()`）。

- [ ] **Step 1: 先改测试确认失败**

`test_field_missing_attribution_app.py::test_load_search_corpus_unions_raw_text_and_section_titles` 重写为：

```python
def test_load_search_corpus_returns_structured_sections_and_raw_text(db):
    fund = seed_fund(db, code="001071")
    report = seed_report(db, fund=fund, report_type="年报")
    report.raw_text = "正文包含账户维护费"
    report.parsed_structure = {"sections": [
        {"title": "7.2 报告期末按行业分类的股票投资组合", "full_text": "本基金本报告期末未持有股票。"},
    ]}
    db.commit()

    extract_run = UFAExtractionRun(
        report_id=report.id, fund_code="001071", report_type="年报",
        period="2025", source_file="x.docx", status="success",
    )
    db.add(extract_run)
    db.flush()

    corpus = PostgresDataLoader(db).load_search_corpus(str(extract_run.id))
    assert "账户维护费" in corpus.raw_text
    assert len(corpus.sections) == 1
    assert "按行业分类" in corpus.sections[0].title
    assert "未持有股票" in corpus.sections[0].full_text
```

`test_load_search_corpus_missing_run_returns_empty` 断言改为 `PostgresDataLoader(db).load_search_corpus(str(uuid.uuid4())).is_empty()`（`uuid` 移到文件顶部 import）。

`test_field_missing_attribution_engine.py` 的 `_run_engine(..., resolver=lambda run_id: report.raw_text)` 改为 `resolver=lambda run_id: SearchCorpus.from_text(report.raw_text)`，import 增加 `from fund_extractor.reconciliation.missing_field_attribution import SearchCorpus`。

干跑脚本 `[FLIP]` 行输出补归因原因：`print(f"[FLIP] {tag} {row.rule_code} -> {sim.attribution_reason} ({sim.message})")`。

- [ ] **Step 2: 跑测试确认失败**

Run: `cd backend && JWT_SECRET=test-secret-for-pytest python -m pytest tests/test_field_missing_attribution_app.py tests/test_field_missing_attribution_engine.py -v`
Expected: FAIL（`SearchCorpus` 无 `raw_text` 字符串行为 / loader 返回类型不符）

- [ ] **Step 3: 实现**

（a）`backend/app/services/ufa/pg_data_loader.py`：`load_search_corpus` 改为返回 `SearchCorpus`（import 自 `fund_extractor.reconciliation.missing_field_attribution`）：

```python
    def load_search_corpus(self, run_id: str) -> SearchCorpus:
        """field_missing 归因检索语料（方案三：结构化章节 + raw_text）。

        sections 取自 report.parsed_structure.sections[] 的 (title, full_text)；
        run/报告缺失返回空 SearchCorpus——归因器对空语料保守保留，不 skip。
        """
        run = self.db.query(UFAExtractionRun).filter(UFAExtractionRun.id == run_id).first()
        if run is None:
            return SearchCorpus()
        report = self.db.query(Report).filter(Report.id == run.report_id).first()
        if report is None:
            return SearchCorpus()
        sections = tuple(
            SectionText(
                title=str(section.get("title") or ""),
                full_text=str(section.get("full_text") or ""),
            )
            for section in (report.parsed_structure or {}).get("sections") or []
            if isinstance(section, dict)
        )
        return SearchCorpus(sections=sections, raw_text=report.raw_text or "")
```

（b）`backend/src/fund_extractor/reconciliation/engine.py`：文件顶部 `"""Phase 6D orchestration for reconciliation runs."""` 之后加 `from __future__ import annotations`，`__init__` 的 resolver 注解改为 `raw_text_resolver: Callable[[str], SearchCorpus] | None = None` 并在文件底部或类型注释处 `from .missing_field_attribution import SearchCorpus  # noqa: F401`（置于 `if TYPE_CHECKING:` 块；若无该块则新建 `from typing import TYPE_CHECKING` + 块）。运行时归因调用点不变（已是函数内 import）。

（c）调用方适配清单（对抗审查 B10——逐项打勾确认随 loader 返回 SearchCorpus 自动适配，无需额外代码改动）：

- `backend/app/services/channel_u_service.py`（engine 构造传 `data_loader.load_search_corpus`）
- `backend/scripts/field_missing_attribution_dry_run.py`（`raw_text_resolver=loader.load_search_corpus`）
- `backend/tests/test_field_missing_attribution_app.py`
- `backend/tests/test_field_missing_attribution_engine.py`

- [ ] **Step 4: 跑测试确认通过 + 回归**

Run: `cd backend && JWT_SECRET=test-secret-for-pytest python -m pytest tests/test_field_missing_attribution_app.py tests/test_field_missing_attribution_engine.py tests/test_missing_field_attribution.py tests/test_ufa_reconciliation_engine.py tests/test_channel_u_service.py -q`
Expected: 全部 PASS（`test_recon_pass_rate_improvement.py` 的 8 skipped 为基线）

- [ ] **Step 5: Commit**

```bash
git add backend/app/services/ufa/pg_data_loader.py backend/src/fund_extractor/reconciliation/engine.py backend/tests/test_field_missing_attribution_app.py backend/tests/test_field_missing_attribution_engine.py backend/scripts/field_missing_attribution_dry_run.py
git commit -m "feat(formula): 应用层语料结构化（load_search_corpus 返回 SearchCorpus）"
```

---

### Task R3: 干跑复核（方案三新基线）+ 全量回归

**Files:**
- 无新文件（复用 R2 适配后的 `backend/scripts/field_missing_attribution_dry_run.py`）

**Interfaces:**
- Consumes: R1/R2 全部产物。

- [ ] **Step 1: 重跑干跑脚本**

Run: `cd backend && python scripts/field_missing_attribution_dry_run.py`
Expected（当前库 116 条 field_missing 的方案三验收基线，取代原 Task 5 Step 2 基线）：

- 含 `5.2.1 报告期末按行业分类的境内股票投资组合` 的 20 条 → 全部 `[FLIP]` 且归因为 `disclosed_empty`（**硬指标**）；
- 012896 `账户维护费`/`基金转换费收入` 行、007213 代码字段行 → `[FLIP]`（`source_not_disclosed`）；
- 含 `（份额一）` 的行 → `[KEEP]`（`disclosed`，真缺口方向）；
- 汇总：**实测 flip = 100 / keep = 16（采纳为最终基线）**。原期望 94/22 之外多出的 6 条 KEEP→FLIP（007213 年报 UFA-240/243/253 × 2024/2025）已逐条实证：四季报 `5.10.3 其他资产构成` full_text 为"无。"（2024Q1–2025Q4 共 8 份季报逐份 SQL 核实），属"标题 union 误判有披露"的同类噪音，FLIP 为正确判定；0 条 FLIP→KEEP 翻案；16 条 KEEP 全部 `disclosed`（真缺口方向）；
- 每条 `[FLIP]` 的 message 含具体依据（章节标题或缺失词）；
- **翻案行核对**（自查 P-D + 对抗审查 B5）：用旧干跑输出（`.superpowers/sdd/2026-08-05-field-missing-noise-attribution/task-5-report.md` §2 的 116 行明细）与新输出逐行 diff，凡从 FLIP 翻案为 KEEP 的行（若有），必须逐条核对命中章节的 full_text 确为"有实质内容"（保守保留方向正确），全部合理才算通过——不得只看总数。

偏差处理同原约束：回算法查原因，不得放宽保守保留分支凑数；基线与数据再次不符则 BLOCKED 附证据。

- [ ] **Step 2: SQL 复核（不变量）**

Run:
```bash
docker exec audit-postgres psql -U audit -d auditdb -c \
  "SELECT status, count(*) FROM ufa_reconciliation_result GROUP BY 1 ORDER BY 2 DESC;" -c \
  "SELECT run.scope, r.status, count(*) FROM ufa_reconciliation_result r JOIN ufa_reconciliation_run run ON run.id=r.run_id GROUP BY 1,2 ORDER BY 1,2;"
```
Expected: 干跑只读，计数与运行前一致；`failed` 3 条不变；`field_missing` 仅 current/cross。

- [ ] **Step 3: 全量回归**

Run: `cd backend && JWT_SECRET=test-secret-for-pytest python -m pytest tests/ -x -q`
Expected: 全部 PASS。**已知无关失败**（不算本计划回归）：`test_h1_h2_fix.py::test_reports_router_line_count_reduced`（reports.py 823 行 > 800 阈值，main 上即失败，本计划未触碰 reports.py）——若只有它失败，记录后继续。

- [ ] **Step 4: 无需 commit（无代码变更）；把干跑输出全文追加到 `.superpowers/sdd/2026-08-05-field-missing-noise-attribution/task-5-report.md`**
