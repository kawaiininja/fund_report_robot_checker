"""Phase 1b Task 1: 24 KiB 完整包络字节守卫与复合游标契约（UTF-8 多字节）。"""

import uuid
from datetime import datetime, timezone

import pytest

from app.services.integration_service import (
    MAX_PAYLOAD_BYTES,
    cap_paginated_payload,
    decode_cursor,
    encode_cursor,
    integration_response_size,
)


def id_cursor(item):
    return item["cursor"]


def test_paginated_payload_counts_full_http_envelope_and_rewinds_cursor():
    items = [
        {"id": str(index), "cursor": str(index), "title": "基金" * 1000}
        for index in range(20)
    ]
    result = cap_paginated_payload(
        items, total=20, next_cursor="19", cursor_for=id_cursor,
    )
    assert integration_response_size(result) <= MAX_PAYLOAD_BYTES
    assert 0 < len(result["items"]) < len(items)
    assert result["truncated"] is True
    assert result["next_cursor"] == result["items"][-1]["cursor"]


def test_non_truncated_final_page_and_empty_list_preserve_null_cursor():
    final_page = cap_paginated_payload(
        [{"id": "1", "cursor": "1", "title": "短标题"}],
        total=1, next_cursor=None, cursor_for=id_cursor,
    )
    assert final_page["truncated"] is False
    assert final_page["next_cursor"] is None

    empty_page = cap_paginated_payload([], total=0, next_cursor=None, cursor_for=id_cursor)
    assert empty_page == {"items": [], "total": 0, "next_cursor": None, "truncated": False}


def test_single_oversized_item_fails_loudly():
    try:
        cap_paginated_payload(
            [{"id": "x", "cursor": "x", "text": "汉" * 9000}],
            total=1, next_cursor=None, cursor_for=id_cursor,
        )
    except ValueError as exc:
        assert "24576" in str(exc)
    else:
        raise AssertionError("oversized single item must not silently disappear")


def test_cursor_roundtrip_normalizes_naive_timestamp_to_utc():
    created = datetime(2026, 3, 31, 8, 30, 0)  # SQLite 常见 naive UTC
    row_id = uuid.uuid4()
    decoded_at, decoded_id = decode_cursor(encode_cursor(created, row_id))
    assert decoded_at == datetime(2026, 3, 31, 8, 30, 0, tzinfo=timezone.utc)
    assert decoded_id == row_id


def test_decode_cursor_rejects_garbage_with_invalid_cursor():
    with pytest.raises(ValueError, match="INVALID_CURSOR"):
        decode_cursor("x")
    with pytest.raises(ValueError, match="INVALID_CURSOR"):
        decode_cursor("!!!not-a-cursor!!!")
