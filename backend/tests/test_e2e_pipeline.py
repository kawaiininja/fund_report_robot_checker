"""
端到端审核流程测试脚本
- 登录获取 token
- 上传 docs/ 下所有 .docx 文件
- 逐个触发审核 pipeline
- 轮询等待完成
- 汇总结果
"""

import os
import sys
import time
import glob
import requests

BASE_URL = "http://localhost:8000/api"
DOCS_DIR = os.path.join(os.path.dirname(__file__), "..", "..", "docs")


def login():
    resp = requests.post(f"{BASE_URL}/auth/login", json={"username": "admin", "password": "admin123"})
    if resp.status_code != 200:
        print(f"[ERROR] 登录失败: {resp.status_code} {resp.text}")
        sys.exit(1)
    token = resp.json()["access_token"]
    print(f"[OK] 登录成功")
    return {"Authorization": f"Bearer {token}"}


def upload_file(filepath, headers):
    filename = os.path.basename(filepath)
    with open(filepath, "rb") as f:
        resp = requests.post(
            f"{BASE_URL}/reports/upload",
            headers=headers,
            files={"file": (filename, f, "application/vnd.openxmlformats-officedocument.wordprocessingml.document")},
        )
    if resp.status_code == 200:
        data = resp.json()
        return {"success": True, "id": data["id"], "filename": filename, "data": data}
    else:
        return {"success": False, "filename": filename, "status": resp.status_code, "error": resp.text}


def trigger_audit(report_id, headers):
    resp = requests.post(
        f"{BASE_URL}/reports/{report_id}/audit",
        headers=headers,
        json={"force_rerun": False, "llm_review": False},
    )
    return resp.status_code, resp.json() if resp.status_code in (200, 202) else resp.text


def poll_progress(task_id, headers, timeout=120):
    start = time.time()
    while time.time() - start < timeout:
        resp = requests.get(f"{BASE_URL}/tasks/{task_id}/progress", headers=headers)
        if resp.status_code != 200:
            return {"status": "error", "detail": f"HTTP {resp.status_code}: {resp.text}"}
        data = resp.json()
        status = data.get("status", "")
        if status in ("completed", "done", "finished", "审核完成"):
            return {"status": "completed", "data": data}
        if status in ("failed", "error"):
            return {"status": "failed", "data": data}
        time.sleep(2)
    return {"status": "timeout"}


def get_issues(report_id, headers):
    resp = requests.get(f"{BASE_URL}/issues", headers=headers, params={"report_id": report_id, "page_size": 100})
    if resp.status_code == 200:
        return resp.json()
    return {"items": [], "error": resp.text}


def main():
    print("=" * 60)
    print("  定期报告数字员工 — 端到端审核流程测试")
    print("=" * 60)

    # 1. 登录
    headers = login()

    # 2. 查找所有 docx 文件
    docx_files = sorted(glob.glob(os.path.join(DOCS_DIR, "*.docx")))
    print(f"\n[INFO] 找到 {len(docx_files)} 份 Word 文档")

    # 3. 批量上传
    print("\n--- 阶段 1: 上传文档 ---")
    upload_results = []
    for filepath in docx_files:
        result = upload_file(filepath, headers)
        if result["success"]:
            print(f"  [OK] {result['filename']} → report_id={result['id']}")
        else:
            print(f"  [FAIL] {result['filename']} → {result['status']}: {result['error'][:100]}")
        upload_results.append(result)

    successful_uploads = [r for r in upload_results if r["success"]]
    failed_uploads = [r for r in upload_results if not r["success"]]
    print(f"\n  上传结果: {len(successful_uploads)} 成功, {len(failed_uploads)} 失败")

    if not successful_uploads:
        print("[ERROR] 无文件上传成功，终止测试")
        sys.exit(1)

    # 4. 逐个触发审核
    print("\n--- 阶段 2: 触发审核 ---")
    audit_tasks = []
    for r in successful_uploads:
        report_id = r["id"]
        status_code, resp_data = trigger_audit(report_id, headers)
        if status_code in (200, 202):
            task_id = resp_data.get("task_id", "")
            print(f"  [OK] {r['filename']} → task_id={task_id}")
            audit_tasks.append({"report_id": report_id, "task_id": task_id, "filename": r["filename"]})
        else:
            print(f"  [FAIL] {r['filename']} → HTTP {status_code}: {str(resp_data)[:100]}")
            audit_tasks.append({"report_id": report_id, "task_id": None, "filename": r["filename"], "error": str(resp_data)})

    # 5. 轮询等待完成
    print("\n--- 阶段 3: 等待审核完成 ---")
    for task in audit_tasks:
        if not task.get("task_id"):
            continue
        print(f"  等待 {task['filename']}...", end=" ", flush=True)
        result = poll_progress(task["task_id"], headers, timeout=180)
        task["progress_result"] = result
        print(f"→ {result['status']}")

    # 6. 收集问题
    print("\n--- 阶段 4: 收集审核结果 ---")
    summary = []
    for task in audit_tasks:
        report_id = task["report_id"]
        issues_data = get_issues(report_id, headers)
        items = issues_data.get("items", [])
        total = issues_data.get("total", len(items))

        severity_counts = {}
        for item in items:
            sev = item.get("severity", "unknown")
            severity_counts[sev] = severity_counts.get(sev, 0) + 1

        summary.append({
            "filename": task["filename"],
            "report_id": report_id,
            "task_id": task.get("task_id"),
            "progress_status": task.get("progress_result", {}).get("status", "N/A"),
            "total_issues": total,
            "severity_counts": severity_counts,
            "issues": items[:5],  # 只保留前5条
        })

    # 7. 输出汇总
    print("\n" + "=" * 60)
    print("  审核结果汇总")
    print("=" * 60)
    print(f"{'文件名':<55} {'状态':<8} {'问题数':<6} {'分布'}")
    print("-" * 100)

    total_issues_all = 0
    for s in summary:
        dist = ", ".join(f"{k}:{v}" for k, v in sorted(s["severity_counts"].items()))
        status = s["progress_status"]
        print(f"  {s['filename']:<53} {status:<8} {s['total_issues']:<6} {dist}")
        total_issues_all += s["total_issues"]

    print("-" * 100)
    print(f"  总计: {len(summary)} 份文档, {total_issues_all} 个问题")

    # 8. 输出错误详情
    errors = [t for t in audit_tasks if t.get("error") or t.get("progress_result", {}).get("status") in ("failed", "timeout", "error")]
    if errors:
        print(f"\n--- 异常详情 ({len(errors)} 项) ---")
        for e in errors:
            print(f"  {e['filename']}: {e.get('error', '')} {e.get('progress_result', {}).get('data', '')}")

    # 9. 输出问题样例
    print("\n--- 问题样例（每份文档前 3 条）---")
    for s in summary:
        if s["issues"]:
            print(f"\n  [{s['filename']}]")
            for issue in s["issues"][:3]:
                print(f"    [{issue.get('severity', '?')}] {issue.get('title', '?')}")
                print(f"         {issue.get('description', '')[:80]}")


if __name__ == "__main__":
    main()
