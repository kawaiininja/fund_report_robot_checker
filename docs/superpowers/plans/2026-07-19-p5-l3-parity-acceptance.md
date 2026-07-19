# P5 — L3 黄金基准总比对 + 并行运行验收 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 用华安 2025 真实年报+审计报告对源 V4 与目标项目做 L3 黄金基准总比对，交付可复跑的三脚本比对 harness、首批比对报告、运行手册，并关闭 §5.2 验收三项残留。

**Architecture:** `backend/scripts/parity/` 三脚本——`source_harness.py`（import 源 app_web_v4.py，调 `_get_session` + `run_full_check_v2` 一把跑完年报/审计提取+勾稽，导出 JSON）、`target_harness.py`（requests 打活体 PG 应用全 HTTP 流程，导出同构 JSON）、`compare_parity.py`（纯函数字段级 diff → markdown 报告 + 追加比对日志）。漂移校验双跑（权威 xlsx↔DB、源配置表↔DB）作比对前提门禁。

**Tech Stack:** Python 3.12、requests、openpyxl、python-docx、pytest（仅 compare_parity 单测）、FastAPI 活体应用 + PostgreSQL。

## Global Constraints

- 仓库根：`/Users/amonmiao/Downloads/年报核对程序/数字员工/`；后端根 `backend/`（pytest 均在 `backend/` 下跑）。
- 源项目根：`/Users/amonmiao/Downloads/年报核对程序/年报核对程序/`（**注意是嵌套目录**），源文件 `app_web_v4.py` **只读，一行不动**；import 它有副作用仅为建 3 个 uploads 目录（:35-37），无服务启动（`app.run` 在 `if __name__ == '__main__'` :5238）。
- 真实文件（只读引用，不复制入 git）：年报 `../年报核对程序/《000072_华安稳健回报混合型证券投资基金2025年年度报告》.docx`；审计 `../年报核对程序/华安_F000072-02_华安稳健回报_年审报告_20251231.docx`（均相对仓库根的父目录）。基金：华安稳健回报，代码 000072，period_end 2025-12-31，report_year "2025"。
- 比对 JSON 契约（两侧同构；Task 2 定义、Task 3/4 产出、Task 6 消费）：

```json
{
  "meta": {"side": "source|target", "fund_code": "000072", "report_year": "2025", "generated_at": "ISO8601"},
  "extraction": {"<key>": {"raw": "str", "value": "number|null"}},
  "recon": [{"scope": "current|cross|audit", "rule_no": "str", "formula": "str", "result": "str", "detail": "str"}]
}
```

- 状态映射（源→规范值，compare_parity 内唯一出处）：`核对一致→pass`、`核对不一致→failed`、`所有基金无数据→skipped`、`所有基金不适用→skipped`、`文件未导入→skipped`；目标侧原生值为 `pass|failed|skipped|formula_parse_failed`。
- 数值一致判定：同一 `parse_numeric` 语义后精确相等，浮点容差 1e-9；`None` 与 `None` 相等，`None` 与任何数不等。
- 环境前提：Task 4-6 需要 PG（:5432）与后端应用（:8000）在跑；Task 1 含预检，不在跑则暂停并报告用户启动。**当前两者均未启动。**
- 账务链路不进比对（无真实账务文件，G2 golden 兑底，报告注明）。
- 回归基线：backend 30 failed + 15 errors 预置（含 test_robot 2 个日期 flaky 时过时不过）、`test_channel_u_e2e.py` collection error；frontend 205/205。不得新增失败。
- 提交风格：`feat(parity): ...` / `test(parity): ...` / `docs(parity): ...`。
- 产物归档目录 `docs/migration/parity/`（比对报告、双方 JSON、比对日志.md、漂移报告、验收记录.md 全部入 git）。

## 依赖顺序

Task 1 → Task 2 → Task 3 → Task 5 → Task 4 → Task 6 → Task 7
（Task 5 漂移门禁必须先于 Task 6 比对；Task 4/5 都需要 PG+应用在跑，若环境未就绪，Task 1-3 可先交付。）

---

### Task 1: L1 门禁验证 + 环境预检 + 验收记录骨架

**Files:**
- Create: `docs/migration/parity/验收记录.md`

**Interfaces:**
- Produces: `验收记录.md`（Task 7 补完 §5.2 全表）；环境预检结论（Task 4/5 是否可立即执行）。

- [ ] **Step 1: 跑 L1 公式门禁**

Run: `cd backend && python -m pytest tests/test_formula_compat.py -q 2>&1 | tail -3`
Expected: 全绿（基线 164 条失败已清零）。**若为红：停止本计划，把失败清单报告用户**（§5.2 硬门槛，修复超出本计划范围）。

- [ ] **Step 2: 环境预检**

Run: `lsof -i :5432 -sTCP:LISTEN; lsof -i :8000 -sTCP:LISTEN`
记录两者状态写入验收记录。不在跑 → 在报告中标注「Task 4-6 待环境」，并明确告知用户需启动 PG 与后端（`cd backend && uvicorn app.main:app --port 8000`）。

- [ ] **Step 3: 写验收记录骨架**

创建 `docs/migration/parity/验收记录.md`：

```markdown
# P5 验收记录（§5.2 checklist）

| 验收项 | 状态 | 证据 |
|--------|------|------|
| 对齐矩阵评审完毕（缺失项均有 L3 证据或废弃决定） | ✅ | P0_功能对齐矩阵.md G1-G6 全部完成（G1 于 2026-07-19 完成，f44446d..224c600） |
| L1 公式门禁 100% 通过 | ✅/❌（按实填） | test_formula_compat.py <N> passed（2026-07-19 实跑） |
| L3 黄金基准比对报告评审通过 | ⏳ | 待 Task 6 |
| 编辑器路线 A 上线，路线 B 归档 | ✅ | 路线 A f44446d 已上线；路线 B 废弃决定见 路线B废弃决定.md（Task 7） |
| xlsx↔DB 漂移校验接入 | ⏳ | 待 Task 5（真库首跑 + 周检约定入手册） |
| 新路由全部挂在目标认证之下 | ✅ | audit_data.py require_role/admin 系列（G1 总评审核验） |
| 并行运行 ≥2 周 | ⏳ 观察期 | 起始日 2026-07-19，期满 2026-08-02，见 比对日志.md |

## 环境预检（2026-07-19）
- PG :5432：<在跑/未启动>
- 后端 :8000：<在跑/未启动>
```

- [ ] **Step 4: Commit**

```bash
git add docs/migration/parity/验收记录.md
git commit -m "docs(parity): P5 验收记录骨架 + L1 门禁验证"
```

---

### Task 2: compare_parity.py — 纯函数比对器 + 单测

**Files:**
- Create: `backend/scripts/parity/__init__.py`（空文件）
- Create: `backend/scripts/parity/compare_parity.py`
- Test: `backend/tests/test_compare_parity.py`

**Interfaces:**
- Consumes: Global Constraints 的 JSON 契约与状态映射。
- Produces（Task 6 与手册引用）：`compare_reports(source: dict, target: dict) -> dict`（报告模型）、`render_markdown(report: dict) -> str`、`append_log(log_path: Path, report: dict, label: str) -> None`、CLI `python scripts/parity/compare_parity.py SOURCE.json TARGET.json --out 报告.md [--log 比对日志.md --label 标签]`。

报告模型（compare_reports 返回）：

```python
{
  "extraction": {
    "total_source": int, "total_target": int,
    "numeric_equal": int,
    "numeric_diff": [{"key": str, "source": float|None, "target": float|None}],
    "text_pending": [{"key": str, "source": str, "target": str}],   # value 都为 None 且 raw 不同 → 待人工确认
    "only_in_source": [str], "only_in_target": [str],
  },
  "recon": {
    "aligned": int,
    "conclusion_diff": [{"scope": str, "rule_no": str, "source_result": str, "target_result": str, "formula": str}],
    "only_in_source": [{"scope": str, "rule_no": str, "formula": str}],
    "only_in_target": [{"scope": str, "rule_no": str, "formula": str}],
  },
  "verdict": "一致" | "待确认" | "不一致",
}
```

verdict 规则：`numeric_diff` 或 `conclusion_diff` 非空 → "不一致"；否则 `text_pending` 或任一 orphan 区非空 → "待确认"；否则 "一致"。

- [ ] **Step 1: 写失败测试** `backend/tests/test_compare_parity.py`

```python
"""compare_parity 纯函数比对器单测。"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.parity.compare_parity import (
    SOURCE_STATUS_MAP,
    append_log,
    compare_reports,
    render_markdown,
)


def _side(side, extraction=None, recon=None):
    return {
        "meta": {"side": side, "fund_code": "000072", "report_year": "2025",
                 "generated_at": "2026-07-19T00:00:00"},
        "extraction": extraction or {},
        "recon": recon or [],
    }


def _recon(scope="current", rule_no="G-001", formula="[A] = [B]", result="pass"):
    return {"scope": scope, "rule_no": rule_no, "formula": formula,
            "result": result, "detail": ""}


class TestExtractionCompare:
    def test_identical_is_clean(self):
        src = _side("source", {"K1": {"raw": "100", "value": 100.0},
                               "名称": {"raw": "华安", "value": None}})
        tgt = _side("target", {"K1": {"raw": "100.0", "value": 100.0},
                               "名称": {"raw": "华安", "value": None}})
        report = compare_reports(src, tgt)
        assert report["verdict"] == "一致"
        assert report["extraction"]["numeric_equal"] == 1
        assert not report["extraction"]["text_pending"]

    def test_numeric_diff_is_inconsistent(self):
        src = _side("source", {"K1": {"raw": "100", "value": 100.0}})
        tgt = _side("target", {"K1": {"raw": "101", "value": 101.0}})
        report = compare_reports(src, tgt)
        assert report["verdict"] == "不一致"
        assert report["extraction"]["numeric_diff"] == [
            {"key": "K1", "source": 100.0, "target": 101.0}]

    def test_text_diff_goes_pending(self):
        src = _side("source", {"名称": {"raw": "华安稳健回报", "value": None}})
        tgt = _side("target", {"名称": {"raw": "华安稳健回报混合", "value": None}})
        report = compare_reports(src, tgt)
        assert report["verdict"] == "待确认"
        assert len(report["extraction"]["text_pending"]) == 1

    def test_orphan_keys_partitioned(self):
        src = _side("source", {"A": {"raw": "1", "value": 1.0},
                               "B": {"raw": "2", "value": 2.0}})
        tgt = _side("target", {"B": {"raw": "2", "value": 2.0},
                               "C": {"raw": "3", "value": 3.0}})
        report = compare_reports(src, tgt)
        assert report["extraction"]["only_in_source"] == ["A"]
        assert report["extraction"]["only_in_target"] == ["C"]
        assert report["verdict"] == "待确认"

    def test_none_vs_number_is_diff(self):
        src = _side("source", {"K1": {"raw": "", "value": None}})
        tgt = _side("target", {"K1": {"raw": "0", "value": 0.0}})
        report = compare_reports(src, tgt)
        assert report["verdict"] == "不一致"
        assert report["extraction"]["numeric_diff"][0]["source"] is None


class TestReconCompare:
    def test_status_map_covers_source_values(self):
        assert SOURCE_STATUS_MAP["核对一致"] == "pass"
        assert SOURCE_STATUS_MAP["核对不一致"] == "failed"
        assert SOURCE_STATUS_MAP["所有基金无数据"] == "skipped"
        assert SOURCE_STATUS_MAP["所有基金不适用"] == "skipped"
        assert SOURCE_STATUS_MAP["文件未导入"] == "skipped"

    def test_aligned_and_mapped_conclusions(self):
        src = _side("source", recon=[_recon(result="核对一致"),
                                     _recon(rule_no="G-002", result="所有基金不适用")])
        tgt = _side("target", recon=[_recon(), _recon(rule_no="G-002", result="skipped")])
        report = compare_reports(src, tgt)
        assert report["verdict"] == "一致"
        assert report["recon"]["aligned"] == 2

    def test_conclusion_diff_detected(self):
        src = _side("source", recon=[_recon(result="核对不一致")])
        tgt = _side("target", recon=[_recon(result="pass")])
        report = compare_reports(src, tgt)
        assert report["verdict"] == "不一致"
        d = report["recon"]["conclusion_diff"][0]
        assert d["source_result"] == "核对不一致" and d["target_result"] == "pass"

    def test_orphan_rules_partitioned(self):
        src = _side("source", recon=[_recon(rule_no="G-001"), _recon(rule_no="G-009")])
        tgt = _side("target", recon=[_recon(rule_no="G-001"), _recon(rule_no="G-010")])
        report = compare_reports(src, tgt)
        assert [r["rule_no"] for r in report["recon"]["only_in_source"]] == ["G-009"]
        assert [r["rule_no"] for r in report["recon"]["only_in_target"]] == ["G-010"]
        assert report["verdict"] == "待确认"


class TestRenderAndLog:
    def test_render_sections(self):
        src = _side("source", {"K1": {"raw": "100", "value": 100.0}}, [_recon()])
        tgt = _side("target", {"K1": {"raw": "101", "value": 101.0}}, [_recon(result="failed")])
        md = render_markdown(compare_reports(src, tgt))
        assert "# L3 黄金基准比对报告" in md
        assert "不一致" in md
        assert "K1" in md and "G-001" in md
        assert "待人工确认" in md

    def test_append_log_creates_and_appends(self, tmp_path):
        log = tmp_path / "比对日志.md"
        report = compare_reports(_side("source"), _side("target"))
        append_log(log, report, "华安2025_v1")
        append_log(log, report, "华安2025_v2")
        text = log.read_text(encoding="utf-8")
        assert text.count("华安2025_v1") == 1 and text.count("华安2025_v2") == 1
        assert "# 并行运行比对日志" in text
```

- [ ] **Step 2: 运行测试确认失败**

Run: `cd backend && python -m pytest tests/test_compare_parity.py -v`
Expected: FAIL（`ModuleNotFoundError: scripts.parity.compare_parity`）

- [ ] **Step 3: 实现 compare_parity.py**

`backend/scripts/parity/__init__.py` 为空文件。`backend/scripts/parity/compare_parity.py` 完整实现：

```python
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
    return abs(a - b) <= TOL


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


def _index_recon(rows: list[dict], is_source: bool) -> dict:
    indexed = {}
    for r in rows:
        result = _norm_source_result(r["result"]) if is_source else r["result"]
        indexed[(r["scope"], r["rule_no"])] = {
            "formula": r.get("formula", ""), "result": result,
            "raw_result": r["result"], "detail": r.get("detail", ""),
        }
    return indexed


def _compare_recon(src_rows: list[dict], tgt_rows: list[dict]) -> dict:
    src, tgt = _index_recon(src_rows, True), _index_recon(tgt_rows, False)
    out = {"aligned": 0, "conclusion_diff": [], "only_in_source": [], "only_in_target": []}
    for key in sorted(src.keys() & tgt.keys()):
        out["aligned"] += 1
        if src[key]["result"] != tgt[key]["result"]:
            out["conclusion_diff"].append({
                "scope": key[0], "rule_no": key[1],
                "source_result": src[key]["raw_result"],
                "target_result": tgt[key]["raw_result"],
                "formula": src[key]["formula"],
            })
    for key in sorted(src.keys() - tgt.keys()):
        out["only_in_source"].append({"scope": key[0], "rule_no": key[1], "formula": src[key]["formula"]})
    for key in sorted(tgt.keys() - src.keys()):
        out["only_in_target"].append({"scope": key[0], "rule_no": key[1], "formula": tgt[key]["formula"]})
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
```

- [ ] **Step 4: 运行测试确认通过**

Run: `cd backend && python -m pytest tests/test_compare_parity.py -v`
Expected: 11 passed

- [ ] **Step 5: Commit**

```bash
git add backend/scripts/parity/__init__.py backend/scripts/parity/compare_parity.py backend/tests/test_compare_parity.py
git commit -m "feat(parity): L3 比对器 — 字段级 diff + 报告渲染 + 比对日志"
```

---

### Task 3: source_harness.py — 源侧黄金基准生成

**Files:**
- Create: `backend/scripts/parity/source_harness.py`

**Interfaces:**
- Consumes: 源 `app_web_v4.py` 的 `_get_session()`（:127-161）、`run_full_check_v2(sdata, report_year)`（:2332，内部完成年报提取+勾稽、审计提取+勾稽、账务尝试）、`parse_numeric`（源内，与目标 account.normalize 同源）。
- Produces: 符合契约的 source JSON；CLI `python scripts/parity/source_harness.py --annual <docx> --audit <docx> --year 2025 --fund-code 000072 --out source_golden.json`（`--audit` 可重复省略）。

背景（实现者须知）：`run_full_check_v2` 内部依次跑 `run_full_check`（年报 extract→selective→compress→当期/交叉勾稽）→ 审计三函数+审计勾稽（:2344-2400，遍历 `sdata['audit_files']`）→ 账务（无文件则 `文件未导入`）。结果落：`sdata['compress_wbs']`（年报压缩 wb，dict_key→{'wb','fund_code',...}）、`sdata['audit_compress_wbs']`（审计压缩 wb）、`sdata['current_results'/'cross_results'/'audit_results'/'account_results']`（每元素 dict：seq/formula/result/detail/check_type）。extraction 的 key→raw 从压缩 wb 活跃 sheet 第 2 行起读（A 列 key，B 列 raw）。

- [ ] **Step 1: 实现 source_harness.py**

```python
#!/usr/bin/env python3
"""源 V4 黄金基准生成：import app_web_v4 直调 run_full_check_v2，导出比对 JSON。

源项目只读；本脚本仅 sys.path 指向源目录做 import。源 import 副作用仅为创建 3 个
uploads 目录（app_web_v4.py:35-37），不启动服务。

用法:
    cd backend && python scripts/parity/source_harness.py \
        --annual "/Users/amonmiao/Downloads/年报核对程序/《000072_华安稳健回报混合型证券投资基金2025年年度报告》.docx" \
        --audit "/Users/amonmiao/Downloads/年报核对程序/华安_F000072-02_华安稳健回报_年审报告_20251231.docx" \
        --year 2025 --fund-code 000072 --out source_golden.json
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

SOURCE_ROOT = Path("/Users/amonmiao/Downloads/年报核对程序/年报核对程序")
sys.path.insert(0, str(SOURCE_ROOT))

import app_web_v4 as v4  # noqa: E402

RECON_SCOPES = ("current", "cross", "audit")


def _flat_keys(compress_wbs: dict) -> dict:
    """压缩 wb 活跃 sheet 第 2 行起 A=key B=raw → {key: {'raw', 'value'}}。"""
    out = {}
    for entry in compress_wbs.values():
        ws = entry["wb"].active
        for row in ws.iter_rows(min_row=2, values_only=True):
            if not row or not row[0]:
                continue
            key = str(row[0])
            raw = "" if row[1] is None else str(row[1])
            out[key] = {"raw": raw, "value": v4.parse_numeric(raw)}
    return out


def run(annual_path: str, audit_paths: list[str], report_year: str,
        fund_code: str, out_path: Path) -> dict:
    sdata = v4._get_session()
    sdata["word_files"] = [annual_path]
    sdata["history_files"] = []
    sdata["audit_files"] = list(audit_paths)
    sdata["account_files"] = []
    sdata["report_year"] = report_year

    v4.run_full_check_v2(sdata, report_year)

    extraction = _flat_keys(sdata.get("compress_wbs", {}))
    extraction.update(_flat_keys(sdata.get("audit_compress_wbs", {})))

    recon = []
    for scope in RECON_SCOPES:
        for r in sdata.get(f"{scope}_results", []) or []:
            recon.append({
                "scope": scope,
                "rule_no": str(r.get("seq", "")),
                "formula": str(r.get("formula", "")),
                "result": str(r.get("result", "")),
                "detail": str(r.get("detail", "") or ""),
            })

    payload = {
        "meta": {
            "side": "source", "fund_code": fund_code, "report_year": report_year,
            "generated_at": datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds"),
        },
        "extraction": extraction,
        "recon": recon,
    }
    out_path.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
    return payload


def main() -> int:
    parser = argparse.ArgumentParser(description="源 V4 黄金基准生成")
    parser.add_argument("--annual", required=True)
    parser.add_argument("--audit", action="append", default=[])
    parser.add_argument("--year", required=True)
    parser.add_argument("--fund-code", required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()

    for stage_path in [args.annual, *args.audit]:
        if not Path(stage_path).is_file():
            print(f"文件不存在: {stage_path}", file=sys.stderr)
            return 2
    payload = run(args.annual, args.audit, args.year, args.fund_code, args.out)
    print(f"extraction={len(payload['extraction'])} keys, recon={len(payload['recon'])} rules → {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
```

- [ ] **Step 2: 实跑验证（华安文件）**

Run:
```bash
cd backend && python scripts/parity/source_harness.py \
  --annual "/Users/amonmiao/Downloads/年报核对程序/《000072_华安稳健回报混合型证券投资基金2025年年度报告》.docx" \
  --audit "/Users/amonmiao/Downloads/年报核对程序/华安_F000072-02_华安稳健回报_年审报告_20251231.docx" \
  --year 2025 --fund-code 000072 --out /tmp/source_golden_smoke.json
```
Expected: 退出码 0，打印 extraction 数百至数千 keys、recon 数百条。若 `run_full_check_v2` 因 sdata 缺键报错，读源 `_get_session`（app_web_v4.py:127-161）补齐该键的默认值后重跑（不得改源文件）。用 python -c 抽查 JSON 里含 `审计报告_` 前缀 key 与 current/cross/audit 三 scope 均非空；任一为空则排查原因并在报告记录。

- [ ] **Step 3: Commit**

```bash
git add backend/scripts/parity/source_harness.py
git commit -m "feat(parity): 源 V4 黄金基准 harness（run_full_check_v2 直调）"
```

---

### Task 5: 漂移校验双跑（比对前提门禁）

**Files:**
- Create: `docs/migration/parity/drift_权威xlsx_vs_db.md`
- Create: `docs/migration/parity/drift_源配置表_vs_db.md`

**Interfaces:**
- Consumes: `backend/scripts/check_rules_drift.py`（已存在，退出码 0=无漂移）；PG 在跑。
- Produces: 两份漂移报告（入 git）；Task 6 的放行前提。

- [ ] **Step 1: 权威 xlsx ↔ DB**

Run: `cd backend && PYTHONPATH=. python scripts/check_rules_drift.py --out ../docs/migration/parity/drift_权威xlsx_vs_db.md`
Expected: 退出码 0。非零 → 停止，把报告交用户裁决（先消漂移再比对）。

- [ ] **Step 2: 源配置表 ↔ DB**（同一脚本换 xlsx 目录；配置文件名与 XLSX_SHEET_GROUPS 期望一致：表格提取规则表.xlsx / 勾稽规则表.xlsx / 基金信息表.xlsx / 账务数据提取规则表.xlsx）

Run: `cd backend && PYTHONPATH=. python scripts/check_rules_drift.py --xlsx-dir "/Users/amonmiao/Downloads/年报核对程序/配置表" --out ../docs/migration/parity/drift_源配置表_vs_db.md`
Expected: 退出码 0。非零 → 停止并报告用户（意味着源与目标跑的不是同一套规则，比对无意义）。

- [ ] **Step 3: Commit**

```bash
git add docs/migration/parity/drift_权威xlsx_vs_db.md docs/migration/parity/drift_源配置表_vs_db.md
git commit -m "docs(parity): 漂移校验真库首跑（权威xlsx↔DB、源配置表↔DB）"
```

---

### Task 4: target_harness.py — 目标侧 HTTP 全流程

**Files:**
- Create: `backend/scripts/parity/target_harness.py`

**Interfaces:**
- Consumes: 活体应用端点——`POST /api/auth/login`（{username,password}→access_token，auth.py:25）；`GET /api/funds` + `POST /api/funds`（funds.py:95，admin）；`POST /api/reports/upload`（multipart：file + fund_code + report_type + period_end，reports.py:343）；`POST /api/reports/{id}/audit`（→task_id，reports.py:441）+ `GET /api/tasks/{task_id}/progress`（tasks.py:72，轮询至完成）；`POST /api/reports/{id}/audit-files`（multipart 字段名 files，audit_data.py:30）；`GET /api/reports/{id}/ufa-fields`（reconciliation.py:268）；`GET /api/reports/{id}/ufa-reconciliations?scope=...`（reconciliation.py:313）；`GET /api/reports/{id}/audit-fields`（audit_data.py:60）。
- Produces: 符合契约的 target JSON；CLI `python scripts/parity/target_harness.py --annual <docx> --audit <docx> --period-end 2025-12-31 --fund-code 000072 --fund-name 华安稳健回报 --out target_result.json`。环境变量 `PARITY_BASE_URL`（默认 http://127.0.0.1:8000）、`PARITY_USER`（默认 admin）、`PARITY_PASSWORD`（默认 admin123）——凭据不落盘不入 git。
- 模板：`backend/scripts/run_local_audit_flow.py`（HTTP 调用形态照抄）。

- [ ] **Step 1: 实现 target_harness.py**

```python
#!/usr/bin/env python3
"""目标侧全流程 harness：HTTP 驱动活体 PG 应用，导出比对 JSON。

用法:
    cd backend && PARITY_PASSWORD=admin123 python scripts/parity/target_harness.py \
        --annual "<年报.docx>" --audit "<审计.docx>" \
        --period-end 2025-12-31 --fund-code 000072 --fund-name 华安稳健回报 \
        --out target_result.json
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import requests

BASE = os.environ.get("PARITY_BASE_URL", "http://127.0.0.1:8000").rstrip("/")
USER = os.environ.get("PARITY_USER", "admin")
PASSWORD = os.environ.get("PARITY_PASSWORD", "admin123")
RECON_SCOPES = ("current", "cross", "audit")
POLL_TIMEOUT_S = 600


class StageError(RuntimeError):
    """带阶段名的失败，便于定位 extract/audit/recon/export 哪步挂了。"""

    def __init__(self, stage: str, resp):
        body = resp.text[:500] if hasattr(resp, "text") else str(resp)
        super().__init__(f"[{stage}] HTTP {getattr(resp, 'status_code', '?')}: {body}")
        self.stage = stage


def _check(stage: str, resp: requests.Response, ok=(200, 201)) -> requests.Response:
    if resp.status_code not in ok:
        raise StageError(stage, resp)
    return resp


class Client:
    def __init__(self) -> None:
        self.s = requests.Session()
        resp = _check("login", self.s.post(f"{BASE}/api/auth/login",
                                           json={"username": USER, "password": PASSWORD}))
        token = resp.json()["access_token"]
        self.s.headers["Authorization"] = f"Bearer {token}"

    def ensure_fund(self, code: str, name: str) -> None:
        resp = _check("fund-list", self.s.get(f"{BASE}/api/funds", params={"page_size": 200}))
        funds = resp.json()
        items = funds.get("items", funds) if isinstance(funds, dict) else funds
        if any(f.get("code") == code for f in items):
            return
        _check("fund-create", self.s.post(f"{BASE}/api/funds", json={"code": code, "name": name}),
               ok=(200, 201, 409))

    def upload_annual(self, path: str, fund_code: str, period_end: str) -> str:
        with open(path, "rb") as fh:
            resp = _check("upload", self.s.post(
                f"{BASE}/api/reports/upload",
                files={"file": (Path(path).name, fh,
                                "application/vnd.openxmlformats-officedocument.wordprocessingml.document")},
                data={"fund_code": fund_code, "report_type": "annual", "period_end": period_end}))
        return str(resp.json()["id"])

    def run_pipeline(self, report_id: str) -> None:
        resp = _check("extract", self.s.post(f"{BASE}/api/reports/{report_id}/audit", json={}))
        task_id = resp.json()["task_id"]
        deadline = time.time() + POLL_TIMEOUT_S
        while time.time() < deadline:
            prog = _check("extract-poll", self.s.get(f"{BASE}/api/tasks/{task_id}/progress")).json()
            status = prog.get("status", "")
            if status in ("completed", "success", "done"):
                return
            if status in ("failed", "error"):
                raise StageError("extract", prog)
            time.sleep(2)
        raise StageError("extract", f"轮询超时（{POLL_TIMEOUT_S}s）")

    def upload_audit(self, report_id: str, path: str) -> None:
        with open(path, "rb") as fh:
            resp = _check("audit", self.s.post(
                f"{BASE}/api/reports/{report_id}/audit-files",
                files=[("files", (Path(path).name, fh,
                                  "application/vnd.openxmlformats-officedocument.wordprocessingml.document"))]))
        if not resp.json().get("success"):
            raise StageError("audit", resp)

    def export_fields(self, report_id: str) -> dict:
        extraction = {}
        resp = _check("export-fields", self.s.get(f"{BASE}/api/reports/{report_id}/ufa-fields"))
        for f in resp.json().get("fields", []):
            extraction[f["ufa_address"]] = {"raw": f.get("raw_value") or "",
                                            "value": f.get("numeric_value")}
        resp = _check("export-audit-fields", self.s.get(f"{BASE}/api/reports/{report_id}/audit-fields"))
        for f in resp.json().get("fields", []):
            extraction[f["key"]] = {"raw": f.get("raw_value") or "",
                                    "value": f.get("numeric_value")}
        return extraction

    def export_recon(self, report_id: str) -> list[dict]:
        recon = []
        for scope in RECON_SCOPES:
            resp = _check(f"export-recon-{scope}",
                          self.s.get(f"{BASE}/api/reports/{report_id}/ufa-reconciliations",
                                     params={"scope": scope, "page_size": 1000}))
            for r in resp.json().get("results", []):
                recon.append({"scope": scope,
                              "rule_no": str(r.get("rule_code", "")),
                              "formula": str(r.get("formula", "")),
                              "result": str(r.get("status", "")),
                              "detail": str(r.get("message", "") or "")})
        return recon


def run(annual_path: str, audit_paths: list[str], period_end: str, fund_code: str,
        fund_name: str, out_path: Path) -> dict:
    client = Client()
    client.ensure_fund(fund_code, fund_name)
    report_id = client.upload_annual(annual_path, fund_code, period_end)
    client.run_pipeline(report_id)
    for audit_path in audit_paths:
        client.upload_audit(report_id, audit_path)
    payload = {
        "meta": {"side": "target", "fund_code": fund_code,
                 "report_year": period_end[:4],
                 "generated_at": datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")},
        "extraction": client.export_fields(report_id),
        "recon": client.export_recon(report_id),
    }
    out_path.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
    return payload


def main() -> int:
    parser = argparse.ArgumentParser(description="目标侧全流程 harness")
    parser.add_argument("--annual", required=True)
    parser.add_argument("--audit", action="append", default=[])
    parser.add_argument("--period-end", required=True)
    parser.add_argument("--fund-code", required=True)
    parser.add_argument("--fund-name", required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    try:
        payload = run(args.annual, args.audit, args.period_end,
                      args.fund_code, args.fund_name, args.out)
    except StageError as exc:
        print(f"失败: {exc}", file=sys.stderr)
        return 1
    print(f"extraction={len(payload['extraction'])} keys, recon={len(payload['recon'])} rules → {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
```

- [ ] **Step 2: 实跑验证（需 PG + 应用在跑）**

Run:
```bash
cd backend && python scripts/parity/target_harness.py \
  --annual "/Users/amonmiao/Downloads/年报核对程序/《000072_华安稳健回报混合型证券投资基金2025年年度报告》.docx" \
  --audit "/Users/amonmiao/Downloads/年报核对程序/华安_F000072-02_华安稳健回报_年审报告_20251231.docx" \
  --period-end 2025-12-31 --fund-code 000072 --fund-name 华安稳健回报 \
  --out /tmp/target_result_smoke.json
```
Expected: 退出码 0，extraction/recon 数量与源侧同量级。已知差异容忍并记录：progress 响应的完成状态字符串若不在 ("completed","success","done")，按实际响应调整集合；`ufa-reconciliations` 若拒绝 scope=audit（4xx），读 reconciliation.py:313 确认实际参数约束后修正（G1 已在 RECON_SCOPE_SHEETS 加 audit 映射，预期可用）。所有调整写入任务报告。

- [ ] **Step 3: Commit**

```bash
git add backend/scripts/parity/target_harness.py
git commit -m "feat(parity): 目标侧 HTTP 全流程 harness"
```

---

### Task 6: 首批华安端到端比对 + 证据归档

**Files:**
- Create: `docs/migration/parity/source_golden_华安2025_v1.json`
- Create: `docs/migration/parity/target_result_华安2025_v1.json`
- Create: `docs/migration/parity/比对报告_华安2025_v1.md`
- Create: `docs/migration/parity/比对日志.md`

**Interfaces:**
- Consumes: Task 2 的 CLI、Task 3/4 的 harness、Task 5 的双绿门禁。
- Produces: L3 验收证据（Task 7 在验收记录里引用）。

- [ ] **Step 1: 生成源侧 JSON**

Run: `cd backend && python scripts/parity/source_harness.py --annual "/Users/amonmiao/Downloads/年报核对程序/《000072_华安稳健回报混合型证券投资基金2025年年度报告》.docx" --audit "/Users/amonmiao/Downloads/年报核对程序/华安_F000072-02_华安稳健回报_年审报告_20251231.docx" --year 2025 --fund-code 000072 --out ../docs/migration/parity/source_golden_华安2025_v1.json`
Expected: 退出码 0。

- [ ] **Step 2: 生成目标侧 JSON**

Run: `cd backend && python scripts/parity/target_harness.py --annual "/Users/amonmiao/Downloads/年报核对程序/《000072_华安稳健回报混合型证券投资基金2025年年度报告》.docx" --audit "/Users/amonmiao/Downloads/年报核对程序/华安_F000072-02_华安稳健回报_年审报告_20251231.docx" --period-end 2025-12-31 --fund-code 000072 --fund-name 华安稳健回报 --out ../docs/migration/parity/target_result_华安2025_v1.json`
Expected: 退出码 0。

- [ ] **Step 3: 比对出报告 + 日志首条**

Run: `cd backend && python scripts/parity/compare_parity.py ../docs/migration/parity/source_golden_华安2025_v1.json ../docs/migration/parity/target_result_华安2025_v1.json --out ../docs/migration/parity/比对报告_华安2025_v1.md --log ../docs/migration/parity/比对日志.md --label 华安2025_v1`
Expected: 打印 verdict。**verdict=不一致 → 停止并报告用户**（§5.3 回退触发条件：无法解释的数值差异）；verdict=待确认 → 在报告「待人工确认」区逐条人工标注后交用户评审；verdict=一致 → 直接归档。

- [ ] **Step 4: Commit**

```bash
git add docs/migration/parity/source_golden_华安2025_v1.json docs/migration/parity/target_result_华安2025_v1.json docs/migration/parity/比对报告_华安2025_v1.md docs/migration/parity/比对日志.md
git commit -m "docs(parity): 首批华安2025 L3 比对证据"
```

---

### Task 7: 运行手册 + 路线 B 废弃决定 + 验收归档

**Files:**
- Create: `backend/scripts/parity/README.md`
- Create: `docs/migration/路线B废弃决定.md`
- Modify: `docs/migration/P0_功能对齐矩阵.md`（公式编辑行注记）
- Modify: `docs/migration/parity/验收记录.md`（Task 1 骨架 → 全量）

**Interfaces:**
- Consumes: Task 1-6 全部产物。
- Produces: P5 交付闭环；并行期 SOP。

- [ ] **Step 1: 写运行手册** `backend/scripts/parity/README.md`

```markdown
# P5 并行运行比对手册

## 环境准备
1. PG 在跑（:5432），后端在跑：`cd backend && uvicorn app.main:app --port 8000`
2. 凭据走环境变量：`PARITY_BASE_URL`（默认 http://127.0.0.1:8000）、`PARITY_USER`、`PARITY_PASSWORD`
3. 源项目只读引用：`/Users/amonmiao/Downloads/年报核对程序/年报核对程序/`

## 规则三方一致性（比对前提）
源 `配置表/` xlsx ↔ 权威 `docs/rule_engine/` xlsx ↔ DB 必须一致：
- 每批比对前：`PYTHONPATH=. python scripts/check_rules_drift.py`（退出码非零即停止比对，先消漂移）
- 首跑时另跑一次 `--xlsx-dir "<源项目>/配置表"` 确认源规则与 DB 一致；之后每周一人工复核一次
- 源配置表 ↔ 权威 xlsx 的人工核对：首跑逐文件比对 sheet 与行数，差异记录入比对日志

## 每批 SOP（2 周并行期，2026-07-19 → 2026-08-02）
1. 源侧：`python scripts/parity/source_harness.py --annual <年报.docx> [--audit <审计.docx>] --year <年> --fund-code <代码> --out ../docs/migration/parity/source_golden_<批次>.json`
2. 目标侧：`python scripts/parity/target_harness.py --annual <年报.docx> [--audit <审计.docx>] --period-end <YYYY-MM-DD> --fund-code <代码> --fund-name <名称> --out ../docs/migration/parity/target_result_<批次>.json`
3. 比对：`python scripts/parity/compare_parity.py <源.json> <目标.json> --out ../docs/migration/parity/比对报告_<批次>.md --log ../docs/migration/parity/比对日志.md --label <批次>`
4. verdict=不一致 → 按 §5.3 回退触发条件上报，停止本批；待确认 → 人工标注后归档
5. 提交当批产物

## 期满结论（2026-08-02 后）
汇总 比对日志.md：全部批次 verdict 均为「一致」或「待确认（已人工闭环）」→ 源项目可退役；
任一批出现无法复现/无法解释的差异 → 触发 §5.3 回退，源项目继续服役。

## 失败排查
- harness 报错带阶段名：[login]/[upload]/[extract]/[audit]/[export-*]——按阶段查应用日志
- 源侧 sdata 缺键：读源 `_get_session`（app_web_v4.py:127-161）确认默认值
```

- [ ] **Step 2: 写路线 B 废弃决定** `docs/migration/路线B废弃决定.md`

```markdown
# 路线 B（tkinter 公式编辑器过渡方案）废弃决定

**日期**：2026-07-19
**决定**：路线 B 不建设，正式废弃。

**背景**：模块迁移方案 V2 P3 规划路线 B 为过渡工具（tkinter 勾稽公式编辑器换绑新引擎，
`tools/formula_editor/`，预估 1 天），P4 路线 A（Web 化编辑器）上线后路线 B 归档。

**事实**：P3 从未实施（仓库无 `tools/formula_editor/`）；路线 A 已直接完成并上线
（f44446d，后端 batch-validate/dry-run + 前端三栏页面，L5 一致性随路线 A 任务验证）。

**理由**：路线 A 直接落地使过渡工具失去存在价值；维护一套 tkinter 工具只会增加
公式语法双轨风险。

**影响**：§5.2 验收项「编辑器路线 A 上线，路线 B 归档（或明确并存理由）」以本决定闭环。
```

- [ ] **Step 3: 更新 P0 矩阵注记**

在 `docs/migration/P0_功能对齐矩阵.md` 找到「公式编辑/实时验证/错误定位」行（:48），把备注列中「路线 B 过渡（tkinter 换引擎，1 天）→ 路线 A Web 化（复用③的 validate 接口）」改为「路线 A 已完成（f44446d，2026-07-18）；路线 B 废弃（见 路线B废弃决定.md）」。

- [ ] **Step 4: 补完验收记录**

把 Task 1 的 `验收记录.md` 中三个 ⏳ 更新：L3 报告 → ✅（链接 比对报告_华安2025_v1.md 与 verdict）；漂移校验 → ✅（链接两份 drift 报告 + 手册周检约定）；并行运行保持 ⏳ 观察期（起始 2026-07-19，期满 2026-08-02）。文末追加一节：

```markdown
## P5 交付物清单（2026-07-19）
- backend/scripts/parity/{source_harness,target_harness,compare_parity}.py + README.md
- backend/tests/test_compare_parity.py（11 例）
- 首批证据：source_golden/target_result/比对报告_华安2025_v1 + 比对日志.md
- 漂移报告 ×2；路线B废弃决定.md
- 说明：比对批次为 1 套真实文件（华安 2025，V2 原定 3 份以现有 1 套先行）；账务链路 G2 golden 兑底
```

- [ ] **Step 5: Commit**

```bash
git add backend/scripts/parity/README.md docs/migration/路线B废弃决定.md docs/migration/P0_功能对齐矩阵.md docs/migration/parity/验收记录.md
git commit -m "docs(parity): 并行运行手册 + 路线B废弃决定 + P5 验收归档"
```
