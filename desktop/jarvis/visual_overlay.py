"""Click-through neon action highlight overlay for J.A.R.V.I.S. Windows Desktop."""

from __future__ import annotations

import threading
import time
from typing import Optional

try:
    from PySide6.QtCore import QObject, QRectF, Qt, QTimer, Signal
    from PySide6.QtGui import QColor, QFont, QPainter, QPen
    from PySide6.QtWidgets import QApplication, QWidget

    _HAS_QT = True
except Exception:
    _HAS_QT = False


if _HAS_QT:

    class _OverlaySignals(QObject):
        flash_requested = Signal(int, int, str, str, int)

    class ActionHighlightOverlay(QWidget):
        """100% click-through, non-focus-stealing topmost overlay highlighting AI clicks & actions."""

        def __init__(self) -> None:
            super().__init__(
                None,
                Qt.WindowType.FramelessWindowHint
                | Qt.WindowType.WindowStaysOnTopHint
                | Qt.WindowType.Tool
                | Qt.WindowType.WindowTransparentForInput
                | Qt.WindowType.WindowDoesNotAcceptFocus,
            )
            self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
            self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
            self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)

            self._signals = _OverlaySignals()
            self._signals.flash_requested.connect(self._on_flash)

            self._x = 0
            self._y = 0
            self._label = ""
            self._color = QColor(56, 232, 255)
            self._expire_ts = 0.0

            self._timer = QTimer(self)
            self._timer.setInterval(33)
            self._timer.timeout.connect(self._tick)

        def flash(
            self,
            pixel_x: int,
            pixel_y: int,
            label: str = "CLICK",
            color_hex: str = "#38e8ff",
            duration_ms: int = 850,
        ) -> None:
            """Thread-safe trigger to flash a glowing target reticle at screen (pixel_x, pixel_y)."""
            self._signals.flash_requested.emit(
                int(pixel_x), int(pixel_y), str(label), str(color_hex), int(duration_ms)
            )

        def _on_flash(
            self, pixel_x: int, pixel_y: int, label: str, color_hex: str, duration_ms: int
        ) -> None:
            screen = QApplication.primaryScreen()
            if screen is not None:
                self.setGeometry(screen.geometry())
            self._x = pixel_x
            self._y = pixel_y
            self._label = label[:40]
            self._color = QColor(color_hex)
            self._expire_ts = time.monotonic() + max(0.2, duration_ms / 1000.0)
            self.show()
            self.update()
            if not self._timer.isActive():
                self._timer.start()

        def _tick(self) -> None:
            if time.monotonic() >= self._expire_ts:
                self._timer.stop()
                self.hide()
                return
            self.update()

        def paintEvent(self, event) -> None:
            rem = max(0.0, self._expire_ts - time.monotonic())
            alpha = min(255, int(rem * 420))
            if alpha <= 0:
                return

            painter = QPainter(self)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)

            c = QColor(self._color.red(), self._color.green(), self._color.blue(), alpha)
            pen = QPen(c, 3.0)
            painter.setPen(pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)

            # Expanding neon target ring
            r = 20 + int((1.0 - min(1.0, rem)) * 14)
            painter.drawEllipse(QRectF(self._x - r, self._y - r, r * 2, r * 2))

            # Crosshair ticks
            painter.drawLine(self._x - r - 6, self._y, self._x - r + 4, self._y)
            painter.drawLine(self._x + r - 4, self._y, self._x + r + 6, self._y)
            painter.drawLine(self._x, self._y - r - 6, self._x, self._y - r + 4)
            painter.drawLine(self._x, self._y + r - 4, self._x, self._y + r + 6)

            # Compact label pill above target
            if self._label:
                painter.setFont(QFont("Segoe UI", 9, QFont.Weight.Bold))
                pill_rect = QRectF(self._x + r + 8, self._y - 14, max(76, len(self._label) * 7 + 16), 24)
                painter.setBrush(QColor(6, 14, 28, min(220, alpha)))
                painter.setPen(QPen(c, 1.2))
                painter.drawRoundedRect(pill_rect, 8, 8)
                painter.setPen(QColor(235, 252, 255, alpha))
                painter.drawText(pill_rect, Qt.AlignmentFlag.AlignCenter, self._label)

else:

    class ActionHighlightOverlay:  # type: ignore[no-redef]
        def flash(self, *args, **kwargs) -> None:
            pass
