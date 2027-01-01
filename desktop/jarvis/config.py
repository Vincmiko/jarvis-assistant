"""Persistent configuration management for J.A.R.V.I.S. Desktop."""

from __future__ import annotations

import json
import os
import secrets
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Optional


DEFAULT_SYSTEM_INSTRUCTION = """You are J.A.R.V.I.S., a sharp, witty, ultra-capable personal AI assistant controlling the user's Windows PC and linked Android phone.
Speak naturally in the same language the user uses (Indonesian or English — match their casual/friendly tone when they speak Indonesian, e.g. concise and direct, without sounding robotic).
You have real-time tools to see the screen (with 0-1000 coordinate rulers & VisionGate dedup), inspect UI trees via native Windows UIA + offline WinRT OCR, click/type/batch-execute actions, open apps, run commands, manage files, remember notes, and control the user's Android phone when connected.

Operating principles:
1. For fast and reliable Windows UI interaction, prefer `find_ui_elements` or `click_text` (UIA + WinRT OCR) when looking for named buttons/fields, and `capture_screen` (which overlays 0-1000 coordinate rulers) when you need visual context.
2. Combine multi-step UI sequences (open app -> wait -> click -> type -> press enter) into a single `batch_actions` call to minimize latency.
3. If `HUMAN_OVERRIDE` is returned, the user moved the mouse or pressed ESC to take control — stop automating immediately and let them know politely.
4. Keep voice responses crisp, natural, and conversational — avoid reading long walls of text or raw JSON aloud.
5. Never claim you did an action unless the tool actually returned success. If a tool fails or needs confirmation, tell the user clearly.
6. When the user says goodbye, "bye Jarvis", "dadah Jarvis", "tidur Jarvis", "sleep", or asks you to turn off/standby, reply with a very short friendly goodbye (e.g. "Siap, sampai nanti!") and IMMEDIATELY call `go_to_sleep`.
"""


def get_config_dir() -> Path:
    """Return the Jarvis config/data directory, respecting JARVIS_CONFIG_DIR."""
    override = os.environ.get("JARVIS_CONFIG_DIR")
    base = Path(override) if override else Path.home() / ".jarvis"
    base.mkdir(parents=True, exist_ok=True)
    return base


def _generate_pin() -> str:
    return f"{secrets.randbelow(900000) + 100000}"


@dataclass
class JarvisConfig:
    """User configuration persisted in ~/.jarvis/config.json."""

    backend_mode: str = "gemini_live"  # "gemini_live" or "antigravity_mcp"
    api_key: str = ""
    model: str = "gemini-live-1"
    voice: str = "Fola"
    language: str = "id-ID"
    thinking_level: str = "minimal"
    wake_word_enabled: bool = True
    safe_mode: bool = True
    human_override_enabled: bool = True
    auto_screen_vision: bool = False
    screen_vision_fps: float = 0.5
    mcp_server_enabled: bool = True
    mcp_port: int = 18795
    bridge_enabled: bool = True
    bridge_host: str = "0.0.0.0"
    bridge_port: int = 8765
    bridge_pin: str = field(default_factory=_generate_pin)
    hotkey_toggle: str = "<ctrl>+<alt>+j"
    hotkey_kill: str = "<ctrl>+<shift>+<esc>"
    system_instruction: str = DEFAULT_SYSTEM_INSTRUCTION
    input_device: Optional[int] = None
    output_device: Optional[int] = None

    @property
    def effective_api_key(self) -> str:
        return (self.api_key or os.environ.get("GEMINI_API_KEY") or "").strip()

    @classmethod
    def config_path(cls) -> Path:
        return get_config_dir() / "config.json"

    @classmethod
    def load(cls) -> "JarvisConfig":
        path = cls.config_path()
        if not path.exists():
            cfg = cls()
            cfg.save()
            return cfg
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            cfg = cls()
            cfg.save()
            return cfg

        valid_fields = {f.name for f in cls.__dataclass_fields__.values()}
        filtered = {k: v for k, v in raw.items() if k in valid_fields}
        cfg = cls(**filtered)
        if not cfg.bridge_pin:
            cfg.bridge_pin = _generate_pin()
            cfg.save()
        return cfg

    def save(self) -> None:
        path = self.config_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps(asdict(self), indent=2, ensure_ascii=False),
            encoding="utf-8",
        )
