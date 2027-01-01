"""Futuristic PySide6 HUD interface for J.A.R.V.I.S. Windows Desktop."""

from __future__ import annotations

import asyncio
import json
import math
import threading
import time
from typing import Any, Optional

from PySide6.QtCore import QObject, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QIcon, QPainter, QPen, QPixmap, QRadialGradient
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPushButton,
    QSplitter,
    QSystemTrayIcon,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from .config import JarvisConfig
from .hub_bus import HUB_BUS
from .lan_bridge import JarvisLanBridge, get_local_ip
from .live_engine import EngineCallbacks, JarvisLiveEngine
from .memory import JarvisMemory
from .tool_registry import ToolDispatcher
from .visual_overlay import ActionHighlightOverlay
from .wake_word import WakeWordListener, play_chime, speak_windows_tts
from .windows_control import WindowsController

HUD_STYLESHEET = """
QMainWindow, QDialog {
    background-color: #060b14;
    color: #dff6ff;
    font-family: "Segoe UI", "Inter", sans-serif;
}
QFrame#panel {
    background-color: #0b1424;
    border: 1px solid #153454;
    border-radius: 12px;
}
QLabel#title {
    color: #38e8ff;
    font-size: 20px;
    font-weight: 700;
    letter-spacing: 3px;
}
QLabel#subtitle {
    color: #7ea8c7;
    font-size: 11px;
}
QPushButton {
    background-color: #10243d;
    color: #dff6ff;
    border: 1px solid #1e4d78;
    border-radius: 8px;
    padding: 8px 14px;
    font-weight: 600;
}
QPushButton:hover {
    background-color: #17375e;
    border-color: #38e8ff;
}
QPushButton:checked {
    background-color: #0d4b63;
    border-color: #38e8ff;
    color: #ffffff;
}
QPushButton#primary {
    background-color: #087ca7;
    border: 1px solid #38e8ff;
    color: #ffffff;
}
QPushButton#primary:hover {
    background-color: #0b9fd4;
}
QPushButton#danger {
    background-color: #6b1120;
    border: 1px solid #ff4d6d;
    color: #ffe5ea;
}
QPushButton#danger:hover {
    background-color: #99182e;
}
QTextEdit, QLineEdit, QComboBox {
    background-color: #070e1a;
    color: #e2f7ff;
    border: 1px solid #183a5c;
    border-radius: 8px;
    padding: 8px;
}
QLineEdit:focus, QTextEdit:focus {
    border-color: #38e8ff;
}
"""


class UiBridgeSignals(QObject):
    status_changed = Signal(str, str)
    transcript_updated = Signal(str, str, str, bool)
    tool_logged = Signal(str, str, str)
    error_occurred = Signal(str)
    mic_level = Signal(float)
    speaker_level = Signal(float)
    peers_changed = Signal(list)
    confirm_requested = Signal(str, str, object)
    wake_triggered = Signal(str)
    slept = Signal()
    mcp_reply_received = Signal(str, str)
    android_voice_received = Signal(str, str)


class ArcReactorWidget(QWidget):
    """Animated cyan J.A.R.V.I.S. Arc Reactor audio-reactive visualizer."""

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setMinimumSize(170, 170)
        self.setMaximumSize(210, 210)
        self._state = "offline"
        self._mic_level = 0.0
        self._spk_level = 0.0
        self._angle = 0.0

        self._timer = QTimer(self)
        self._timer.timeout.connect(self._tick)
        self._timer.start(33)

    def set_state(self, state: str) -> None:
        self._state = state
        self.update()

    def set_mic_level(self, level: float) -> None:
        self._mic_level = self._mic_level * 0.65 + level * 0.35

    def set_speaker_level(self, level: float) -> None:
        self._spk_level = self._spk_level * 0.6 + level * 0.4

    def _tick(self) -> None:
        speed = (
            0.9
            if self._state in ("offline", "standby")
            else (3.6 if self._state == "acting" else 2.0)
        )
        self._angle = (self._angle + speed) % 360.0
        self._mic_level *= 0.92
        self._spk_level *= 0.92
        self.update()

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        w, h = self.width(), self.height()
        cx, cy = w / 2.0, h / 2.0
        base_r = min(w, h) * 0.36
        energy = max(self._mic_level, self._spk_level)
        pulse = base_r * (1.0 + energy * 0.22)

        if self._state == "acting":
            primary = QColor(255, 184, 56)
            glow = QColor(255, 160, 20, 110)
        elif self._state in ("online", "speaking"):
            primary = QColor(56, 232, 255)
            glow = QColor(30, 200, 255, 120)
        elif self._state == "standby":
            primary = QColor(45, 212, 168)
            glow = QColor(35, 190, 150, 80)
        elif self._state == "connecting":
            primary = QColor(120, 180, 255)
            glow = QColor(90, 140, 255, 95)
        elif self._state == "error":
            primary = QColor(255, 77, 109)
            glow = QColor(255, 50, 90, 110)
        else:
            primary = QColor(74, 114, 148)
            glow = QColor(50, 90, 130, 50)

        # Radial aura
        grad = QRadialGradient(cx, cy, pulse * 1.45)
        grad.setColorAt(0.0, glow)
        grad.setColorAt(1.0, QColor(0, 0, 0, 0))
        painter.setBrush(grad)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.drawEllipse(QRectF(cx - pulse * 1.4, cy - pulse * 1.4, pulse * 2.8, pulse * 2.8))

        # Outer segmented ring
        pen_outer = QPen(primary, 3.0)
        painter.setPen(pen_outer)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        outer_rect = QRectF(cx - base_r * 1.15, cy - base_r * 1.15, base_r * 2.3, base_r * 2.3)
        for i in range(6):
            start = int((self._angle + i * 60) * 16)
            painter.drawArc(outer_rect, start, 38 * 16)

        # Counter-rotating inner ring
        pen_inner = QPen(primary.lighter(125), 2.0)
        painter.setPen(pen_inner)
        inner_rect = QRectF(cx - base_r * 0.78, cy - base_r * 0.78, base_r * 1.56, base_r * 1.56)
        for i in range(4):
            start = int((-self._angle * 1.5 + i * 90) * 16)
            painter.drawArc(inner_rect, start, 55 * 16)

        # Core energy orb
        core_r = base_r * (0.42 + energy * 0.16)
        core_grad = QRadialGradient(cx, cy, core_r)
        core_grad.setColorAt(0.0, QColor(235, 252, 255))
        core_grad.setColorAt(0.55, primary)
        core_grad.setColorAt(1.0, QColor(primary.red(), primary.green(), primary.blue(), 40))
        painter.setBrush(core_grad)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.drawEllipse(QRectF(cx - core_r, cy - core_r, core_r * 2, core_r * 2))


class SettingsDialog(QDialog):
    """Settings dialog for Gemini API key, voice, language, and Android LAN bridge."""

    def __init__(self, config: JarvisConfig, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("J.A.R.V.I.S. Settings")
        self.setMinimumWidth(460)
        self._config = config

        layout = QVBoxLayout(self)
        form = QFormLayout()

        self.backend_combo = QComboBox()
        self.backend_combo.addItem("Gemini Live API (Suara 2 Arah Real-Time)", "gemini_live")
        self.backend_combo.addItem("Antigravity MCP Mode (0 API Key — Kuota Antigravity)", "antigravity_mcp")
        idx = 1 if config.backend_mode == "antigravity_mcp" else 0
        self.backend_combo.setCurrentIndex(idx)
        form.addRow("AI Engine Mode:", self.backend_combo)

        self.api_key_edit = QLineEdit(config.api_key)
        self.api_key_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.api_key_edit.setPlaceholderText("AIza... (hanya untuk Gemini Live mode; kosongkan jika pakai Antigravity MCP)")
        form.addRow("Gemini API Key:", self.api_key_edit)

        self.voice_combo = QComboBox()
        self.voice_combo.setEditable(True)
        self.voice_combo.addItems(["Fola", "Puck", "Charon", "Kore", "Fenrir", "Aoede"])
        self.voice_combo.setCurrentText(config.voice)
        form.addRow("Voice:", self.voice_combo)

        self.lang_combo = QComboBox()
        self.lang_combo.setEditable(True)
        self.lang_combo.addItems(["id-ID", "en-US", "en-GB"])
        self.lang_combo.setCurrentText(config.language)
        form.addRow("Language:", self.lang_combo)

        self.thinking_combo = QComboBox()
        self.thinking_combo.addItems(["minimal", "low", "medium", "high"])
        self.thinking_combo.setCurrentText(config.thinking_level)
        form.addRow("Thinking Level:", self.thinking_combo)

        self.mcp_check = QCheckBox(f"Enable Local MCP Server (http://127.0.0.1:{config.mcp_port}/mcp)")
        self.mcp_check.setChecked(config.mcp_server_enabled)
        form.addRow("Antigravity MCP:", self.mcp_check)

        self.override_check = QCheckBox("Human Override Guard (gerak mouse >48px / ESC = stop AI)")
        self.override_check.setChecked(config.human_override_enabled)
        form.addRow("Safety Guard:", self.override_check)

        self.bridge_check = QCheckBox("Enable Android LAN Bridge Server")
        self.bridge_check.setChecked(config.bridge_enabled)
        form.addRow("Cross-Device:", self.bridge_check)

        self.port_edit = QLineEdit(str(config.bridge_port))
        form.addRow("Bridge Port:", self.port_edit)

        self.pin_edit = QLineEdit(config.bridge_pin)
        form.addRow("Pairing PIN:", self.pin_edit)

        layout.addLayout(form)

        tip = QLabel(
            "Tip: Mode 'Gemini Live API' bisa pakai Free Tier Rp 0 dari aistudio.google.com/api-keys. "
            "Mode 'Antigravity MCP' memakai kuota Antigravity langsung (0 API key) — jalankan register_antigravity_mcp.bat sekali."
        )
        tip.setWordWrap(True)
        tip.setStyleSheet("color: #7ea8c7; font-size: 11px; margin-top: 8px;")
        layout.addWidget(tip)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def apply_to_config(self) -> None:
        self._config.backend_mode = str(self.backend_combo.currentData() or "gemini_live")
        self._config.api_key = self.api_key_edit.text().strip()
        self._config.voice = self.voice_combo.currentText().strip() or "Fola"
        self._config.language = self.lang_combo.currentText().strip() or "id-ID"
        self._config.thinking_level = self.thinking_combo.currentText().strip() or "minimal"
        self._config.mcp_server_enabled = self.mcp_check.isChecked()
        self._config.human_override_enabled = self.override_check.isChecked()
        self._config.bridge_enabled = self.bridge_check.isChecked()
        try:
            self._config.bridge_port = int(self.port_edit.text().strip())
        except ValueError:
            pass
        if self.pin_edit.text().strip():
            self._config.bridge_pin = self.pin_edit.text().strip()
        self._config.save()


class JarvisHudWindow(QMainWindow):
    """Main J.A.R.V.I.S. desktop control center (v2.0 — Gemini Live + Antigravity MCP)."""

    def __init__(self, config: JarvisConfig) -> None:
        super().__init__()
        self.config = config
        self.memory = JarvisMemory()
        self.signals = UiBridgeSignals()

        self.setWindowTitle("J.A.R.V.I.S. v2.0 — Personal AI Control Center")
        self.resize(1020, 680)
        self.setStyleSheet(HUD_STYLESHEET)

        # Asyncio event loop running in dedicated daemon thread
        self._loop = asyncio.new_event_loop()
        self._loop_thread = threading.Thread(target=self._loop.run_forever, daemon=True)
        self._loop_thread.start()

        # Click-through topmost visual highlight reticle for AI clicks/actions
        self.highlight_overlay = ActionHighlightOverlay()

        self.controller = WindowsController(
            safe_mode=config.safe_mode,
            confirm_callback=self._confirm_command_sync,
            overlay_flash_cb=self.highlight_overlay.flash,
        )
        self.controller.human_override.enabled = config.human_override_enabled

        self.bridge: Optional[JarvisLanBridge] = None
        self._mcp_thread: Optional[threading.Thread] = None
        self._mcp_armed_one_shot = False

        self.dispatcher = ToolDispatcher(
            controller=self.controller,
            memory=self.memory,
            android_bridge_caller=self._call_android_bridge,
            on_tool_event=self._on_tool_event,
        )
        self.engine = JarvisLiveEngine(
            config=self.config,
            memory=self.memory,
            dispatcher=self.dispatcher,
            callbacks=EngineCallbacks(
                on_status=lambda s, d: self.signals.status_changed.emit(s, d),
                on_transcript=lambda tid, src, txt, fin: self.signals.transcript_updated.emit(
                    tid, src, txt, fin
                ),
                on_error=lambda m: self.signals.error_occurred.emit(m),
                on_mic_level=lambda lv: self.signals.mic_level.emit(lv),
                on_speaker_level=lambda lv: self.signals.speaker_level.emit(lv),
                on_slept=lambda: self.signals.slept.emit(),
            ),
        )
        self.wake_listener = WakeWordListener(
            on_wake=lambda trailing: self.signals.wake_triggered.emit(trailing),
            on_level=lambda lv: self.signals.mic_level.emit(lv),
            on_status=lambda detail: self.signals.status_changed.emit("standby", detail),
            input_device=self.config.input_device,
            language=self.config.language,
            require_wake_word=self.config.wake_word_enabled,
            continuous=(self.config.backend_mode == "antigravity_mcp"),
        )
        self._engine_future: Optional[Any] = None
        self._transcript_lines: dict[str, str] = {}

        # Listen for Antigravity MCP spoken replies pushed onto HUB_BUS
        HUB_BUS.add_reply_listener(self._on_hub_reply)

        self._build_ui()
        self._connect_signals()
        self._setup_tray()
        self._start_bridge_if_enabled()
        self._start_mcp_if_enabled()

    @property
    def _is_mcp_mode(self) -> bool:
        return self.config.backend_mode == "antigravity_mcp"

    def _build_ui(self) -> None:
        root = QWidget()
        self.setCentralWidget(root)
        main_layout = QVBoxLayout(root)
        main_layout.setContentsMargins(16, 16, 16, 16)
        main_layout.setSpacing(12)

        # Top header bar
        header = QFrame()
        header.setObjectName("panel")
        h_layout = QHBoxLayout(header)
        title_box = QVBoxLayout()
        title_lbl = QLabel("J.A.R.V.I.S.")
        title_lbl.setObjectName("title")
        self.status_lbl = QLabel("Offline • Ready to initialize")
        self.status_lbl.setObjectName("subtitle")
        title_box.addWidget(title_lbl)
        title_box.addWidget(self.status_lbl)
        h_layout.addLayout(title_box)
        h_layout.addStretch()

        info_box = QVBoxLayout()
        info_box.setSpacing(4)
        self.bridge_lbl = QLabel(
            f"Android Bridge: ws://{get_local_ip()}:{self.config.bridge_port}  |  PIN: {self.config.bridge_pin}"
        )
        self.bridge_lbl.setStyleSheet(
            "color: #6ce5ff; background: #071b2d; padding: 5px 10px; border-radius: 8px; font-size: 11px;"
        )
        info_box.addWidget(self.bridge_lbl)

        self.mode_lbl = QLabel(self._format_mode_badge())
        self.mode_lbl.setStyleSheet(
            "color: #79f2c0; background: #072226; padding: 4px 10px; border-radius: 8px; font-size: 11px;"
        )
        info_box.addWidget(self.mode_lbl)
        h_layout.addLayout(info_box)

        self.settings_btn = QPushButton("Settings")
        self.settings_btn.clicked.connect(self._open_settings)
        h_layout.addWidget(self.settings_btn)
        main_layout.addWidget(header)

        # Middle section: Left Arc Reactor + Controls, Right Transcript + Action Feed
        splitter = QSplitter(Qt.Orientation.Horizontal)

        left_panel = QFrame()
        left_panel.setObjectName("panel")
        left_panel.setMaximumWidth(285)
        l_layout = QVBoxLayout(left_panel)
        l_layout.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignHCenter)
        l_layout.setSpacing(10)

        self.reactor = ArcReactorWidget()
        l_layout.addWidget(self.reactor, alignment=Qt.AlignmentFlag.AlignHCenter)

        self.connect_btn = QPushButton(self._primary_button_label())
        self.connect_btn.setObjectName("primary")
        self.connect_btn.clicked.connect(self._toggle_connection)
        l_layout.addWidget(self.connect_btn)

        self.wake_btn = QPushButton(
            f'Wake Word "Jarvis": {"ON" if self.config.wake_word_enabled else "OFF"}'
        )
        self.wake_btn.setCheckable(True)
        self.wake_btn.setChecked(self.config.wake_word_enabled)
        self.wake_btn.toggled.connect(self._toggle_wake_word)
        l_layout.addWidget(self.wake_btn)

        self.mute_btn = QPushButton("Mute Microphone")
        self.mute_btn.setCheckable(True)
        self.mute_btn.toggled.connect(self._toggle_mute)
        l_layout.addWidget(self.mute_btn)

        self.vision_btn = QPushButton("Live Screen Vision: OFF")
        self.vision_btn.setCheckable(True)
        self.vision_btn.setChecked(self.config.auto_screen_vision)
        self.vision_btn.toggled.connect(self._toggle_vision)
        l_layout.addWidget(self.vision_btn)

        self.safe_btn = QPushButton(
            f"Safe Mode: {'ON' if self.config.safe_mode else 'OFF (Full Auto)'}"
        )
        self.safe_btn.setCheckable(True)
        self.safe_btn.setChecked(self.config.safe_mode)
        self.safe_btn.toggled.connect(self._toggle_safe_mode)
        l_layout.addWidget(self.safe_btn)

        self.kill_btn = QPushButton("EMERGENCY STOP (ESC)")
        self.kill_btn.setObjectName("danger")
        self.kill_btn.clicked.connect(self._emergency_stop)
        l_layout.addWidget(self.kill_btn)

        self.peer_lbl = QLabel("Android Linked: None")
        self.peer_lbl.setStyleSheet("color: #7ea8c7; font-size: 11px; margin-top: 8px;")
        self.peer_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        l_layout.addWidget(self.peer_lbl)

        l_layout.addStretch()
        splitter.addWidget(left_panel)

        # Right side: Live transcript + Tool Execution Log
        right_panel = QFrame()
        right_panel.setObjectName("panel")
        r_layout = QVBoxLayout(right_panel)

        r_layout.addWidget(QLabel("LIVE CONVERSATION"))
        self.transcript_view = QTextEdit()
        self.transcript_view.setReadOnly(True)
        self.transcript_view.setFont(QFont("Segoe UI", 10))
        r_layout.addWidget(self.transcript_view, stretch=3)

        r_layout.addWidget(QLabel("SYSTEM & DEVICE CONTROL LOG"))
        self.tool_log_view = QTextEdit()
        self.tool_log_view.setReadOnly(True)
        self.tool_log_view.setFont(QFont("Consolas", 9))
        r_layout.addWidget(self.tool_log_view, stretch=2)

        splitter.addWidget(right_panel)
        splitter.setSizes([270, 730])
        main_layout.addWidget(splitter, stretch=1)

        # Bottom text barge-in / MCP command bar
        bottom = QHBoxLayout()
        self.text_input = QLineEdit()
        self.text_input.setPlaceholderText(
            "Ketik perintah ke J.A.R.V.I.S. (Gemini Live / Antigravity MCP — Enter untuk kirim)..."
        )
        self.text_input.returnPressed.connect(self._send_text_message)
        self.send_btn = QPushButton("Send")
        self.send_btn.clicked.connect(self._send_text_message)
        bottom.addWidget(self.text_input, stretch=1)
        bottom.addWidget(self.send_btn)
        main_layout.addLayout(bottom)

    def _format_mode_badge(self) -> str:
        mode = "Antigravity MCP (0 API Key)" if self._is_mcp_mode else "Gemini Live API (v1beta)"
        mcp_part = (
            f"MCP: http://127.0.0.1:{self.config.mcp_port}/mcp"
            if self.config.mcp_server_enabled
            else "MCP: OFF"
        )
        return f"Mode: {mode}  |  {mcp_part}"

    def _primary_button_label(self) -> str:
        if self._is_mcp_mode:
            return (
                "START MCP STANDBY ('JARVIS')"
                if self.config.wake_word_enabled
                else "START MCP VOICE LOOP"
            )
        return (
            "START STANDBY ('JARVIS')"
            if self.config.wake_word_enabled
            else "INITIATE VOICE LINK"
        )

    def _connect_signals(self) -> None:
        self.signals.status_changed.connect(self._on_status_ui)
        self.signals.transcript_updated.connect(self._on_transcript_ui)
        self.signals.tool_logged.connect(self._on_tool_ui)
        self.signals.error_occurred.connect(self._on_error_ui)
        self.signals.mic_level.connect(self.reactor.set_mic_level)
        self.signals.speaker_level.connect(self.reactor.set_speaker_level)
        self.signals.peers_changed.connect(self._on_peers_ui)
        self.signals.confirm_requested.connect(self._on_confirm_dialog)
        self.signals.wake_triggered.connect(self._on_wake_triggered)
        self.signals.slept.connect(self._on_engine_slept)
        self.signals.mcp_reply_received.connect(self._on_mcp_reply_ui)
        self.signals.android_voice_received.connect(self._on_android_voice_ui)

    def _setup_tray(self) -> None:
        pix = QPixmap(32, 32)
        pix.fill(Qt.GlobalColor.transparent)
        p = QPainter(pix)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setBrush(QColor(56, 232, 255))
        p.setPen(Qt.PenStyle.NoPen)
        p.drawEllipse(4, 4, 24, 24)
        p.end()

        self.tray = QSystemTrayIcon(QIcon(pix), self)
        menu = QMenu()
        show_act = menu.addAction("Show J.A.R.V.I.S.")
        show_act.triggered.connect(self.showNormal)
        stop_act = menu.addAction("Emergency Stop")
        stop_act.triggered.connect(self._emergency_stop)
        quit_act = menu.addAction("Quit")
        quit_act.triggered.connect(QApplication.quit)
        self.tray.setContextMenu(menu)
        self.tray.show()

    def _start_bridge_if_enabled(self) -> None:
        if not self.config.bridge_enabled:
            return
        self.bridge = JarvisLanBridge(
            host=self.config.bridge_host,
            port=self.config.bridge_port,
            pin=self.config.bridge_pin,
            local_tool_executor=self.dispatcher.execute,
            on_peer_change=lambda peers: self.signals.peers_changed.emit(peers),
            on_android_voice_command=lambda dev, txt: self.signals.android_voice_received.emit(
                dev, txt
            ),
        )
        asyncio.run_coroutine_threadsafe(self.bridge.start(), self._loop)

    def _start_mcp_if_enabled(self) -> None:
        if not self.config.mcp_server_enabled or self._mcp_thread is not None:
            return
        try:
            import sys
            from pathlib import Path

            desktop_root = str(Path(__file__).resolve().parents[1])
            if desktop_root not in sys.path:
                sys.path.insert(0, desktop_root)
            from jarvis_mcp import start_embedded_mcp_thread

            self._mcp_thread = start_embedded_mcp_thread(
                controller=self.controller,
                memory=self.memory,
                hub_bus=HUB_BUS,
                android_caller=self._call_android_bridge_threadsafe,
                android_reply_pusher=self._push_reply_to_android_threadsafe,
                host="127.0.0.1",
                port=self.config.mcp_port,
            )
            if self._mcp_thread is not None:
                ts = time.strftime("%H:%M:%S")
                self.tool_log_view.append(
                    f"[{ts}] MCP Server READY at http://127.0.0.1:{self.config.mcp_port}/mcp"
                )
        except Exception as exc:
            self._on_error_ui(f"MCP Server gagal start (install mcp & uvicorn): {exc}")

    async def _call_android_bridge(self, action: str, params: dict[str, Any]) -> dict[str, Any]:
        if not self.bridge:
            return {"ok": False, "error": "LAN Bridge server is disabled."}
        return await self.bridge.call_android_tool(action, params)

    async def _call_android_bridge_threadsafe(
        self, action: str, params: dict[str, Any]
    ) -> dict[str, Any]:
        """Cross-loop safe Android bridge RPC for the embedded uvicorn MCP server thread."""
        if not self.bridge:
            return {"ok": False, "error": "LAN Bridge server is disabled."}
        fut = asyncio.run_coroutine_threadsafe(
            self.bridge.call_android_tool(action, params), self._loop
        )
        return await asyncio.wrap_future(fut)

    async def _push_reply_to_android_threadsafe(self, text: str) -> bool:
        """Cross-loop safe Android reply push for the embedded uvicorn MCP server thread."""
        if not self.bridge:
            return False
        fut = asyncio.run_coroutine_threadsafe(
            self.bridge.broadcast_reply_to_android(text), self._loop
        )
        return bool(await asyncio.wrap_future(fut))

    def _on_hub_reply(self, rec: dict[str, Any]) -> None:
        self.signals.mcp_reply_received.emit(
            str(rec.get("text") or ""),
            str(rec.get("target") or "all"),
        )

    def _on_mcp_reply_ui(self, text: str, target: str) -> None:
        if not text:
            return
        tid = f"mcp-reply-{int(time.time() * 1000)}"
        self._on_transcript_ui(tid, "model", text, True)
        if target in ("all", "windows"):
            speak_windows_tts(text)
        if self._is_mcp_mode and self.wake_listener.is_running:
            self._on_status_ui("standby", "MCP Ready • Tunggu perintah berikutnya")
        else:
            self._on_status_ui("online", "Antigravity MCP replied")

    def _on_android_voice_ui(self, device: str, text: str) -> None:
        ts = time.strftime("%H:%M:%S")
        self.tool_log_view.append(f"[{ts}] ANDROID VOICE [{device}] -> MCP Inbox: {text}")
        tid = f"android-cmd-{int(time.time() * 1000)}"
        self._on_transcript_ui(tid, "user", f"[{device}] {text}", True)
        self.controller.clear_emergency_stop()
        HUB_BUS.push_command(text, source=f"android:{device}")
        self._on_status_ui("acting", f"Antigravity MCP memproses perintah dari {device}...")

    def _confirm_command_sync(self, title: str, command: str) -> bool:
        done = threading.Event()
        holder = {"approved": False}
        self.signals.confirm_requested.emit(title, command, (done, holder))
        done.wait(timeout=30.0)
        return bool(holder["approved"])

    def _on_confirm_dialog(self, title: str, command: str, payload: object) -> None:
        done, holder = payload  # type: ignore[misc]
        reply = QMessageBox.question(
            self,
            title,
            f"J.A.R.V.I.S. ingin menjalankan perintah sensitif ini:\n\n{command}\n\nIzinkan?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        holder["approved"] = reply == QMessageBox.StandardButton.Yes
        done.set()

    def _start_standby(self) -> None:
        self.controller.clear_emergency_stop()
        self._mcp_armed_one_shot = False
        self.wake_listener.language = self.config.language
        self.wake_listener.require_wake_word = self.config.wake_word_enabled
        self.wake_listener.continuous = self._is_mcp_mode
        self.wake_listener.start()
        self.connect_btn.setText("STOP MCP LISTENER" if self._is_mcp_mode else "STOP STANDBY")
        if self._is_mcp_mode:
            msg = (
                'MCP Mode (0 API Key) • Bilang "Jarvis <perintah>"'
                if self.config.wake_word_enabled
                else "MCP Hands-Free (0 API Key) • Langsung bicara"
            )
            self._on_status_ui("standby", msg)
        else:
            self._on_status_ui("standby", 'Standby • Bilang "Jarvis" untuk mulai')

    def _start_live_session(self, initial_prompt: str = "") -> None:
        self.wake_listener.stop()
        self.controller.clear_emergency_stop()
        self.connect_btn.setText("DISCONNECT")
        self._engine_future = asyncio.run_coroutine_threadsafe(
            self.engine.run(initial_prompt=initial_prompt), self._loop
        )

    def _on_wake_triggered(self, trailing_command: str) -> None:
        ts = time.strftime("%H:%M:%S")
        if self._is_mcp_mode:
            if self._mcp_armed_one_shot:
                self._mcp_armed_one_shot = False
                self.wake_listener.require_wake_word = self.config.wake_word_enabled
            cleaned = (trailing_command or "").strip()
            if not cleaned:
                # User said just "Jarvis" — chime and accept the very next phrase without repeating "Jarvis"
                play_chime(rising=True, output_device=self.config.output_device)
                self._mcp_armed_one_shot = True
                self.wake_listener.require_wake_word = False
                self.tool_log_view.append(f'[{ts}] MCP ARMED ("Jarvis") — dengarkan perintah berikutnya...')
                self._on_status_ui("online", "Mendengarkan perintah untuk Antigravity MCP...")
                return
            play_chime(rising=True, output_device=self.config.output_device)
            self.tool_log_view.append(f"[{ts}] MCP VOICE CMD -> Inbox: {cleaned}")
            self._on_transcript_ui(f"mcp-cmd-{int(time.time() * 1000)}", "user", cleaned, True)
            self.controller.clear_emergency_stop()
            HUB_BUS.push_command(cleaned, source="windows")
            self._on_status_ui("acting", "Menunggu eksekusi Antigravity MCP...")
            return

        play_chime(rising=True, output_device=self.config.output_device)
        self.tool_log_view.append(f'[{ts}] WAKE WORD DETECTED ("Jarvis")')
        self._start_live_session(initial_prompt=trailing_command)

    def _on_engine_slept(self) -> None:
        ts = time.strftime("%H:%M:%S")
        self.tool_log_view.append(f'[{ts}] SLEEP MODE ("Bye Jarvis") — 0 API quota used')
        if self.config.wake_word_enabled:
            self._start_standby()
        else:
            self._reset_connect_button()

    def _reset_connect_button(self) -> None:
        self.connect_btn.setText(self._primary_button_label())

    def _toggle_connection(self) -> None:
        if self.engine.is_running:
            asyncio.run_coroutine_threadsafe(self.engine.stop(), self._loop)
            self.wake_listener.stop()
            self._reset_connect_button()
            return
        if self.wake_listener.is_running:
            self.wake_listener.stop()
            self._reset_connect_button()
            self._on_status_ui("offline", "Standby stopped")
            return
        if self._is_mcp_mode:
            # Antigravity MCP mode requires 0 Gemini API keys!
            self._start_mcp_if_enabled()
            self._start_standby()
            return
        if not self.config.effective_api_key:
            self._open_settings()
            if not self.config.effective_api_key and not self._is_mcp_mode:
                return
            if self._is_mcp_mode:
                self._start_mcp_if_enabled()
                self._start_standby()
                return
        if self.config.wake_word_enabled:
            self._start_standby()
        else:
            self._start_live_session()

    def _toggle_wake_word(self, checked: bool) -> None:
        self.config.wake_word_enabled = checked
        self.config.save()
        self.wake_btn.setText(f'Wake Word "Jarvis": {"ON" if checked else "OFF"}')
        if self._is_mcp_mode and self.wake_listener.is_running:
            self.wake_listener.require_wake_word = checked
            self._on_status_ui(
                "standby",
                'MCP Mode • Bilang "Jarvis <perintah>"' if checked else "MCP Hands-Free • Langsung bicara",
            )
            return
        if not checked and self.wake_listener.is_running:
            self.wake_listener.stop()
            self._on_status_ui("offline", "Wake Word OFF")
        if not self.engine.is_running and not self.wake_listener.is_running:
            self._reset_connect_button()

    def _toggle_mute(self, checked: bool) -> None:
        self.engine.set_muted(checked)
        self.mute_btn.setText("Microphone MUTED" if checked else "Mute Microphone")

    def _toggle_vision(self, checked: bool) -> None:
        self.engine.set_vision_enabled(checked)
        self.config.auto_screen_vision = checked
        self.config.save()
        self.vision_btn.setText(f"Live Screen Vision: {'ON' if checked else 'OFF'}")

    def _toggle_safe_mode(self, checked: bool) -> None:
        self.controller.safe_mode = checked
        self.config.safe_mode = checked
        self.config.save()
        self.safe_btn.setText(f"Safe Mode: {'ON' if checked else 'OFF (Full Auto)'}")

    def _emergency_stop(self) -> None:
        self.controller.trigger_emergency_stop()
        self.wake_listener.stop()
        self.engine.audio_io.flush_playback()
        if self.engine.is_running:
            asyncio.run_coroutine_threadsafe(self.engine.stop(), self._loop)
        HUB_BUS.push_command("STOP", source="windows", kind="stop")
        self._reset_connect_button()
        self._on_status_ui("error", "EMERGENCY STOP triggered — all actions halted")

    def _send_text_message(self) -> None:
        text = self.text_input.text().strip()
        if not text:
            return
        self.text_input.clear()
        if self._is_mcp_mode:
            self._start_mcp_if_enabled()
            self.controller.clear_emergency_stop()
            self._on_transcript_ui(f"mcp-txt-{int(time.time() * 1000)}", "user", text, True)
            HUB_BUS.push_command(text, source="windows")
            self._on_status_ui("acting", "Dikirim ke Antigravity MCP inbox...")
            return
        if not self.engine.is_running:
            if not self.config.effective_api_key:
                self._on_error_ui(
                    "Masukkan Gemini API Key di Settings, atau pindah ke Antigravity MCP Mode (0 API Key)."
                )
                return
            self._start_live_session(initial_prompt=text)
            return
        asyncio.run_coroutine_threadsafe(self.engine.send_text_barge_in(text), self._loop)

    def _open_settings(self) -> None:
        dlg = SettingsDialog(self.config, self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            dlg.apply_to_config()
            self.controller.human_override.enabled = self.config.human_override_enabled
            self.bridge_lbl.setText(
                f"Android Bridge: ws://{get_local_ip()}:{self.config.bridge_port}  |  PIN: {self.config.bridge_pin}"
            )
            self.mode_lbl.setText(self._format_mode_badge())
            if not self.engine.is_running and not self.wake_listener.is_running:
                self._reset_connect_button()
            if self.config.mcp_server_enabled:
                self._start_mcp_if_enabled()

    def _on_tool_event(self, name: str, args: dict[str, Any], result: dict[str, Any]) -> None:
        self.signals.tool_logged.emit(
            name,
            json.dumps(args, ensure_ascii=False),
            json.dumps(result, ensure_ascii=False)[:400],
        )

    def _on_status_ui(self, state: str, detail: str) -> None:
        self.reactor.set_state(state)
        self.status_lbl.setText(f"{state.upper()} • {detail}")
        if state in ("offline", "error") and not self.wake_listener.is_running:
            self._reset_connect_button()

    def _on_transcript_ui(self, tid: str, source: str, text: str, is_final: bool) -> None:
        label = "YOU" if source == "user" else "J.A.R.V.I.S."
        color = "#89e8ff" if source == "user" else "#ffffff"
        self._transcript_lines[tid] = f'<b style="color:{color}">{label}:</b> {text}'
        recent = list(self._transcript_lines.values())[-40:]
        self.transcript_view.setHtml("<br><br>".join(recent))
        sb = self.transcript_view.verticalScrollBar()
        sb.setValue(sb.maximum())

    def _on_tool_ui(self, name: str, args_json: str, res_json: str) -> None:
        ts = time.strftime("%H:%M:%S")
        self.tool_log_view.append(f"[{ts}] {name}({args_json}) -> {res_json}")

    def _on_error_ui(self, message: str) -> None:
        ts = time.strftime("%H:%M:%S")
        self.tool_log_view.append(f'<span style="color:#ff6b81">[{ts}] ERROR: {message}</span>')

    def _on_peers_ui(self, peers: list[str]) -> None:
        text = ", ".join(peers) if peers else "None"
        self.peer_lbl.setText(f"Android Linked: {text}")

    def closeEvent(self, event) -> None:
        self.wake_listener.stop()
        self.highlight_overlay.hide()
        if self.engine.is_running:
            asyncio.run_coroutine_threadsafe(self.engine.stop(), self._loop)
        if self.bridge:
            asyncio.run_coroutine_threadsafe(self.bridge.stop(), self._loop)
        self._loop.call_soon_threadsafe(self._loop.stop)
        super().closeEvent(event)
