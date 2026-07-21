#!/usr/bin/env python3
"""L3 黄金基准比对器：源 V4 JSON vs 目标项目 JSON → markdown 报告 + 比对日志。

用法:
    cd backend && python scripts/parity/compare_parity.py source.json target.json \
        --out ../docs/migration/parity/比对报告_华安2025_v1.md \
        --log ../docs/migration/parity/比对日志.md --label 华安2025_v1
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

TOL = 1e-9
TEXT_KEYS_HINT = ("名称", "简称", "地址", "日期")  # 仅供报告展示参考，不参与判定

SOURCE_STATUS_MAP = {
    "核对一致": "pass",
    "核对不一致": "failed",
    "所有基金无数据": "skipped",
    "所有基金不适用": "skipped",
    "文件未导入": "skipped",
}

# E1: 3.1 表_指标_期间（份额X） → 表_（份额X）_指标_期间
_RE_E1_31 = re.compile(
    r"^(3\.1 主要会计数据和财务指标)_(.+?)_(本年度|上年度|前年度)（(份额[一二三四五])）$"
)
# E4: 3.2.1 表名（份额X）_ → 表名_（份额X）_
_RE_E4_321 = re.compile(
    r"^(3\.2\.1 基金份额净值增长率及同期业绩比较基准)（(份额[一二三四五])）_"
)
# E2: 基金合同生效日（YYYY年M月D日） → 基金合同生效日
_RE_E2_DATE = re.compile(r"(基金合同生效日)（[^）]+）")


def _norm_source_result(result: str) -> str:
    return SOURCE_STATUS_MAP.get(result, result)


def _nums_equal(a, b) -> bool:
    if a is None or b is None:
        return a is None and b is None
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return abs(a - b) <= TOL
    return a == b


def _norm_extraction_key(key: str) -> str:
    """提取字段命名归一（E1/E2/E3/E4），把两侧同义键收成同一规范键。

    - E3：附注号键忽略 ``审计报告_`` 前缀
    - E2：去掉「基金合同生效日」后嵌入的日期
    - E4：``表名（份额X）_`` → ``表名_（份额X）_``
    - E1：``表_指标_期间（份额X）`` → ``表_（份额X）_指标_期间``
    """
    k = key
    if k.startswith("审计报告_") and "附注号" in k:
        k = k[len("审计报告_"):]
    k = _RE_E2_DATE.sub(r"\1", k)
    k = _RE_E4_321.sub(r"\1_（\2）_", k)
    m = _RE_E1_31.match(k)
    if m:
        prefix, metric, period, share = m.groups()
        k = f"{prefix}_（{share}）_{metric}_{period}"
    return k


def _compare_field_pair(out: dict, display_key: str, s: dict, t: dict) -> None:
    """比较一对已对齐字段，结果写入 out（numeric_equal / numeric_diff / text_pending）。"""
    sv, tv = s.get("value"), t.get("value")
    if sv is not None or tv is not None:
        if _nums_equal(sv, tv):
            out["numeric_equal"] += 1
        else:
            out["numeric_diff"].append({"key": display_key, "source": sv, "target": tv})
    else:
        if (s.get("raw") or "") != (t.get("raw") or ""):
            out["text_pending"].append({
                "key": display_key,
                "source": s.get("raw") or "",
                "target": t.get("raw") or "",
            })


def _compare_extraction(src: dict, tgt: dict) -> dict:
    """先按原始键精确对齐，再对剩余孤儿按命名归一（E1–E4）做别名配对。"""
    out = {
        "total_source": len(src), "total_target": len(tgt),
        "numeric_equal": 0, "numeric_diff": [], "text_pending": [],
        "alias_matched": 0,
        "only_in_source": [],
        "only_in_target": [],
    }

    exact = sorted(src.keys() & tgt.keys())
    for key in exact:
        _compare_field_pair(out, key, src[key], tgt[key])

    rem_s = {k: src[k] for k in src.keys() - tgt.keys()}
    rem_t = {k: tgt[k] for k in tgt.keys() - src.keys()}

    # 别名索引：规范键 → [(raw_key, entry), ...]
    def _alias_index(d: dict) -> dict[str, list[tuple[str, dict]]]:
        idx: dict[str, list[tuple[str, dict]]] = {}
        for raw, entry in d.items():
            idx.setdefault(_norm_extraction_key(raw), []).append((raw, entry))
        for lst in idx.values():
            lst.sort(key=lambda x: x[0])
        return idx

    si, ti = _alias_index(rem_s), _alias_index(rem_t)
    alias_pairs: list[tuple[str, str]] = []
    for nk in sorted(si.keys() & ti.keys()):
        for (sk, s), (tk, t) in zip(si[nk], ti[nk]):
            display = sk if sk == tk else f"{sk} ↔ {tk}"
            _compare_field_pair(out, display, s, t)
            out["alias_matched"] += 1
            alias_pairs.append((sk, tk))
            rem_s.pop(sk, None)
            rem_t.pop(tk, None)
        # 同规范键多出的一侧仍留在 rem_*（下面进孤儿）

    # E3 残余：源仅有无前缀附注号，目标同义键（常带 审计报告_）已在精确对齐中计过 —
    # 值一致则吸收源孤儿，不再重复计入 numeric_equal。
    tgt_by_norm: dict[str, list[tuple[str, dict]]] = {}
    for tk, tentry in tgt.items():
        tgt_by_norm.setdefault(_norm_extraction_key(tk), []).append((tk, tentry))
    for sk in list(rem_s):
        if "附注号" not in sk:
            continue
        nk = _norm_extraction_key(sk)
        sentry = rem_s[sk]
        for tk, tentry in tgt_by_norm.get(nk, []):
            sv, tv = sentry.get("value"), tentry.get("value")
            same_num = _nums_equal(sv, tv)
            same_raw = (sentry.get("raw") or "") == (tentry.get("raw") or "")
            if (sv is not None or tv is not None) and same_num or (
                    sv is None and tv is None and same_raw):
                out["alias_matched"] += 1
                alias_pairs.append((sk, tk))
                rem_s.pop(sk, None)
                break

    out["only_in_source"] = sorted(rem_s)
    out["only_in_target"] = sorted(rem_t)
    out["alias_pairs"] = alias_pairs
    return out


def _norm_formula(formula: str) -> str:
    """公式归一：去除全部空白（含换行）。rule_no 两侧编号体系不同（源序号 vs 目标 UFA-n），
    对齐键只能是 (scope, 归一化公式)。"""
    return "".join((formula or "").split())


def _index_recon(rows: list[dict], is_source: bool) -> dict:
    """按 (scope, 归一化公式) 分组；同一公式可能出现多次（源重复序号/目标多 scope 编号），保留全部。"""
    indexed: dict[tuple[str, str], list[dict]] = {}
    for r in rows:
        result = _norm_source_result(r["result"]) if is_source else r["result"]
        key = (r["scope"], _norm_formula(r.get("formula", "")))
        indexed.setdefault(key, []).append({
            "formula": r.get("formula", ""), "result": result,
            "raw_result": r["result"], "detail": r.get("detail", ""),
            "rule_no": r["rule_no"],
        })
    return indexed


def _compare_recon(src_rows: list[dict], tgt_rows: list[dict]) -> dict:
    src, tgt = _index_recon(src_rows, True), _index_recon(tgt_rows, False)
    out = {"aligned": 0, "equivalent_skipped": 0, "conclusion_diff": [],
           "only_in_source": [], "only_in_target": []}
    for key in sorted(src.keys() & tgt.keys()):
        pairs = zip(src[key], tgt[key])
        for s, t in pairs:
            out["aligned"] += 1
            if s["result"] != t["result"]:
                out["conclusion_diff"].append({
                    "scope": key[0], "rule_no": f"{s['rule_no']}↔{t['rule_no']}",
                    "source_result": s["raw_result"],
                    "target_result": t["raw_result"],
                    "formula": s["formula"],
                })
        for s in src[key][len(tgt[key]):]:
            out["only_in_source"].append({"scope": key[0], "rule_no": s["rule_no"], "formula": s["formula"]})
        for t in tgt[key][len(src[key]):]:
            out["only_in_target"].append({"scope": key[0], "rule_no": t["rule_no"], "formula": t["formula"]})
    for key in sorted(src.keys() - tgt.keys()):
        out["only_in_source"] += [{"scope": key[0], "rule_no": s["rule_no"], "formula": s["formula"]}
                                  for s in src[key]]
    for key in sorted(tgt.keys() - src.keys()):
        for t in tgt[key]:
            # cross 等价：源无历史文件不跑 cross，目标全部 skipped —— 语义等价，不计孤儿
            if key[0] == "cross" and t["result"] == "skipped" and not any(
                    r["scope"] == "cross" for r in src_rows):
                out["equivalent_skipped"] += 1
            else:
                out["only_in_target"].append({"scope": key[0], "rule_no": t["rule_no"], "formula": t["formula"]})
    return out


def compare_reports(source: dict, target: dict) -> dict:
    report = {
        "extraction": _compare_extraction(source.get("extraction", {}), target.get("extraction", {})),
        "recon": _compare_recon(source.get("recon", []), target.get("recon", [])),
    }
    e, r = report["extraction"], report["recon"]
    if e["numeric_diff"] or r["conclusion_diff"]:
        verdict = "不一致"
    elif e["text_pending"] or e["only_in_source"] or e["only_in_target"] \
            or r["only_in_source"] or r["only_in_target"]:
        verdict = "待确认"
    else:
        verdict = "一致"
    report["verdict"] = verdict
    return report


def render_markdown(report: dict) -> str:
    e, r = report["extraction"], report["recon"]
    lines = [
        "# L3 黄金基准比对报告", "",
        f"**总结论：{report['verdict']}**", "",
        "## 提取字段比对", "",
        f"- 源字段数 {e['total_source']}，目标字段数 {e['total_target']}，数值一致 {e['numeric_equal']}",
        f"- 命名归一配对 {e.get('alias_matched', 0)} 对（E1/E2/E3/E4，已计入上方数值一致/差异）",
        f"- 数值不一致 {len(e['numeric_diff'])} 项：",
    ]
    lines += [f"  - `{d['key']}`：源={d['source']}，目标={d['target']}" for d in e["numeric_diff"]]
    lines.append(f"- 待人工确认（文本/命名差异）{len(e['text_pending'])} 项：")
    lines += [f"  - `{d['key']}`：源「{d['source']}」↔ 目标「{d['target']}」" for d in e["text_pending"]]
    lines.append(f"- 仅源有 {len(e['only_in_source'])} 项 / 仅目标有 {len(e['only_in_target'])} 项：")
    lines += [f"  - 仅源: `{k}`" for k in e["only_in_source"]]
    lines += [f"  - 仅目标: `{k}`" for k in e["only_in_target"]]
    lines += ["", "## 勾稽结果比对", "",
              f"- 对齐规则 {r['aligned']} 条，结论不一致 {len(r['conclusion_diff'])} 条："]
    lines += [f"  - [{d['scope']}] `{d['rule_no']}`：源「{d['source_result']}」↔ 目标「{d['target_result']}」（{d['formula']}）"
              for d in r["conclusion_diff"]]
    if r["equivalent_skipped"]:
        lines.append(f"- 等价跳过 {r['equivalent_skipped']} 条（源无历史文件不跑 cross，目标全部 skipped，语义等价）")
    lines.append(f"- 单侧独有规则：仅源 {len(r['only_in_source'])} 条 / 仅目标 {len(r['only_in_target'])} 条（待人工确认）：")
    lines += [f"  - 仅源: [{d['scope']}] `{d['rule_no']}` {d['formula']}" for d in r["only_in_source"]]
    lines += [f"  - 仅目标: [{d['scope']}] `{d['rule_no']}` {d['formula']}" for d in r["only_in_target"]]
    lines += ["", "## 说明", "",
              "- 账务链路无真实文件，未进本次比对（由 G2 L3 golden 兑底）。",
              "- 提取命名归一：3.1/3.2.1 份额位序、生效日去日期、附注号忽略 `审计报告_` 前缀。",
              "- 待人工确认项经人工标注确认后闭环；数值不一致项按 §5.3 回退触发条件处理。"]
    return "\n".join(lines) + "\n"


def append_log(log_path: Path, report: dict, label: str) -> None:
    e, r = report["extraction"], report["recon"]
    entry = (
        f"\n## {label}（{datetime.now(timezone.utc).astimezone().isoformat(timespec='seconds')}）\n\n"
        f"- 结论：**{report['verdict']}**\n"
        f"- 提取：源 {e['total_source']} / 目标 {e['total_target']}，数值一致 {e['numeric_equal']}，"
        f"命名归一 {e.get('alias_matched', 0)}，"
        f"数值差异 {len(e['numeric_diff'])}，待确认 {len(e['text_pending'])}，"
        f"孤儿 {len(e['only_in_source'])}+{len(e['only_in_target'])}\n"
        f"- 勾稽：对齐 {r['aligned']}，结论差异 {len(r['conclusion_diff'])}，"
        f"等价跳过 {r['equivalent_skipped']}，"
        f"孤儿 {len(r['only_in_source'])}+{len(r['only_in_target'])}\n"
    )
    if log_path.is_file():
        text = log_path.read_text(encoding="utf-8")
    else:
        text = "# 并行运行比对日志\n"
    log_path.write_text(text.rstrip("\n") + "\n" + entry, encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description="L3 黄金基准比对")
    parser.add_argument("source", type=Path)
    parser.add_argument("target", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--log", type=Path, default=None)
    parser.add_argument("--label", default="run")
    args = parser.parse_args()

    source = json.loads(args.source.read_text(encoding="utf-8"))
    target = json.loads(args.target.read_text(encoding="utf-8"))
    report = compare_reports(source, target)
    args.out.write_text(render_markdown(report), encoding="utf-8")
    if args.log:
        append_log(args.log, report, args.label)
    print(f"verdict={report['verdict']} 报告→{args.out}")
    return 1 if report["verdict"] == "不一致" else 0


if __name__ == "__main__":
    sys.exit(main())
