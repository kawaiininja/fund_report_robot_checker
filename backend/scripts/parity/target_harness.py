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
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import requests

BASE = os.environ.get("PARITY_BASE_URL", "http://127.0.0.1:8000").rstrip("/")
USER = os.environ.get("PARITY_USER", "admin")
PASSWORD = os.environ.get("PARITY_PASSWORD", "admin123")
RECON_SCOPES = ("current", "cross", "audit")
POLL_DONE_STATUSES = {"completed", "success", "done", "finished", "审核完成"}
POLL_BAD_STATUSES = {"failed", "error"}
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


def _parse_numeric_source(raw: str):
    """逐字复刻源 app_web_v4.parse_numeric 语义（规格 §3：两侧同一 parse_numeric 语义）。

    '-'/空串→0；去千分位与百分号（%→/100）；去尾部 份/元/万元；可解析→round(4)；否则原文返回。
    """
    text = (raw or "").strip()
    if not text or text == "-":
        return 0.0
    text_clean = text.replace(",", "").replace("，", "")
    is_percent = text_clean.endswith("%")
    if is_percent:
        text_clean = text_clean[:-1]
    text_clean = re.sub(r"[份元万元]+$", "", text_clean)
    try:
        num = float(text_clean)
        if is_percent:
            num /= 100.0
        return round(num, 4)
    except (ValueError, TypeError):
        return text


class Client:
    def __init__(self) -> None:
        self.s = requests.Session()
        resp = _check("login", self.s.post(f"{BASE}/api/auth/login",
                                           json={"username": USER, "password": PASSWORD}))
        token = resp.json()["access_token"]
        self.s.headers["Authorization"] = f"Bearer {token}"

    def ensure_fund(self, code: str, name: str) -> None:
        resp = _check("fund-list", self.s.get(f"{BASE}/api/funds", params={"page_size": 100}))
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
            if status in POLL_DONE_STATUSES:
                # 验证年报提取确实产生了 UFAExtractionRun，避免后端软失败后 audit-files 409
                check = _check("extract-verify",
                               self.s.get(f"{BASE}/api/reports/{report_id}/ufa-fields")).json()
                if not check.get("run_id"):
                    raise StageError("extract", "pipeline 完成但未生成 UFA 提取 run")
                return
            if status in POLL_BAD_STATUSES:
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
        # value 一律从 raw 按源 parse_numeric 语义推导（规格 §3 同一 parse_numeric 语义）；
        # API 的 numeric_value 对比例列预除了 100，与源语义不同，仅作 raw 为空时的兜底。
        extraction = {}
        resp = _check("export-fields", self.s.get(f"{BASE}/api/reports/{report_id}/ufa-fields"))
        for f in resp.json().get("fields", []):
            raw = f.get("raw_value") or ""
            value = _parse_numeric_source(raw) if raw.strip() else f.get("numeric_value")
            extraction[f["ufa_address"]] = {"raw": raw, "value": value}
        resp = _check("export-audit-fields", self.s.get(f"{BASE}/api/reports/{report_id}/audit-fields"))
        for f in resp.json().get("fields", []):
            raw = f.get("raw_value") or ""
            value = _parse_numeric_source(raw) if raw.strip() else f.get("numeric_value")
            extraction[f["key"]] = {"raw": raw, "value": value}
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
    for stage_path in [args.annual, *args.audit]:
        if not Path(stage_path).is_file():
            print(f"文件不存在: {stage_path}", file=sys.stderr)
            return 2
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
