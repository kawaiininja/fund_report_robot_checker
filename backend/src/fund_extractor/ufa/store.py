"""UFAStore — 内存字段值存储，勾稽阶段可复用"""

from decimal import Decimal
import re

from .address import ExtractedField


# Abstract field codes dictionary (empty since 2026-07).
# Previously mapped SHARE_BEGIN/NAV_GROWTH/HOLDER_INST_RATIO etc. to Chinese
# field name keywords for formula_alias resolution.  Removed because the
# keyword-based match was unable to distinguish share classes or time periods
# in multi-class funds and multi-period tables, causing false reconciliation
# failures.  These rules are now covered by DB-stored reconciliation rules
# with explicit UFA addresses.
_ABSTRACT_CODE_KEYWORDS: dict[str, tuple[str, ...]] = {}


class UFAStore:
    PREFIX_MAP = {
        "去年报": "去年年报",
        "前年报": "前年年报",
        "四季报": "4季度报",
        "三季报": "3季度报",
        "二季报": "2季度报",
        "一季报": "1季度报",
    }

    # 全角→半角标点归一映射。用于字段查找的兜底匹配：当公式字段地址用半角
    # 标点（如 `减:` `(元)`）而抽取结果用全角（`减：` `（元）`），或反之，
    # 精确匹配会失败，归一化后可命中。详见 scripts/scan_full_half_width_mismatch.py。
    _FULLWIDTH_PUNCT = str.maketrans({
        "：": ":", "；": ";", "，": ",", "（": "(", "）": ")",
        "＋": "+", "－": "-", "＝": "=", "＞": ">", "＜": "<",
        "　": " ",
    })

    def __init__(self):
        self._data: dict[str, Decimal] = {}
        self._field_keys: set[str] = set()
        self._raw_values: dict[str, str] = {}
        self._fields: list[ExtractedField] = []
        # (ufa, kept_text, ignored_text) — numeric or identifier conflicts
        self._duplicates: list[tuple[str, str, str]] = []
        # Lazily built tolerant-lookup map (date-paren / 费↔费用 variants → real key)
        self._tolerant_map: dict[str, str] | None = None
        # Lazily built full/half-width punctuation fallback map (norm → stored key)
        self._punct_map: dict[str, str] | None = None

    _DATE_PAREN_RE = re.compile(r"（\d{4}年\d{1,2}月\d{1,2}日）")
    # Note-table empty cells often use ASCII/Unicode dashes — not real conflicts.
    _BLANK_PLACEHOLDERS = frozenset({"", "-", "—", "–", "－"})

    def _norm(self, key: str) -> str:
        """Normalize whitespaces (spaces, newlines, tabs) in keys."""
        return re.sub(r"\s+", " ", key).strip()

    @classmethod
    def _punct_normalize(cls, key: str) -> str:
        """Aggressive normalization: whitespace + full-width→half-width punctuation.

        Used only for the punctuation-fallback lookup, not for stored keys, so
        existing tolerant-lookup regexes (which match full-width parens) are
        unaffected.
        """
        return re.sub(r"\s+", " ", key.translate(cls._FULLWIDTH_PUNCT)).strip()

    @classmethod
    def _is_blank_placeholder(cls, raw: str | None) -> bool:
        return (raw or "").strip() in cls._BLANK_PLACEHOLDERS

    def add(self, field: ExtractedField) -> None:
        self._fields.append(field)
        norm_ufa = self._norm(field.ufa)
        self._field_keys.add(norm_ufa)
        self._tolerant_map = None
        self._punct_map = None
        incoming_raw = field.raw_value or ""
        if norm_ufa in self._raw_values:
            kept_raw = self._raw_values[norm_ufa]
            if self._is_blank_placeholder(kept_raw) and not self._is_blank_placeholder(incoming_raw):
                # Upgrade placeholder first-wins raw when a real value arrives later.
                self._raw_values[norm_ufa] = incoming_raw
            elif (
                incoming_raw
                and kept_raw != incoming_raw
                and field.numeric_value is None
                and not self._is_blank_placeholder(incoming_raw)
                and not self._is_blank_placeholder(kept_raw)
            ):
                # Identifier conflict (no Decimal path); ignore blank/"-" placeholders.
                self._duplicates.append((norm_ufa, kept_raw, incoming_raw))
        else:
            self._raw_values[norm_ufa] = incoming_raw

        if field.numeric_value is not None:
            existing = self._data.get(norm_ufa)
            if existing is None:
                self._data[norm_ufa] = field.numeric_value
                if self._is_blank_placeholder(self._raw_values.get(norm_ufa)) and incoming_raw:
                    self._raw_values[norm_ufa] = incoming_raw
            elif existing != field.numeric_value:
                self._duplicates.append(
                    (norm_ufa, str(existing), str(field.numeric_value)),
                )

    def get(self, ufa_key: str) -> Decimal | None:
        norm_key = self._norm(ufa_key)
        value = self._data.get(norm_key)
        if value is not None:
            return value
        alias = self._norm(self.formula_alias(norm_key))
        value = self._data.get(alias)
        if value is not None:
            return value
        # Full/half-width punctuation fallback (：↔:, （↔(, etc.)
        punct_key = self._punct_lookup(norm_key) or self._punct_lookup(alias)
        if punct_key is not None:
            return self._data.get(punct_key)
        return None

    def get_raw(self, ufa_key: str) -> str | None:
        """Return first-wins raw text for a UFA key (preserves leading zeros)."""
        norm_key = self._norm(ufa_key)
        if norm_key in self._raw_values:
            return self._raw_values[norm_key]
        alias = self._norm(self.formula_alias(norm_key))
        if alias in self._raw_values:
            return self._raw_values[alias]
        # Full/half-width punctuation fallback
        punct_key = self._punct_lookup(norm_key) or self._punct_lookup(alias)
        if punct_key is not None and punct_key in self._raw_values:
            return self._raw_values[punct_key]
        return None

    def get_raw_by_formula_token(self, token: str) -> str | None:
        return self.get_raw(token)

    def get_by_formula_token(self, token: str) -> Decimal | None:
        norm_token = self._norm(token)
        value = self._data.get(norm_token)
        if value is not None:
            return value
        alias = self._norm(self.formula_alias(norm_token))
        value = self._data.get(alias)
        if value is not None:
            return value
        # Full/half-width punctuation fallback
        punct_key = self._punct_lookup(norm_token) or self._punct_lookup(alias)
        if punct_key is not None:
            return self._data.get(punct_key)
        return None

    def get_sub_table_values(self, token: str) -> list[tuple[str, Decimal]]:
        """Return numeric values stored under sub-table keys for a formula token."""
        norm_token = self._norm(token)
        alias = self.formula_alias(norm_token)
        prefix = f"{norm_token}_sub"
        alias_prefix = f"{alias}_sub"
        matches: list[tuple[str, Decimal]] = []
        seen: set[str] = set()
        for field in self._fields:
            if field.numeric_value is None or not field.sub_table:
                continue
            norm_ufa = self._norm(field.ufa)
            if norm_ufa.startswith(prefix) or norm_ufa.startswith(alias_prefix):
                if norm_ufa not in seen:
                    seen.add(norm_ufa)
                    matches.append((norm_ufa, field.numeric_value))
        return matches

    def has_sub_table_ambiguity(self, token: str) -> bool:
        """True when multiple sub-tables exist but the main-table token is absent."""
        if self.get_by_formula_token(token) is not None:
            return False
        return len(self.get_sub_table_values(token)) > 1

    def has_field(self, ufa_key: str) -> bool:
        norm_key = self._norm(ufa_key)
        if norm_key in self._field_keys:
            return True
        alias = self._norm(self.formula_alias(norm_key))
        if alias in self._field_keys:
            return True
        # Full/half-width punctuation fallback
        return (
            self._punct_lookup(norm_key) is not None
            or self._punct_lookup(alias) is not None
        )

    def is_blank_numeric_field(self, ufa_key: str) -> bool:
        norm_key = self._norm(ufa_key)
        if norm_key in self._raw_values:
            key = norm_key
        else:
            alias = self._norm(self.formula_alias(norm_key))
            if alias in self._raw_values:
                key = alias
            else:
                # Full/half-width punctuation fallback
                key = (
                    self._punct_lookup(norm_key)
                    or self._punct_lookup(alias)
                    or alias
                )
        return self._is_blank_placeholder(self._raw_values.get(key))

    def _punct_lookup(self, key: str) -> str | None:
        """Resolve full/half-width punctuation drift (：↔:, （↔(, etc.).

        Returns the stored key (whitespace-normalized original form) whose
        punctuation-normalized form equals the punctuation-normalized form of
        ``key``, or None. Lazily builds the mapping; invalidated on each add().
        """
        if self._punct_map is None:
            mapping: dict[str, str] = {}
            for field_key in self._field_keys:
                pn = self._punct_normalize(field_key)
                if pn != field_key:
                    mapping.setdefault(pn, field_key)
            self._punct_map = mapping
        return self._punct_map.get(self._punct_normalize(key))

    def _tolerant_lookup(self, key: str) -> str | None:
        """Resolve cross-year label drift: 基金合同生效日（YYYY年M月D日）日期括号、
        费用科目 费/费用 后缀差异（同一科目不同年份 PDF 写法不同）。"""
        if self._tolerant_map is None:
            mapping: dict[str, str] = {}
            for field_key in self._field_keys:
                stripped = self._DATE_PAREN_RE.sub("", field_key)
                if stripped != field_key:
                    mapping.setdefault(stripped, field_key)
                parts = field_key.split("_")
                for i, segment in enumerate(parts):
                    if "费用" in segment:
                        toggled = segment.replace("费用", "费")
                    elif "费" in segment:
                        toggled = segment.replace("费", "费用")
                    else:
                        continue
                    variant = "_".join(parts[:i] + [toggled] + parts[i + 1:])
                    mapping.setdefault(variant, field_key)
            self._tolerant_map = mapping
        return self._tolerant_map.get(key)

    def formula_alias(self, token: str) -> str:
        # Abstract code resolution was removed; skip to explicit UFA address matching below.
        if token in _ABSTRACT_CODE_KEYWORDS and self._field_keys:
            keywords = _ABSTRACT_CODE_KEYWORDS[token]
            for key in self._field_keys:
                if all(kw in key for kw in keywords):
                    return key
            # Partial match: try matching any single keyword
            for key in self._field_keys:
                if any(kw in key for kw in keywords):
                    return key

        # Match optional report prefix (like 去年报_)
        prefix = ""
        main_token = token
        prefix_match = re.match(
            r"^(去年报|前年报|中报|一季报|二季报|三季报|四季报|去年年报|前年年报|4季度报|3季度报|2季度报|1季度报)_(.+)$",
            token,
        )
        if prefix_match:
            raw_prefix = prefix_match.group(1)
            mapped_prefix = self.PREFIX_MAP.get(raw_prefix, raw_prefix)
            prefix = mapped_prefix + "_"
            main_token = prefix_match.group(2)

        # REITs / enterprise BS labels ↔ open-end fund labels.
        # Keep item_period order (7.1 keys are 项目_期间, not 期间_项目).
        for open_end, reit in (
            ("净资产合计", "所有者权益合计"),
            ("负债和净资产总计", "负债和所有者权益总计"),
        ):
            if open_end in main_token:
                alt = f"{prefix}{main_token.replace(open_end, reit)}"
                if alt in self._field_keys:
                    return alt
            elif reit in main_token:
                alt = f"{prefix}{main_token.replace(reit, open_end)}"
                if alt in self._field_keys:
                    return alt

        # Suffix / period reordering (e.g. _公允价值本年度 -> _本年度_公允价值)
        # 净资产合计 stays here for 7.3-style …_净资产合计上年度 tokens.
        # 7.1 REIT labels were resolved above before reordering.
        # 仅当重排后的 key 真实存在时才采用重排形式：PG 链路落库保持「项目_期间」
        # 原序（…_实收基金本年度），无条件重排会使 去年报_… 等带前缀 token 在
        # alias 路径上全部 miss，产生伪 field_missing。
        reordered_token = re.sub(
            r"_(合计|公允价值|公允价值变动|应计利息|成本|实收基金|未分配利润|净资产合计)(本年度|上年度|前年度)$",
            r"_\2_\1",
            main_token,
        )
        if reordered_token != main_token and f"{prefix}{reordered_token}" in self._field_keys:
            main_token = reordered_token

        # Match 3.1 table — accept both annual (本年度/上年度/前年度)
        # and semi-annual/quarterly (本期/上期/前期) period labels.
        match_31 = re.match(
            r"^(3\.1 主要会计数据和财务指标)_(.+)_(本年度|上年度|前年度|本期|上期|前期)（份额([一二三四五六])）$",
            main_token,
        )
        if match_31:
            table, item, period, share_no = match_31.groups()
            ret = f"{prefix}{table}_（份额{share_no}）_{item}_{period}"
            if ret in self._field_keys:
                return ret
            # 3.1 Item alias variants: 货币基金 (本期净值收益率 / 净值收益率 / 本期净收益率) ↔ 非货币基金 (本期基金份额净值增长率 / 份额净值增长率)
            item_variants = [item]
            if any(k in item for k in ("本期基金份额净值增长率", "份额净值增长率", "净值增长率")):
                for alt_item in ("本期净值收益率", "净值收益率", "本期净收益率"):
                    if alt_item not in item_variants:
                        item_variants.append(alt_item)
            elif any(k in item for k in ("本期净值收益率", "净值收益率", "本期净收益率")):
                for alt_item in ("本期基金份额净值增长率", "份额净值增长率"):
                    if alt_item not in item_variants:
                        item_variants.append(alt_item)
            for iv in item_variants:
                ret_iv = f"{prefix}{table}_（份额{share_no}）_{iv}_{period}"
                if ret_iv in self._field_keys:
                    return ret_iv
                ret_alt = self._try_period_alias(ret_iv)
                if ret_alt is not None:
                    return ret_alt

        # Fallback for 3.1 item aliases when formatted as table_share_item_period or table_item_period
        if "3.1 主要会计数据和财务指标" in main_token:
            for growth_kw in ("本期基金份额净值增长率", "份额净值增长率"):
                if growth_kw in main_token:
                    for yield_kw in ("本期净值收益率", "净值收益率", "本期净收益率"):
                        alt_31 = main_token.replace(growth_kw, yield_kw)
                        if f"{prefix}{alt_31}" in self._field_keys:
                            return f"{prefix}{alt_31}"
                        ret_alt = self._try_period_alias(f"{prefix}{alt_31}")
                        if ret_alt is not None:
                            return ret_alt
            for yield_kw in ("本期净值收益率", "净值收益率", "本期净收益率"):
                if yield_kw in main_token:
                    for growth_kw in ("本期基金份额净值增长率", "份额净值增长率"):
                        alt_31 = main_token.replace(yield_kw, growth_kw)
                        if f"{prefix}{alt_31}" in self._field_keys:
                            return f"{prefix}{alt_31}"
                        ret_alt = self._try_period_alias(f"{prefix}{alt_31}")
                        if ret_alt is not None:
                            return ret_alt

        # Fallback for 7.4.7.2 / 6.4.7.2 交易性金融资产 (货币基金: 按实际利率计算的账面价值 ↔ 公允价值)
        if any(sec in main_token for sec in ("7.4.7.2", "6.4.7.2", "7.4.8.2")) and "交易性金融资产" in main_token:
            if "公允价值" in main_token:
                alt_nav = main_token.replace("公允价值", "按实际利率计算的账面价值")
                if f"{prefix}{alt_nav}" in self._field_keys:
                    return f"{prefix}{alt_nav}"
            elif "按实际利率计算的账面价值" in main_token:
                alt_nav = main_token.replace("按实际利率计算的账面价值", "公允价值")
                if f"{prefix}{alt_nav}" in self._field_keys:
                    return f"{prefix}{alt_nav}"

        # Match other tables with share class
        match_other = re.match(r"^(.+)（份额([一二三四五六])）_(.+)$", main_token)
        if match_other:
            table_base, share_no, rest = match_other.groups()
            rest = re.sub(r"([一二三四五六1-9])_([^_]+)$", r"_\2", rest)
            ret = f"{prefix}{table_base}_（份额{share_no}）_{rest}"
            if ret in self._field_keys:
                return ret
            # Fallback for 债券合计 -> 债券
            if "债券合计" in ret:
                alt_ret = ret.replace("债券合计", "债券")
                if alt_ret in self._field_keys:
                    return alt_ret
            # Period alias fallback
            ret_alt = self._try_period_alias(ret)
            if ret_alt is not None:
                return ret_alt
            tolerant = self._tolerant_lookup(ret)
            if tolerant is not None:
                return tolerant
            # Current-side only: 年报章号公式 → 中报/季报提取键
            if not prefix:
                chapter_hit = self._chapter_remap_lookup(ret)
                if chapter_hit is not None:
                    return chapter_hit
            return ret

        # Tables without share class
        main_token = re.sub(r"([一二三四五六1-9])_([^_]+)$", r"_\2", main_token)
        ret = f"{prefix}{main_token}"
        if ret in self._field_keys:
            return ret
        if "债券合计" in ret:
            alt_ret = ret.replace("债券合计", "债券")
            if alt_ret in self._field_keys:
                return alt_ret
        # Period alias fallback
        ret_alt = self._try_period_alias(ret)
        if ret_alt is not None:
            return ret_alt
        tolerant = self._tolerant_lookup(ret)
        if tolerant is not None:
            return tolerant
        if not prefix:
            chapter_hit = self._chapter_remap_lookup(ret)
            if chapter_hit is not None:
                return chapter_hit
        return ret

    # Period aliases used when the formula references an annual-report column
    # name (本年度/上年度) but the extraction uses a different period label
    # (本期 for semi-annual/quarterly reports).
    # Also includes reverse mappings (本期→本年度) for rules that use 本期
    # but the extraction output uses 本年度.
    _PERIOD_ALIASES: dict[str, list[str]] = {
        "本年度": ["本期"],
        "上年度": ["上年度末"],
        "本期": ["本年度"],
        "上期": ["上年度"],
        "前期": ["前年度"],
    }

    def _try_period_alias(self, key: str) -> str | None:
        """Return an alias key with substituted period suffix, or None."""
        for original, alternates in self._PERIOD_ALIASES.items():
            if key.endswith(f"_{original}"):
                base = key[: -len(original) - 1]  # strip _original suffix
                for alt in alternates:
                    alt_key = f"{base}_{alt}"
                    if alt_key in self._field_keys:
                        return alt_key
        return None

    def _chapter_remap_lookup(self, key: str) -> str | None:
        """Map annual chapter numbers in a current-side key to midyear/quarter keys.

        Cross-period prefixed keys (去年年报_/中报_/…) keep their native chapter
        numbers and must not be remapped here.
        """
        from fund_extractor.utils.chapter_mapping import ANNUAL_TO_SEMI, ANNUAL_TO_QUARTERLY

        for mapping in (ANNUAL_TO_SEMI, ANNUAL_TO_QUARTERLY):
            for annual_prefix, target_prefix in mapping.items():
                if not key.startswith(annual_prefix):
                    continue
                alt = target_prefix + key[len(annual_prefix) :]
                if alt in self._field_keys:
                    return alt
                alt_period = self._try_period_alias(alt)
                if alt_period is not None:
                    return alt_period
                tolerant = self._tolerant_lookup(alt)
                if tolerant is not None:
                    return tolerant
                break
        return None

    @property
    def fields(self) -> list[ExtractedField]:
        return self._fields

    @property
    def count(self) -> int:
        return len(self._data)

    @property
    def duplicates(self) -> list[tuple[str, str, str]]:
        return self._duplicates

    @property
    def duplicate_count(self) -> int:
        return len(self._duplicates)

    def duplicate_details(self, limit: int = 20) -> list[dict[str, str]]:
        """Compact list for summary / issue messages."""
        rows: list[dict[str, str]] = []
        for ufa, kept, ignored in self._duplicates[: max(0, limit)]:
            rows.append({"ufa": ufa, "kept": kept, "ignored": ignored})
        return rows
