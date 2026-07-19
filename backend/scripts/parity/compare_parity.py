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


def _norm_source_result(result: str) -> str:
    return SOURCE_STATUS_MAP.get(result, result)


def _nums_equal(a, b) -> bool:
    if a is None or b is None:
        return a is None and b is None
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return abs(a - b) <= TOL
    return a == b


def _compare_extraction(src: dict, tgt: dict) -> dict:
    out = {
        "total_source": len(src), "total_target": len(tgt),
        "numeric_equal": 0, "numeric_diff": [], "text_pending": [],
        "only_in_source": sorted(k for k in src if k not in tgt),
        "only_in_target": sorted(k for k in tgt if k not in src),
    }
    for key in sorted(src.keys() & tgt.keys()):
        s, t = src[key], tgt[key]
        sv, tv = s.get("value"), t.get("value")
        if sv is not None or tv is not None:
            if _nums_equal(sv, tv):
                out["numeric_equal"] += 1
            else:
                out["numeric_diff"].append({"key": key, "source": sv, "target": tv})
        else:
            if (s.get("raw") or "") != (t.get("raw") or ""):
                out["text_pending"].append(
                    {"key": key, "source": s.get("raw") or "", "target": t.get("raw") or ""})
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
              "- 待人工确认项经人工标注确认后闭环；数值不一致项按 §5.3 回退触发条件处理。"]
    return "\n".join(lines) + "\n"


def append_log(log_path: Path, report: dict, label: str) -> None:
    e, r = report["extraction"], report["recon"]
    entry = (
        f"\n## {label}（{datetime.now(timezone.utc).astimezone().isoformat(timespec='seconds')}）\n\n"
        f"- 结论：**{report['verdict']}**\n"
        f"- 提取：源 {e['total_source']} / 目标 {e['total_target']}，数值一致 {e['numeric_equal']}，"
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
