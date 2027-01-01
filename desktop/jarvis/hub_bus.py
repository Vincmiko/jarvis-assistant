"""In-RAM Thread-Safe Hub Bus for J.A.R.V.I.S. Antigravity MCP Mode (0 API Key).

Connects Windows voice input AND Android LAN Bridge voice input to the standard
FastMCP server (`jarvis_mcp.py`) with sub-millisecond `threading.Condition` wakeups.
"""

from __future__ import annotations

import threading
import time
from collections import deque
from typing import Any, Callable, Optional


class JarvisHubBus:
    """Zero-disk RAM event bus between voice UI/Android Bridge and Antigravity MCP."""

    def __init__(self) -> None:
        self._inbox_cond = threading.Condition()
        self._inbox_seq = 0
        self._inbox_read_seq = 0
        self._inbox_events: deque[tuple[int, dict[str, Any]]] = deque(maxlen=256)

        self._reply_cond = threading.Condition()
        self._reply_seq = 0
        self._reply_events: deque[tuple[int, dict[str, Any]]] = deque(maxlen=128)
        self._reply_listeners: list[Callable[[dict[str, Any]], None]] = []

    def add_reply_listener(self, fn: Callable[[dict[str, Any]], None]) -> None:
        with self._reply_cond:
            if fn not in self._reply_listeners:
                self._reply_listeners.append(fn)

    def push_command(
        self,
        text: str,
        *,
        source: str = "windows",
        kind: str = "cmd",
        meta: Optional[dict[str, Any]] = None,
    ) -> int:
        rec = {
            "id": int(time.time() * 1000),
            "type": kind,
            "source": source,
            "text": text.strip(),
            "meta": meta or {},
        }
        with self._inbox_cond:
            self._inbox_seq += 1
            seq = self._inbox_seq
            self._inbox_events.append((seq, rec))
            self._inbox_cond.notify_all()
            return seq

    def pop_commands(self, timeout_s: float = 55.0) -> list[dict[str, Any]]:
        deadline = time.monotonic() + max(0.0, float(timeout_s))
        with self._inbox_cond:
            while True:
                items = [ev for seq, ev in self._inbox_events if seq > self._inbox_read_seq]
                if items:
                    self._inbox_read_seq = self._inbox_seq
                    return items
                rem = deadline - time.monotonic()
                if rem <= 0.0:
                    return []
                self._inbox_cond.wait(timeout=rem)

    def push_reply(self, text: str, *, target: str = "all") -> int:
        cleaned = (text or "").strip()
        if not cleaned:
            return self._reply_seq
        rec = {
            "id": int(time.time() * 1000),
            "target": target,
            "text": cleaned,
        }
        listeners: list[Callable[[dict[str, Any]], None]] = []
        with self._reply_cond:
            self._reply_seq += 1
            seq = self._reply_seq
            self._reply_events.append((seq, rec))
            self._reply_cond.notify_all()
            listeners = list(self._reply_listeners)

        for fn in listeners:
            try:
                fn(rec)
            except Exception:
                pass
        return seq

    def recent_replies(self, after_seq: int = 0) -> tuple[int, list[dict[str, Any]]]:
        with self._reply_cond:
            items = [ev for seq, ev in self._reply_events if seq > after_seq]
            return self._reply_seq, items


HUB_BUS = JarvisHubBus()
