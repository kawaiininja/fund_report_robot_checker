"""In-process Prometheus-style counters and gauges."""

from __future__ import annotations

import threading
from typing import Any

_lock = threading.Lock()
_counters: dict[tuple[str, tuple[tuple[str, str], ...]], float] = {}
_gauges: dict[tuple[str, tuple[tuple[str, str], ...]], float] = {}


def _label_tuple(labels: dict[str, str] | None) -> tuple[tuple[str, str], ...]:
    if not labels:
        return ()
    return tuple(sorted(labels.items()))


def inc(name: str, labels: dict[str, str] | None = None, value: float = 1) -> None:
    key = (name, _label_tuple(labels))
    with _lock:
        _counters[key] = _counters.get(key, 0.0) + value


def set_gauge(name: str, value: float, labels: dict[str, Any] | None = None) -> None:
    key = (name, _label_tuple(labels))
    with _lock:
        _gauges[key] = value


def _format_labels(label_tuple: tuple[tuple[str, str], ...]) -> str:
    if not label_tuple:
        return ""
    parts = [f'{k}="{v}"' for k, v in label_tuple]
    return "{" + ",".join(parts) + "}"


def render_prometheus() -> str:
    lines: list[str] = []
    with _lock:
        for (name, label_tuple), value in sorted(_counters.items()):
            lines.append(f"{name}{_format_labels(label_tuple)} {value}")
        for (name, label_tuple), value in sorted(_gauges.items()):
            lines.append(f"{name}{_format_labels(label_tuple)} {value}")
    return "\n".join(lines) + ("\n" if lines else "")
