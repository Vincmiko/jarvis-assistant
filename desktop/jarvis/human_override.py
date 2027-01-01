"""Instant Human Override Guard (<0.1ms): yields control immediately if user moves mouse or presses ESC."""

from __future__ import annotations

import ctypes
import os
import threading
import time
from typing import Callable, Optional, Tuple


class HumanOverrideError(PermissionError):
    """Raised when the user physically grabs the mouse or presses ESC mid-automation."""


class _POINT(ctypes.Structure):
    _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]


def _win32_cursor_pos() -> Optional[Tuple[int, int]]:
    if os.name != "nt":
        return None
    try:
        pt = _POINT()
        if ctypes.windll.user32.GetCursorPos(ctypes.byref(pt)):
            return int(pt.x), int(pt.y)
    except Exception:
        pass
    return None


def _win32_esc_pressed() -> bool:
    if os.name != "nt":
        return False
    try:
        return bool(ctypes.windll.user32.GetAsyncKeyState(0x1B) & 0x8000)
    except Exception:
        return False


class HumanOverrideGuard:
    """Detects physical human mouse/ESC takeover during active AI action sequences."""

    def __init__(
        self,
        *,
        move_threshold_px: int = 48,
        pause_s: float = 2.0,
        enabled: bool = True,
        pos_fn: Optional[Callable[[], Optional[Tuple[int, int]]]] = None,
        esc_fn: Optional[Callable[[], bool]] = None,
    ) -> None:
        self._lock = threading.Lock()
        self.move_threshold_px = int(move_threshold_px)
        self.pause_s = float(pause_s)
        self.enabled = bool(enabled)
        self._pos_fn = pos_fn or _win32_cursor_pos
        self._esc_fn = esc_fn or _win32_esc_pressed

        self._seq_active = False
        self._last_ai_pos: Optional[Tuple[int, int]] = None
        self._ai_esc_until = 0.0
        self._paused_until = 0.0
        self._last_reason = ""

    def begin_sequence(self) -> None:
        with self._lock:
            self._seq_active = True
            self._last_ai_pos = self._pos_fn()

    def end_sequence(self) -> None:
        with self._lock:
            self._seq_active = False

    def mark_ai_input(self, cursor_xy: Optional[Tuple[int, int]] = None) -> None:
        with self._lock:
            if cursor_xy is not None:
                self._last_ai_pos = (int(cursor_xy[0]), int(cursor_xy[1]))
            else:
                self._last_ai_pos = self._pos_fn()

    def mark_ai_escape(self, grace_ms: float = 350.0) -> None:
        """Prevent J.A.R.V.I.S.'s own ESC key press from falsely triggering HUMAN_OVERRIDE."""
        with self._lock:
            self._ai_esc_until = time.monotonic() + max(0.05, grace_ms / 1000.0)

    def reset_pause(self) -> None:
        with self._lock:
            self._paused_until = 0.0
            self._ai_esc_until = 0.0
            self._last_reason = ""

    def check(self) -> None:
        if not self.enabled:
            return
        with self._lock:
            now = time.monotonic()
            if now < self._paused_until:
                rem = round(self._paused_until - now, 1)
                raise HumanOverrideError(
                    f"HUMAN_OVERRIDE active ({self._last_reason}); paused for {rem}s."
                )
            if not self._seq_active:
                return
            if now >= self._ai_esc_until and self._esc_fn():
                self._paused_until = now + self.pause_s
                self._seq_active = False
                self._last_reason = "ESC key pressed"
                raise HumanOverrideError(
                    "HUMAN_OVERRIDE: User pressed ESC — J.A.R.V.I.S. immediately halted automation."
                )
            cur = self._pos_fn()
            if cur is not None and self._last_ai_pos is not None:
                dist = abs(cur[0] - self._last_ai_pos[0]) + abs(cur[1] - self._last_ai_pos[1])
                if dist > self.move_threshold_px:
                    self._paused_until = now + self.pause_s
                    self._seq_active = False
                    self._last_reason = f"mouse moved {dist}px"
                    raise HumanOverrideError(
                        f"HUMAN_OVERRIDE: User physically moved mouse ({dist}px) — yielding control."
                    )
