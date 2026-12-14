"""端点 #7：章节目录与正文切片（Phase 1b Task 4）。

生产者契约（真实数据形状）：
- DOCX 管道由 `docx_preprocessor._format_tables` 把章节内表格转成 Markdown
  管道表（``| a | b |``）追加进 `Section.full_text`；`LogicalParagraph` 本身
  没有 ``type`` 字段，PDF `parse_pdf` 只产出纯文本。
- `report.parsed_structure["sections"]` 为 `StructuredSection.model_dump()`
  列表，本模块只读 `id/title/level/full_text/paragraphs`。

`content_hint` 确定性规则（对 `full_text` 统计非空行）：
- 任一 `paragraphs[*].type == "table"` 显式标记 → ``table_heavy``（兼容外部数据）；
- 管道表行字符数 ≥ 非空字符数 60% → ``table_heavy``；
- 管道表行数 ≥ 4 且占非空行数 ≥ 50% → ``table_heavy``；
- 其余（含 PDF 无管道表）→ ``text``（fail-open，不误跳过文字章节）。

正文切片（mode=content）：
- `section_ids` 是白名单（保持报告章节顺序）；`offset` 是选中章节串联文本
  （章节间以 ``"\n"`` 分隔）上的 Python 字符索引，即 unicode codepoint 坐标，
  不按 UTF-8 字节切半个字符；响应显式声明 ``offset_encoding="unicode_codepoint"``。
- 单页大小用 `integration_response_size()`（完整 HTTP 包络）循环量测，直到
  ≤24,576 B；单章节内容绝不丢成空响应（末页除外），超预算时抛 `ValueError`
  与 `cap_paginated_payload` 的失败语义一致。
- `items[*].offset` 是该段文本在**本章节** `full_text` 中的起始字符索引；
  `next_offset` 是串联坐标上的续读位置，为 `None` 表示已读完。
"""

from __future__ import annotations

from typing import Any

MAX_PAYLOAD_BYTES = 24_576  # 与 integration_service 同一线上字节预算


def _response_size(payload: dict[str, Any]) -> int:
    # 延迟导入：integration_service 顶层导入本模块，避免循环 import。
    from .integration_service import integration_response_size

    return integration_response_size(payload)


def normalize_section_ids(
    section_ids: str | list[str] | None,
) -> list[str] | None:
    """把 HTTP（逗号分隔）与 MCP（数组）两种入参统一成白名单列表。

    `None` / 空白串 / 空数组 → `None`（不限制，返回全部章节）。
    """
    if section_ids is None:
        return None
    parts = section_ids.split(",") if isinstance(section_ids, str) else list(section_ids)
    cleaned = [str(part).strip() for part in parts if part is not None and str(part).strip()]
    return cleaned or None


def _coerce_level(value: Any) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return 1


def _coerce_text(value: Any) -> str:
    if value is None:
        return ""
    return value if isinstance(value, str) else str(value)


def report_sections(report: Any) -> list[dict[str, Any]]:
    """从已授权报告的 ``parsed_structure["sections"]`` 提取目录所需字段。

    不回传、也不依赖 `full_text` 以外的正文来源；缺 id 的脏条目直接跳过。
    """
    parsed = getattr(report, "parsed_structure", None) or {}
    raw_sections = parsed.get("sections") if isinstance(parsed, dict) else None
    sections: list[dict[str, Any]] = []
    for item in raw_sections or []:
        if not isinstance(item, dict):
            continue
        section_id = str(item.get("id") or "").strip()
        if not section_id:
            continue
        sections.append({
            "section_id": section_id,
            "title": _coerce_text(item.get("title")),
            "level": _coerce_level(item.get("level")),
            "full_text": _coerce_text(item.get("full_text")),
            "paragraphs": item.get("paragraphs") or [],
        })
    return sections


def section_content_hint(section: dict[str, Any]) -> str:
    """确定性目录提示：``text`` 或 ``table_heavy``（规则见模块 docstring）。"""
    for para in section.get("paragraphs") or []:
        if isinstance(para, dict) and para.get("type") == "table":
            return "table_heavy"

    text = _coerce_text(section.get("full_text"))
    pipe_chars = pipe_lines = nonempty_chars = nonempty_lines = 0
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        nonempty_lines += 1
        nonempty_chars += len(stripped)
        if len(stripped) >= 2 and stripped.startswith("|") and stripped.endswith("|"):
            pipe_lines += 1
            pipe_chars += len(stripped)

    # 管道表字符占比 ≥ 60%（整数比较避免浮点边界误差）。
    if pipe_chars and pipe_chars * 5 >= nonempty_chars * 3:
        return "table_heavy"
    # 管道表行数 ≥ 4 且占非空行数 ≥ 50%。
    if pipe_lines >= 4 and pipe_lines * 2 >= nonempty_lines:
        return "table_heavy"
    return "text"


def build_sections_toc(sections: list[dict[str, Any]]) -> dict[str, Any]:
    """目录页：只含 section_id/title/level/char_count/content_hint，不回传正文。"""
    items = [
        {
            "section_id": section["section_id"],
            "title": section["title"],
            "level": section["level"],
            "char_count": len(section["full_text"]),
            "content_hint": section_content_hint(section),
        }
        for section in sections
    ]
    payload: dict[str, Any] = {
        "mode": "toc",
        "items": items,
        "total": len(items),
        "truncated": False,
    }
    # 极端多章节时按条收缩并标记 truncated（目录无续页游标契约）。
    while len(payload["items"]) > 1 and _response_size(payload) > MAX_PAYLOAD_BYTES:
        payload["items"].pop()
        payload["truncated"] = True
    if _response_size(payload) > MAX_PAYLOAD_BYTES:
        raise ValueError("single integration response exceeds 24576 bytes")
    return payload


def _content_payload(
    selected: list[dict[str, Any]],
    starts: list[int],
    offset: int,
    end: int,
    total: int,
) -> dict[str, Any]:
    items: list[dict[str, Any]] = []
    for section, start in zip(selected, starts):
        text = section["full_text"]
        lo = max(offset, start)
        hi = min(end, start + len(text))
        if lo < hi:
            items.append({
                "section_id": section["section_id"],
                "title": section["title"],
                "offset": lo - start,  # 本段在本章节 full_text 中的起始字符索引
                "text": text[lo - start: hi - start],
            })
    next_offset = end if end < total else None
    return {
        "mode": "content",
        "offset_encoding": "unicode_codepoint",
        "items": items,
        "next_offset": next_offset,
        "truncated": next_offset is not None,
    }


def build_sections_content(
    sections: list[dict[str, Any]],
    *,
    section_ids: str | list[str] | None = None,
    offset: int = 0,
) -> dict[str, Any]:
    """正文页：按白名单与串联字符 offset 切片，循环扩大结束位置直到预算内。"""
    wanted = normalize_section_ids(section_ids)
    if wanted is None:
        selected = list(sections)
    else:
        whitelist = set(wanted)
        selected = [s for s in sections if s["section_id"] in whitelist]

    starts: list[int] = []
    cursor = 0
    for section in selected:
        starts.append(cursor)
        cursor += len(section["full_text"]) + 1
    total = cursor - 1 if selected else 0

    offset = max(0, int(offset or 0))
    if offset >= total:
        return _content_payload(selected, starts, offset, offset, total)

    # 结束位置对包络大小单调（每前进 1 字符至少多 1 个 UTF-8 字节）；
    # 二分扩张找到仍 ≤ 预算的最大 end，末页/单页过小绝不产生空响应。
    lo, hi = offset, total
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if _response_size(_content_payload(selected, starts, offset, mid, total)) <= MAX_PAYLOAD_BYTES:
            lo = mid
        else:
            hi = mid - 1
    if lo <= offset:
        raise ValueError("single integration response exceeds 24576 bytes")
    return _content_payload(selected, starts, offset, lo, total)
