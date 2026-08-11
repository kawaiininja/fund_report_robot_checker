#!/usr/bin/env python3
"""全库扫描勾稽公式字段地址 vs UFA 抽取地址的全/半角不匹配问题。

背景:
    公式中的字段地址（四层定位式）若使用半角标点（如 `:` `(` `)`），
    而源文档 / 抽取结果使用对应全角标点（`：` `（` `）`），字段查找将失败，
    表现为 `[提取缺失] 字段缺失` 类问题（即使源文档实际存在该字段）。

    本脚本扫描全部 4 张 recon_*_rule 表的公式字段引用，与 ufa_field_value
    实际抽取地址比对，定位「归一化后才匹配」的全/半角不匹配条目。

用法:
    cd backend
    python scripts/scan_full_half_width_mismatch.py
    python scripts/scan_full_half_width_mismatch.py --out-dir ./output

产出:
    <out-dir>/full_half_width_mismatch.csv  不匹配清单
    控制台摘要
"""

from __future__ import annotations

import argparse
import csv
import sys
from collections import Counter, defaultdict
from pathlib import Path

_BACKEND = Path(__file__).resolve().parents[1]
if str(_BACKEND) not in sys.path:
    sys.path.insert(0, str(_BACKEND))
if str(_BACKEND / "src") not in sys.path:
    sys.path.insert(0, str(_BACKEND / "src"))

from fund_extractor.reconciliation.formula_ast import (  # noqa: E402
    BinaryOp,
    Equation,
    Expression,
    FieldRef,
    FunctionCall,
    Number,
)
from fund_extractor.reconciliation.formula_parser import (  # noqa: E402
    FormulaParseError,
    FormulaParser,
)

# 全角→半角映射（含冒号；formula_compat_audit.py 的版本漏了冒号）
_FULLWIDTH_MAP = str.maketrans({
    "：": ":", "；": ";", "，": ",", "（": "(", "）": ")",
    "＋": "+", "－": "-", "＝": "=", "＞": ">", "＜": "<",
    "　": " ",
})

# 4 张勾稽规则表（独立业务表族）
RULE_TABLES = [
    ("recon_current_rule", "当期勾稽"),
    ("recon_cross_rule", "跨期勾稽"),
    ("recon_audit_report_rule", "审计报告勾稽"),
    ("recon_accounting_data_rule", "账务数据勾稽"),
]


def normalize(text: str) -> str:
    """全角→半角 + 空白收敛。"""
    return " ".join((text or "").translate(_FULLWIDTH_MAP).split())


def collect_field_refs(node: Expression, out: list[str]) -> None:
    """递归遍历 AST 收集所有 FieldRef.token。"""
    if isinstance(node, FieldRef):
        out.append(node.token)
    elif isinstance(node, BinaryOp):
        collect_field_refs(node.left, out)
        collect_field_refs(node.right, out)
    elif isinstance(node, FunctionCall):
        for arg in node.args:
            collect_field_refs(arg, out)
    # Number 无字段引用


def strip_report_prefix(token: str) -> str:
    """去掉字段地址的「报告类型_」前缀。

    公式字段: `一季报_6 开放式基金份额变动_...`
    UFA 地址: `6 开放式基金份额变动_...`（无报告类型前缀）
    """
    # 报告类型前缀只含中文/数字，不含空格；表序号后必有空格
    # 用第一个 `_` 分割：前半若无空格则视为报告类型前缀
    if "_" not in token:
        return token
    prefix, rest = token.split("_", 1)
    if prefix and " " not in prefix:
        return rest
    return token


def char_diffs(a: str, b: str) -> list[str]:
    """逐字符对比，返回差异描述列表（如 '：↔:'）。

    长度不同时按公共前缀对比，并标注长度差。
    """
    diffs: list[str] = []
    for i in range(min(len(a), len(b))):
        if a[i] != b[i]:
            diffs.append(f"{a[i]}↔{b[i]}")
            if len(diffs) >= 8:  # 限制输出长度
                break
    if len(a) != len(b):
        diffs.append(f"len {len(a)}↔{len(b)}")
    return diffs


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--out-dir",
        default=str(_BACKEND / "output"),
        help="报告输出目录",
    )
    args = parser.parse_args()

    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    from app.core.database import SessionLocal
    from app.models.models import (
        ExtElementRule,
        UFAFieldValue,
    )
    from sqlalchemy import text as sql_text

    db = SessionLocal()
    try:
        # 1. 收集全部 UFA 抽取地址（去重 + 按归一化形式分组检测内部不一致）
        all_addrs = {
            row[0]
            for row in db.query(UFAFieldValue.ufa_address).distinct().all()
            if row[0]
        }
        norm_addrs = {normalize(a): a for a in all_addrs}
        print(f"[1/4] UFA 抽取地址去重后共 {len(all_addrs)} 条")

        # 1b. 检测 UFA 内部全/半角不一致：归一化后相同但原始形式不同的地址
        #     这类地址会让公式（用某一种写法）对部分报告匹配、部分报告失败
        by_norm: dict[str, list[str]] = defaultdict(list)
        for a in all_addrs:
            by_norm[normalize(a)].append(a)
        ufa_internal_inconsistency: list[dict] = []
        for norm_key, originals in by_norm.items():
            if len(set(originals)) > 1:
                ufa_internal_inconsistency.append({
                    "normalized": norm_key,
                    "variants": originals,
                })
        print(f"       UFA 内部全/半角不一致地址 {len(ufa_internal_inconsistency)} 组")

        # 2. 遍历 4 张 recon 表，解析公式，收集字段引用
        fp = FormulaParser()
        total_formulas = 0
        parse_failures: list[dict] = []
        # 不匹配记录: 公式用半角、UFA 仅有全角（直接匹配失败）
        mismatches: list[dict] = []
        # 字段完全缺失（归一化后也不匹配）
        fully_missing: list[dict] = []
        # UFA 内部不一致风险: 公式能直接匹配，但 UFA 库里存在该字段的全/半角变体
        #   → 对用变体写法的报告会失败（规则 478 即属此类）
        internal_inconsistency_hits: list[dict] = []
        # 已按 (rule_no, token) 去重
        seen_refs: set[tuple[str, str]] = set()

        for table_name, label in RULE_TABLES:
            rows = db.execute(
                sql_text(f"SELECT rule_no, formula FROM {table_name}")
            ).all()
            for rule_no, formula in rows:
                if not formula:
                    continue
                total_formulas += 1
                try:
                    eq: Equation = fp.parse(formula)
                except FormulaParseError as e:
                    parse_failures.append({
                        "table": label, "rule_no": rule_no,
                        "formula": formula[:120], "error": str(e)[:80],
                    })
                    continue
                tokens: list[str] = []
                collect_field_refs(eq.left, tokens)
                collect_field_refs(eq.right, tokens)

                for tok in tokens:
                    tok = tok.strip()
                    if not tok:
                        continue
                    key = (rule_no, tok)
                    if key in seen_refs:
                        continue
                    seen_refs.add(key)

                    addr = strip_report_prefix(tok)
                    norm_addr = normalize(addr)

                    if addr in all_addrs:
                        # 直接匹配。但仍需检查 UFA 库里是否存在该地址的全/半角变体
                        # （变体存在 → 用变体写法的报告会匹配失败，规则 478 即如此）
                        variants = by_norm.get(norm_addr, [])
                        other_variants = [v for v in variants if v != addr]
                        if other_variants:
                            internal_inconsistency_hits.append({
                                "table": label,
                                "rule_no": rule_no,
                                "field_token": tok,
                                "address": addr,
                                "other_variants": "; ".join(other_variants),
                                "char_diffs": "; ".join(
                                    d for v in other_variants
                                    for d in char_diffs(addr, v)
                                ),
                            })
                        continue
                    if norm_addr in norm_addrs:
                        # 归一化后匹配 → 全/半角不匹配
                        matched_ufa = norm_addrs[norm_addr]
                        mismatches.append({
                            "table": label,
                            "rule_no": rule_no,
                            "field_token": tok,
                            "address": addr,
                            "normalized": norm_addr,
                            "matched_ufa_address": matched_ufa,
                            "char_diffs": "; ".join(char_diffs(addr, matched_ufa)),
                        })
                    else:
                        # 归一化后也不匹配 → 字段完全缺失（可能是未抽取或地址结构不同）
                        fully_missing.append({
                            "table": label,
                            "rule_no": rule_no,
                            "field_token": tok,
                            "address": addr,
                        })

        print(f"[2/4] 扫描 {total_formulas} 条公式，字段引用 {len(seen_refs)} 个唯一")
        print(f"      解析失败 {len(parse_failures)} 条")
        print(f"      全/半角不匹配（公式 vs UFA）{len(mismatches)} 个字段")
        print(f"      UFA 内部不一致命中公式 {len(internal_inconsistency_hits)} 个字段")
        print(f"      完全缺失 {len(fully_missing)} 个字段")

        # 3. 输出 CSV
        csv_path = out_dir / "full_half_width_mismatch.csv"
        with csv_path.open("w", newline="", encoding="utf-8-sig") as fh:
            writer = csv.DictWriter(fh, fieldnames=[
                "table", "rule_no", "field_token", "address",
                "normalized", "matched_ufa_address", "char_diffs",
            ])
            writer.writeheader()
            writer.writerows(mismatches)

        # UFA 内部不一致命中清单（规则 478 即属此类）
        incons_csv = out_dir / "ufa_internal_inconsistency_hits.csv"
        with incons_csv.open("w", newline="", encoding="utf-8-sig") as fh:
            writer = csv.DictWriter(fh, fieldnames=[
                "table", "rule_no", "field_token", "address",
                "other_variants", "char_diffs",
            ])
            writer.writeheader()
            writer.writerows(internal_inconsistency_hits)

        # 完全缺失清单（辅助排查）
        miss_csv = out_dir / "full_half_width_fully_missing.csv"
        with miss_csv.open("w", newline="", encoding="utf-8-sig") as fh:
            writer = csv.DictWriter(fh, fieldnames=["table", "rule_no", "field_token", "address"])
            writer.writeheader()
            writer.writerows(fully_missing)

        # 控制台摘要：全/半角不匹配按规则聚合
        print(f"\n[3/4] 全/半角不匹配（公式用半角、UFA 仅有全角）按规则聚合：")
        by_rule: dict[str, list[dict]] = defaultdict(list)
        for m in mismatches:
            by_rule[m["rule_no"]].append(m)
        for rule_no in sorted(by_rule.keys()):
            items = by_rule[rule_no]
            print(f"  规则 {rule_no} ({items[0]['table']}): {len(items)} 个字段不匹配")
            for it in items[:3]:
                print(f"    - {it['address']}")
                print(f"      归一化后命中: {it['matched_ufa_address']}")
                print(f"      差异: {it['char_diffs']}")
            if len(items) > 3:
                print(f"    ... 还有 {len(items) - 3} 个")

        # 控制台摘要：UFA 内部不一致命中
        print(f"\n[4/4] UFA 内部不一致命中公式（公式能匹配，但同字段有全/半角变体 → 部分报告会失败）：")
        incons_by_rule: dict[str, list[dict]] = defaultdict(list)
        for m in internal_inconsistency_hits:
            incons_by_rule[m["rule_no"]].append(m)
        for rule_no in sorted(incons_by_rule.keys()):
            items = incons_by_rule[rule_no]
            print(f"  规则 {rule_no} ({items[0]['table']}): {len(items)} 个字段有变体风险")
            for it in items[:3]:
                print(f"    - {it['address']}")
                print(f"      其他变体: {it['other_variants']}")
            if len(items) > 3:
                print(f"    ... 还有 {len(items) - 3} 个")

        # 不匹配字符类型统计
        char_counter: Counter[str] = Counter()
        for m in mismatches + internal_inconsistency_hits:
            for d in m["char_diffs"].split("; "):
                if d and not d.startswith("len"):
                    char_counter[d] += 1
        if char_counter:
            print(f"\n不匹配字符类型统计（含内部不一致）：")
            for pair, cnt in char_counter.most_common():
                print(f"  {pair}: {cnt} 处")

        print(f"\n产出：")
        print(f"  公式 vs UFA 不匹配清单: {csv_path}")
        print(f"  UFA 内部不一致命中清单: {incons_csv}")
        print(f"  完全缺失清单: {miss_csv}")
        if parse_failures:
            print(f"  解析失败 {len(parse_failures)} 条（需单独排查，未纳入扫描）")

        db.close()
        return 0
    except Exception:
        db.close()
        raise


if __name__ == "__main__":
    raise SystemExit(main())
