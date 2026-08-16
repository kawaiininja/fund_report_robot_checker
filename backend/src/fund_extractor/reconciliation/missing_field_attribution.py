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
# 合成通用段：金额（元）/ 本年度（份额一）等。只剥一次段尾括号，
# 避免把「利润总额（亏损总额以“-”号填列）」整段误判为通用。
_TRAILING_PAREN_RE = re.compile(r"[（(][^）)]*[）)]$")
_SECTION_NO_RE = re.compile(r"^\d+(\.\d+)*\s*")
_WS_PIPE_RE = re.compile(r"[\s|]+")
_RAW_SECTION_HEADING_RE = re.compile(r"^\s*§?\d+(?:\.\d+)*\s")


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


def field_is_disclosed_in_raw_block(terms: SearchTerms, raw_text: str) -> bool:
    """在无结构章节时，只接受同一原文表块内的披露证据。

    ``raw_text`` 同时包含目录、管理人运作分析与各表格。全篇检索会把目录中的
    表名和正文中无关的同名词拼成“已披露”假象。以表标题所在行起，截取至下一
    编号标题的块；表格行和普通表格文本会保留在该块中。
    """
    if not terms.table_term or not raw_text:
        return False

    variants = [normalize_search_text(value) for value in table_term_variants(terms.table_term)]
    lines = raw_text.splitlines()
    for index, line in enumerate(lines):
        line_norm = normalize_search_text(line)
        if not any(variant and variant in line_norm for variant in variants):
            continue

        block = [line]
        for following in lines[index + 1:]:
            if _RAW_SECTION_HEADING_RE.match(following):
                break
            block.append(following)
        block_norm = normalize_search_text("\n".join(block))
        if not terms.item_terms:
            return True
        if any(normalize_search_text(item) in block_norm for item in terms.item_terms):
            return True
    return False


def _is_generic_atom(segment: str) -> bool:
    return segment in GENERIC_SEGMENTS or bool(_SHARE_SUFFIX_RE.fullmatch(segment))


def _is_generic_segment(segment: str) -> bool:
    """列名/期间/单位段（含合成形态）不参与条目词检索。

    原子停用表见 GENERIC_SEGMENTS。额外识别：
    - 段尾括号合成：金额（元）、本年度（份额一）→ 剥括号后命中原子停用
    - 占比列名：以「占」开头且含「比例」（如 占基金总资产的比例）
    「账面金额」等行/列口径词不是通用段，必须保留。
    """
    if _is_generic_atom(segment):
        return True
    stripped = _TRAILING_PAREN_RE.sub("", segment).strip()
    if stripped and stripped != segment and _is_generic_atom(stripped):
        return True
    if segment.startswith("占") and "比例" in segment:
        return True
    return False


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
    corpus_resolver: Callable[[str], SearchCorpus],
) -> dict:
    """对 field_missing 行做原文证据归因（就地改写）。

    整行所有缺失字段在各自来源报告语料中均无披露 → 改写 skipped；
    任一字段有披露 → 保持 field_missing（真缺口，attribution_reason=None）；
    不确定分支（前缀无法映射/语料为空/词为空/resolver 异常）→ 保守保留并标记原因。
    返回计数 {"field_missing_total", "attributed_skipped", "retained"}。
    """
    stats = {"field_missing_total": 0, "attributed_skipped": 0, "retained": 0}
    corpus_cache: dict[str, SearchCorpus] = {}

    def _corpus_for(run_id: str) -> SearchCorpus:
        if run_id not in corpus_cache:
            corpus_cache[run_id] = corpus_resolver(run_id)
        return corpus_cache[run_id]

    for result in results:
        if result.status != "field_missing" or not result.missing_fields:
            continue
        stats["field_missing_total"] += 1

        keep_reason: str | None = None
        undisclosed_labels: list[str] = []
        empty_labels: list[str] = []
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
            if corpus.is_empty():
                keep_reason = keep_reason or REASON_RAW_TEXT_EMPTY
                break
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
                # 无章节命中或 sections 缺失 → raw_text 表块兜底。
                # 不可跨全文拼接目录表名和正文同名词，否则会误把未列示的持仓项
                # 判成已披露。
                raw_norm = normalize_search_text(corpus.raw_text)
                if raw_norm:
                    verdict = (
                        "disclosed"
                        if field_is_disclosed_in_raw_block(terms, corpus.raw_text)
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

        if keep_reason is not None:
            result.attribution_reason = keep_reason
        stats["retained"] += 1

    return stats
