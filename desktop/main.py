"""Entry point for J.A.R.V.I.S. Windows Desktop Assistant."""

from __future__ import annotations

import sys

from PySide6.QtCore import QMetaObject, Qt
from PySide6.QtWidgets import QApplication

from jarvis.config import JarvisConfig
from jarvis.hud_ui import JarvisHudWindow


def _register_global_hotkeys(window: JarvisHudWindow, config: JarvisConfig) -> object | None:
    """Register global hotkeys (toggle mute + emergency stop) if pynput is available."""
    try:
        from pynput import keyboard  # type: ignore

        def _toggle_mute() -> None:
            QMetaObject.invokeMethod(
                window.mute_btn,
                "toggle",
                Qt.ConnectionType.QueuedConnection,
            )

        def _kill() -> None:
            QMetaObject.invokeMethod(
                window.kill_btn,
                "click",
                Qt.ConnectionType.QueuedConnection,
            )

        hotkeys = keyboard.GlobalHotKeys(
            {
                config.hotkey_toggle: _toggle_mute,
                config.hotkey_kill: _kill,
            }
        )
        hotkeys.start()
        return hotkeys
    except Exception:
        return None


def main() -> int:
    app = QApplication(sys.argv)
    app.setApplicationName("J.A.R.V.I.S.")

    config = JarvisConfig.load()
    window = JarvisHudWindow(config)
    hotkey_listener = _register_global_hotkeys(window, config)
    window.show()

    exit_code = app.exec()
    if hotkey_listener is not None and hasattr(hotkey_listener, "stop"):
        try:
            hotkey_listener.stop()
        except Exception:
            pass
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
