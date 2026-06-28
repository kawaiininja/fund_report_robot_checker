#!/usr/bin/env python3
"""Run a full local audit flow against a real 报告中心 DOCX sample."""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import requests

BASE_URL = "http://127.0.0.1:8000/api"
WORKSPACE = Path(__file__).resolve().parents[2].parent
DATA_ROOT = WORKSPACE / "数据提取"
REPORT_CENTER = DATA_ROOT / "报告中心"
SAMPLE_DOCX = REPORT_CENTER / "2025年年报" / "债券型" / "《000149_华安双债添利债券型证券投资基金2025年年度报告》.docx"


def login() -> dict[str, str]:
    resp = requests.post(
        f"{BASE_URL}/auth/login",
        json={"username": "admin", "password": "admin123"},
        timeout=30,
    )
    resp.raise_for_status()
    token = resp.json()["access_token"]
    print("[OK] 登录成功")
    return {"Authorization": f"Bearer {token}"}


def upload_report(headers: dict[str, str]) -> str:
    if not SAMPLE_DOCX.exists():
        raise FileNotFoundError(f"样例报告不存在: {SAMPLE_DOCX}")

    with SAMPLE_DOCX.open("rb") as handle:
        resp = requests.post(
            f"{BASE_URL}/reports/upload",
            headers=headers,
            files={
                "file": (
                    SAMPLE_DOCX.name,
                    handle,
                    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                )
            },
            data={
                "fund_code": "000149",
                "report_type": "annual",
                "period_end": "2025-12-31",
            },
            timeout=120,
        )
    if resp.status_code not in (200, 201):
        raise RuntimeError(f"上传失败 HTTP {resp.status_code}: {resp.text[:500]}")
    report_id = resp.json()["id"]
    print(f"[OK] 上传成功 report_id={report_id}")
    return report_id


def trigger_audit(report_id: str, headers: dict[str, str]) -> str:
    resp = requests.post(
        f"{BASE_URL}/reports/{report_id}/audit",
        headers=headers,
        json={"force_rerun": True, "llm_review": True},
        timeout=30,
    )
    if resp.status_code not in (200, 202):
        raise RuntimeError(f"触发审核失败 HTTP {resp.status_code}: {resp.text[:500]}")
    task_id = resp.json()["task_id"]
    print(f"[OK] 审核已触发 task_id={task_id}")
    return task_id


def poll_task(task_id: str, headers: dict[str, str], timeout_sec: int = 600) -> dict:
    start = time.time()
    last_stage = ""
    while time.time() - start < timeout_sec:
        resp = requests.get(f"{BASE_URL}/tasks/{task_id}/progress", headers=headers, timeout=30)
        resp.raise_for_status()
        data = resp.json()
        stage = data.get("stage") or data.get("status") or ""
        if stage != last_stage:
            print(f"  ... {stage} ({data.get('progress', '')})")
            last_stage = stage
        status = (data.get("status") or "").lower()
        if status in {"completed", "done", "finished", "审核完成", "success"}:
            return data
        if status in {"failed", "error"}:
            raise RuntimeError(f"审核失败: {json.dumps(data, ensure_ascii=False)[:800]}")
        time.sleep(3)
    raise TimeoutError(f"审核超时 task_id={task_id}")


def fetch_summary(report_id: str, headers: dict[str, str]) -> dict:
    report = requests.get(f"{BASE_URL}/reports/{report_id}", headers=headers, timeout=30)
    report.raise_for_status()
    issues = requests.get(
        f"{BASE_URL}/issues",
        headers=headers,
        params={"report_id": report_id, "page_size": 100},
        timeout=30,
    )
    issues.raise_for_status()
    content = requests.get(
        f"{BASE_URL}/reports/{report_id}/content",
        headers=headers,
        timeout=60,
    )
    content.raise_for_status()
    return {
        "report": report.json(),
        "issues": issues.json(),
        "content": {
            "total_sections": content.json().get("total_sections"),
            "content_html_len": len(content.json().get("content_html") or ""),
        },
    }


def fetch_ufa_summary(report_id: str) -> dict:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from app.core.database import SessionLocal
    from app.models.models import (
        UFAExtractionRun,
        UFAFieldValue,
        UFAReconciliationResult,
        UFAReconciliationRun,
    )

    db = SessionLocal()
    try:
        extract_runs = db.query(UFAExtractionRun).filter(UFAExtractionRun.report_id == report_id).all()
        field_count = db.query(UFAFieldValue).filter(UFAFieldValue.report_id == report_id).count()
        recon_runs = db.query(UFAReconciliationRun).join(UFAExtractionRun).filter(
            UFAExtractionRun.report_id == report_id
        ).all()
        channel_u_issues = db.query(UFAReconciliationResult).join(UFAReconciliationRun).join(
            UFAExtractionRun
        ).filter(UFAExtractionRun.report_id == report_id).count()
        latest = extract_runs[-1] if extract_runs else None
        return {
            "extract_runs": len(extract_runs),
            "field_values": field_count,
            "reconciliation_runs": len(recon_runs),
            "reconciliation_results": channel_u_issues,
            "engine": (latest.summary or {}).get("engine") if latest else None,
            "fields_extracted": (latest.summary or {}).get("fields_extracted") if latest else None,
        }
    finally:
        db.close()


def main() -> int:
    print("=" * 60)
    print(" 本地完整审核流程")
    print("=" * 60)
    print(f"样例文件: {SAMPLE_DOCX}")

    health = requests.get("http://127.0.0.1:8000/api/health", timeout=10)
    health.raise_for_status()
    print(f"[OK] 后端健康检查: {health.json()}")

    headers = login()
    report_id = upload_report(headers)
    task_id = trigger_audit(report_id, headers)
    progress = poll_task(task_id, headers)
    print(f"[OK] 审核完成: {progress.get('status')}")

    summary = fetch_summary(report_id, headers)
    ufa = fetch_ufa_summary(report_id)

    issue_items = summary["issues"].get("items", [])
    channel_u = [item for item in issue_items if item.get("section_id") == "Channel U" or item.get("issue_source") == "Channel U"]
    print("\n--- 审核结果 ---")
    print(f"报告状态: {summary['report'].get('status')}")
    print(f"HTML 章节数: {summary['content']['total_sections']}")
    print(f"HTML 长度: {summary['content']['content_html_len']}")
    print(f"问题总数: {summary['issues'].get('total', len(issue_items))}")
    print(f"Channel U 问题: {len(channel_u)}")
    print(f"UFA 提取引擎: {ufa.get('engine')}")
    print(f"UFA 字段数: {ufa.get('field_values')} (pipeline={ufa.get('fields_extracted')})")
    print(f"UFA 勾稽运行: {ufa.get('reconciliation_runs')}")

    print("\n--- 问题样例 (前 5 条) ---")
    for item in issue_items[:5]:
        print(f"[{item.get('severity')}] {item.get('title')}")
        print(f"  {str(item.get('description') or '')[:120]}")

    if ufa.get("engine") != "extract_pipeline":
        print("\n[WARN] UFA 未走 ExtractPipeline，请确认 UFA_RULES_DIR 已配置并重启后端")
        return 1
    if (ufa.get("field_values") or 0) < 100:
        print("\n[WARN] UFA 字段数偏少，ExtractPipeline 可能未完整生效")
        return 1

    print("\n[OK] 本地完整审核流程跑通")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
