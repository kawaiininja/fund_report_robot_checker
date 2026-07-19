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
    with v4.app.test_request_context():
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
