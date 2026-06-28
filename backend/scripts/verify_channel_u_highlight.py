#!/usr/bin/env python3
"""Verify Channel U issue highlight targets exist in report HTML."""

from __future__ import annotations

import re
import sys

import requests

REPORT_ID = "de3d645c-e25e-434e-889e-797defece8b4"
BASE = "http://127.0.0.1:8000/api"


def main() -> int:
    login = requests.post(f"{BASE}/auth/login", json={"username": "admin", "password": "admin123"}, timeout=30)
    login.raise_for_status()
    headers = {"Authorization": f"Bearer {login.json()['access_token']}"}

    issues_resp = requests.get(
        f"{BASE}/reports/{REPORT_ID}/issues",
        headers=headers,
        params={"page": 1, "page_size": 100},
        timeout=30,
    )
    issues_resp.raise_for_status()
    items = issues_resp.json().get("items", [])

    content = requests.get(f"{BASE}/reports/{REPORT_ID}/content", headers=headers, timeout=60)
    content.raise_for_status()
    html = content.json().get("content_html") or ""

    channel_u = [item for item in items if item.get("section") == "Channel U"]
    with_highlight = [item for item in channel_u if item.get("highlight_pos")]

    verified = 0
    missing = 0
    samples: list[str] = []
    for item in with_highlight[:10]:
        node_id = (item.get("highlight_pos") or {}).get("nodeId", "")
        if not node_id:
            continue
        pattern = f'data-node-id="{re.escape(node_id)}"'
        if pattern.replace("\\", "") in html or f'data-node-id="{node_id}"' in html:
            verified += 1
            if len(samples) < 3:
                samples.append(f"{item.get('title')} -> {node_id}")
        else:
            missing += 1

    print(f"Channel U issues: {len(channel_u)}")
    print(f"With highlight_pos: {len(with_highlight)}")
    print(f"Verified table anchors (sample 10): {verified} ok, {missing} missing")
    for sample in samples:
        print(f"  - {sample}")

    if verified == 0:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
