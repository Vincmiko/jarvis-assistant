"""Full Windows OS automation engine with UIA, WinRT OCR, VisionGate, 0-1000 rulers,
HumanOverrideGuard, click-through highlight overlay, and batched multi-step actions."""

from __future__ import annotations

import base64
import io
import os
import platform
import re
import subprocess
import threading
import time
import webbrowser
from pathlib import Path
from typing import Any, Callable, Optional

from PIL import Image

from .human_override import HumanOverrideError, HumanOverrideGuard
from .uia_engine import WindowsUIAEngine
from .vision_gate import VisionGate
from .winrt_ocr import WinRtOcrEngine

# Normalized coordinate scale (0..1000) used by Gemini Vision & UIA tool calls
NORM_MAX = 1000

WINDOWS_APP_ALIASES: dict[str, str] = {
    "chrome": "chrome",
    "google chrome": "chrome",
    "edge": "msedge",
    "microsoft edge": "msedge",
    "firefox": "firefox",
    "notepad": "notepad",
    "calculator": "calc",
    "calc": "calc",
    "kalkulator": "calc",
    "explorer": "explorer",
    "file explorer": "explorer",
    "cmd": "cmd",
    "command prompt": "cmd",
    "powershell": "powershell",
    "terminal": "wt",
    "windows terminal": "wt",
    "vscode": "code",
    "vs code": "code",
    "visual studio code": "code",
    "paint": "mspaint",
    "task manager": "taskmgr",
    "settings": "ms-settings:",
    "pengaturan": "ms-settings:",
    "spotify": "spotify:",
    "discord": "discord:",
    "whatsapp": "whatsapp:",
    "word": "winword",
    "excel": "excel",
    "powerpoint": "powerpnt",
    "snipping tool": "snippingtool",
    "control panel": "control",
    "steam": "steam:",
}

DANGEROUS_COMMAND_PATTERNS: list[re.Pattern[str]] = [
    re.compile(r"\brm\s+(-[a-z]*r[a-z]*f|-[a-z]*f[a-z]*r|--recursive)\b", re.IGNORECASE),
    re.compile(r"\bremove-item\b.*(-recurse|-force)", re.IGNORECASE),
    re.compile(r"\b(rmdir|rd)\s+/s\b", re.IGNORECASE),
    re.compile(r"\bdel\s+/[sqf]\b", re.IGNORECASE),
    re.compile(r"\b(format|diskpart|bcdedit|cipher|vssadmin)\b", re.IGNORECASE),
    re.compile(r"\b(shutdown|restart-computer|stop-computer)\b", re.IGNORECASE),
    re.compile(r"\breg\s+delete\b", re.IGNORECASE),
    re.compile(r"\bnetsh\s+.*reset\b", re.IGNORECASE),
    re.compile(r"\b(icacls|takeown)\b", re.IGNORECASE),
]


def is_dangerous_command(command: str) -> bool:
    """Return True if a shell command looks destructive or system-altering."""
    for pattern in DANGEROUS_COMMAND_PATTERNS:
        if pattern.search(command):
            return True
    return False


def norm_to_screen(x: float, y: float, screen_w: int, screen_h: int) -> tuple[int, int]:
    """Convert normalized 0..1000 coordinates to clamped screen pixel coordinates."""
    clamped_x = max(0.0, min(float(NORM_MAX), float(x)))
    clamped_y = max(0.0, min(float(NORM_MAX), float(y)))
    px = int(round((clamped_x / NORM_MAX) * max(1, screen_w - 1)))
    py = int(round((clamped_y / NORM_MAX) * max(1, screen_h - 1)))
    return px, py


class WindowsController:
    """Executes desktop actions on Windows with UIA, WinRT OCR, VisionGate, and HumanOverrideGuard."""

    def __init__(
        self,
        safe_mode: bool = True,
        confirm_callback: Optional[Callable[[str, str], bool]] = None,
        overlay_flash_cb: Optional[Callable[[int, int, str, str], None]] = None,
        human_override: Optional[HumanOverrideGuard] = None,
    ) -> None:
        self.safe_mode = safe_mode
        self.confirm_callback = confirm_callback
        self.overlay_flash_cb = overlay_flash_cb
        self.abort_event = threading.Event()
        self.human_override = human_override or HumanOverrideGuard(enabled=True)
        self.vision_gate = VisionGate(heartbeat_s=25.0)
        self.uia = WindowsUIAEngine()
        self.ocr = WinRtOcrEngine()
        self._pyautogui = self._import_pyautogui()

    @staticmethod
    def _import_pyautogui() -> Any:
        try:
            import pyautogui  # type: ignore

            pyautogui.FAILSAFE = True  # Move mouse to top-left corner to abort
            pyautogui.PAUSE = 0.04
            return pyautogui
        except Exception:
            return None

    def trigger_emergency_stop(self) -> None:
        """Immediately halt pending or subsequent input actions."""
        self.abort_event.set()
        self.human_override.end_sequence()

    def clear_emergency_stop(self) -> None:
        self.abort_event.clear()
        self.human_override.reset_pause()

    def _check_guards(self) -> Optional[dict[str, Any]]:
        if self.abort_event.is_set():
            return {"ok": False, "error": "Emergency stop is active. Reset stop flag to resume."}
        try:
            self.human_override.check()
        except HumanOverrideError as exc:
            return {"ok": False, "human_override": True, "error": str(exc)}
        return None

    def _flash(self, px: int, py: int, label: str, color: str = "#38e8ff") -> None:
        if self.overlay_flash_cb:
            try:
                self.overlay_flash_cb(px, py, label, color)
            except Exception:
                pass

    def _screen_size(self) -> tuple[int, int]:
        if self._pyautogui is not None:
            size = self._pyautogui.size()
            return int(size.width), int(size.height)
        return 1920, 1080

    def _active_window_title(self) -> str:
        try:
            import pygetwindow as gw  # type: ignore

            win = gw.getActiveWindow()
            return (win.title or "").strip() if win else ""
        except Exception:
            return ""

    def capture_screen_pil(self, monitor_index: int = 1) -> Image.Image:
        """Capture primary screen as a PIL RGB image."""
        import mss  # type: ignore

        with mss.mss() as sct:
            idx = monitor_index if monitor_index < len(sct.monitors) else 1
            mon = sct.monitors[idx]
            shot = sct.grab(mon)
            return Image.frombytes("RGB", shot.size, shot.rgb)

    def capture_screen_jpeg(
        self,
        max_width: int = 1280,
        quality: int = 70,
        monitor_index: int = 1,
        draw_rulers: bool = True,
    ) -> tuple[bytes, int, int]:
        """Capture primary screen as JPEG bytes with optional 0-1000 coordinate rulers."""
        from .vision_gate import draw_norm_rulers

        img = self.capture_screen_pil(monitor_index=monitor_index)
        orig_w, orig_h = img.size
        if orig_w > max_width:
            ratio = max_width / float(orig_w)
            img = img.resize((max_width, max(1, int(orig_h * ratio))), Image.Resampling.LANCZOS)
        if draw_rulers:
            img = draw_norm_rulers(img)
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=quality, optimize=True)
        return buf.getvalue(), orig_w, orig_h

    def capture_screen_b64(
        self,
        max_width: int = 1280,
        quality: int = 70,
        draw_rulers: bool = True,
        force_full: bool = False,
        use_vision_gate: bool = True,
    ) -> dict[str, Any]:
        """Return base64 JPEG screenshot metadata gated by VisionGate with 0-1000 rulers."""
        try:
            img = self.capture_screen_pil()
            win_title = self._active_window_title()
            if use_vision_gate:
                gated = self.vision_gate.process_frame(
                    img,
                    active_window=win_title,
                    draw_rulers=draw_rulers,
                    max_width=max_width,
                    quality=quality,
                    force_full=force_full,
                )
                jpeg_bytes = gated.get("jpeg_bytes")
                resp: dict[str, Any] = {
                    "ok": True,
                    "decision": gated["decision"],
                    "width": gated["width"],
                    "height": gated["height"],
                    "active_window": win_title,
                    "note": gated["note"],
                }
                if jpeg_bytes is not None:
                    resp["mime_type"] = "image/jpeg"
                    resp["jpeg_b64"] = base64.b64encode(jpeg_bytes).decode("ascii")
                    resp["bytes"] = len(jpeg_bytes)
                if "crop_box_norm" in gated:
                    resp["crop_box_norm"] = gated["crop_box_norm"]
                return resp

            data, w, h = self.capture_screen_jpeg(
                max_width=max_width, quality=quality, draw_rulers=draw_rulers
            )
            return {
                "ok": True,
                "decision": "full",
                "width": w,
                "height": h,
                "active_window": win_title,
                "mime_type": "image/jpeg",
                "jpeg_b64": base64.b64encode(data).decode("ascii"),
                "bytes": len(data),
            }
        except Exception as exc:
            return {"ok": False, "error": f"Screen capture failed: {exc}"}

    def find_ui_elements(self, query: str = "", control_type: str = "") -> dict[str, Any]:
        """Inspect live UI controls on the active Windows window using native IUIAutomation."""
        return self.uia.list_elements(query=query, control_type=control_type)

    def ocr_screen(self, query: str = "") -> dict[str, Any]:
        """Run offline Windows 11 WinRT OCR over the current screen and return 0-1000 coords."""
        try:
            img = self.capture_screen_pil()
            return self.ocr.recognize_image(img, query=query)
        except Exception as exc:
            return {"ok": False, "error": f"OCR screen failed: {exc}", "items": []}

    def click_text(self, text: str, button: str = "left", clicks: int = 1) -> dict[str, Any]:
        """Find a button/link/label via native UIA first, falling back to WinRT OCR, then click it."""
        if err := self._check_guards():
            return err

        # 1. Try fast native Windows IUIAutomation first
        elem = self.uia.find_element_center(query=text)
        if elem is not None:
            res = self.mouse_click(elem["cx"], elem["cy"], button=button, clicks=clicks)
            if res.get("ok"):
                res["matched_via"] = "uia"
                res["element_name"] = elem["name"]
            return res

        # 2. Fallback to offline Windows WinRT OCR (works on Canvas/Games/Images/WebGL)
        ocr_res = self.ocr_screen(query=text)
        items = ocr_res.get("items") or []
        if items:
            best = items[0]
            res = self.mouse_click(best["cx"], best["cy"], button=button, clicks=clicks)
            if res.get("ok"):
                res["matched_via"] = "winrt_ocr"
                res["element_name"] = best["text"]
            return res

        return {
            "ok": False,
            "error": f"Could not find '{text}' via Windows UIA or WinRT OCR. Call capture_screen to inspect visually.",
        }

    def mouse_move(self, x: float, y: float, duration: float = 0.12) -> dict[str, Any]:
        if err := self._check_guards():
            return err
        if self._pyautogui is None:
            return {"ok": False, "error": "pyautogui is unavailable in this environment."}
        sw, sh = self._screen_size()
        px, py = norm_to_screen(x, y, sw, sh)
        self._flash(px, py, "MOVE")
        self._pyautogui.moveTo(px, py, duration=max(0.0, min(2.0, float(duration))))
        self.human_override.mark_ai_input((px, py))
        return {"ok": True, "pixel_x": px, "pixel_y": py, "screen": [sw, sh]}

    def mouse_click(
        self,
        x: Optional[float] = None,
        y: Optional[float] = None,
        button: str = "left",
        clicks: int = 1,
    ) -> dict[str, Any]:
        if err := self._check_guards():
            return err
        if self._pyautogui is None:
            return {"ok": False, "error": "pyautogui is unavailable in this environment."}
        btn = button if button in ("left", "right", "middle") else "left"
        click_count = max(1, min(3, int(clicks)))
        if x is not None and y is not None:
            sw, sh = self._screen_size()
            px, py = norm_to_screen(x, y, sw, sh)
            self._flash(px, py, f"{btn.upper()} CLICK" if click_count == 1 else "DOUBLE CLICK")
            self._pyautogui.click(px, py, clicks=click_count, button=btn)
            self.human_override.mark_ai_input((px, py))
            return {"ok": True, "pixel_x": px, "pixel_y": py, "button": btn, "clicks": click_count}
        self._pyautogui.click(clicks=click_count, button=btn)
        self.human_override.mark_ai_input()
        return {"ok": True, "button": btn, "clicks": click_count}

    def mouse_drag(
        self,
        x1: float,
        y1: float,
        x2: float,
        y2: float,
        duration: float = 0.28,
        button: str = "left",
    ) -> dict[str, Any]:
        if err := self._check_guards():
            return err
        if self._pyautogui is None:
            return {"ok": False, "error": "pyautogui is unavailable in this environment."}
        sw, sh = self._screen_size()
        px1, py1 = norm_to_screen(x1, y1, sw, sh)
        px2, py2 = norm_to_screen(x2, y2, sw, sh)
        self._flash(px2, py2, "DRAG", "#ffb838")
        self._pyautogui.moveTo(px1, py1, duration=0.06)
        self.human_override.mark_ai_input((px1, py1))
        self._pyautogui.dragTo(
            px2, py2, duration=max(0.05, min(3.0, float(duration))), button=button
        )
        self.human_override.mark_ai_input((px2, py2))
        return {"ok": True, "from": [px1, py1], "to": [px2, py2]}

    def mouse_scroll(
        self, amount: int, x: Optional[float] = None, y: Optional[float] = None
    ) -> dict[str, Any]:
        if err := self._check_guards():
            return err
        if self._pyautogui is None:
            return {"ok": False, "error": "pyautogui is unavailable in this environment."}
        if x is not None and y is not None:
            sw, sh = self._screen_size()
            px, py = norm_to_screen(x, y, sw, sh)
            self._flash(px, py, "SCROLL")
            self._pyautogui.scroll(int(amount), x=px, y=py)
            self.human_override.mark_ai_input((px, py))
            return {"ok": True, "amount": int(amount), "pixel_x": px, "pixel_y": py}
        self._pyautogui.scroll(int(amount))
        self.human_override.mark_ai_input()
        return {"ok": True, "amount": int(amount)}

    def keyboard_type(self, text: str, press_enter: bool = False) -> dict[str, Any]:
        if err := self._check_guards():
            return err
        if self._pyautogui is None:
            return {"ok": False, "error": "pyautogui is unavailable in this environment."}

        is_ascii = all(ord(ch) < 128 for ch in text)
        if is_ascii:
            self._pyautogui.write(text, interval=0.012)
        else:
            try:
                import pyperclip  # type: ignore

                prev = pyperclip.paste()
                pyperclip.copy(text)
                self._pyautogui.hotkey("ctrl", "v")
                time.sleep(0.04)
                pyperclip.copy(prev)
            except Exception:
                self._pyautogui.write(text, interval=0.012)

        if press_enter:
            self._pyautogui.press("enter")
        self.human_override.mark_ai_input()
        return {"ok": True, "typed_chars": len(text), "pressed_enter": press_enter}

    def keyboard_press(self, key: str, presses: int = 1) -> dict[str, Any]:
        if err := self._check_guards():
            return err
        if self._pyautogui is None:
            return {"ok": False, "error": "pyautogui is unavailable in this environment."}
        k = key.lower().strip()
        if k in ("esc", "escape"):
            self.human_override.mark_ai_escape()
        self._pyautogui.press(k, presses=max(1, min(20, int(presses))))
        self.human_override.mark_ai_input()
        return {"ok": True, "key": key, "presses": presses}

    def keyboard_hotkey(self, keys: list[str]) -> dict[str, Any]:
        if err := self._check_guards():
            return err
        if self._pyautogui is None:
            return {"ok": False, "error": "pyautogui is unavailable in this environment."}
        cleaned = [k.strip().lower() for k in keys if k.strip()]
        if not cleaned:
            return {"ok": False, "error": "No keys provided."}
        if any(k in ("esc", "escape") for k in cleaned):
            self.human_override.mark_ai_escape()
        self._pyautogui.hotkey(*cleaned)
        self.human_override.mark_ai_input()
        return {"ok": True, "keys": cleaned}

    def batch_actions(self, steps: list[dict[str, Any]]) -> dict[str, Any]:
        """Execute a sequence of desktop actions in 1 tool call with HumanOverrideGuard protection."""
        if not steps:
            return {"ok": False, "error": "No steps provided to batch_actions."}

        self.human_override.begin_sequence()
        results: list[dict[str, Any]] = []
        try:
            for idx, step in enumerate(steps[:15]):
                if err := self._check_guards():
                    results.append({"step": idx, **err})
                    out = {"ok": False, "halted_at": idx, "results": results, "error": err["error"]}
                    if err.get("human_override"):
                        out["human_override"] = True
                    return out

                action = str(step.get("action") or "").strip().lower()
                if action == "wait":
                    ms = max(50, min(5000, int(step.get("ms", 400))))
                    time.sleep(ms / 1000.0)
                    res: dict[str, Any] = {"ok": True, "waited_ms": ms}
                elif action == "click":
                    res = self.mouse_click(
                        step.get("x"),
                        step.get("y"),
                        str(step.get("button", "left")),
                        int(step.get("clicks", 1)),
                    )
                elif action == "click_text":
                    res = self.click_text(
                        str(step.get("text", "")),
                        str(step.get("button", "left")),
                        int(step.get("clicks", 1)),
                    )
                elif action == "move":
                    res = self.mouse_move(float(step["x"]), float(step["y"]))
                elif action == "drag":
                    res = self.mouse_drag(
                        float(step["x1"]), float(step["y1"]), float(step["x2"]), float(step["y2"])
                    )
                elif action == "scroll":
                    res = self.mouse_scroll(int(step.get("amount", -400)), step.get("x"), step.get("y"))
                elif action == "type":
                    res = self.keyboard_type(
                        str(step.get("text", "")), bool(step.get("press_enter", False))
                    )
                elif action == "press":
                    res = self.keyboard_press(str(step.get("key", "enter")), int(step.get("presses", 1)))
                elif action == "hotkey":
                    res = self.keyboard_hotkey(list(step.get("keys") or []))
                elif action == "open_app":
                    res = self.open_app(str(step.get("app_name", "")), str(step.get("args", "")))
                elif action == "open_url":
                    res = self.open_url(str(step.get("url", "")))
                elif action == "focus_window":
                    res = self.focus_window(str(step.get("title_query", "")))
                else:
                    res = {"ok": False, "error": f"Unknown batch action '{action}'"}

                results.append({"step": idx, "action": action, **res})
                if not res.get("ok"):
                    out = {"ok": False, "failed_at": idx, "results": results, "error": res.get("error")}
                    if res.get("human_override"):
                        out["human_override"] = True
                    return out
        finally:
            self.human_override.end_sequence()

        return {"ok": True, "completed": len(results), "results": results}

    def open_app(self, app_name: str, args: str = "") -> dict[str, Any]:
        if err := self._check_guards():
            return err
        raw = app_name.strip()
        target = WINDOWS_APP_ALIASES.get(raw.lower(), raw)
        try:
            if platform.system() == "Windows":
                if target.endswith(":"):
                    os.startfile(target)  # type: ignore[attr-defined]
                else:
                    cmd = f'start "" "{target}" {args}'.strip()
                    subprocess.Popen(cmd, shell=True)
            else:
                subprocess.Popen([target] + (args.split() if args else []))
            return {"ok": True, "launched": target}
        except Exception as exc:
            return {"ok": False, "error": f"Failed to launch '{app_name}': {exc}"}

    def open_url(self, url: str) -> dict[str, Any]:
        if err := self._check_guards():
            return err
        cleaned = url.strip()
        if not cleaned.startswith(("http://", "https://")):
            cleaned = "https://" + cleaned
        ok = webbrowser.open(cleaned)
        return {"ok": bool(ok), "url": cleaned}

    def list_windows(self) -> dict[str, Any]:
        try:
            import pygetwindow as gw  # type: ignore

            titles = [w.title for w in gw.getAllWindows() if w.title and w.title.strip()]
            active = gw.getActiveWindow()
            return {
                "ok": True,
                "active_window": active.title if active else "",
                "windows": titles[:40],
            }
        except Exception as exc:
            return {"ok": False, "error": f"list_windows unavailable: {exc}"}

    def focus_window(self, title_query: str) -> dict[str, Any]:
        if err := self._check_guards():
            return err
        try:
            import pygetwindow as gw  # type: ignore

            q = title_query.strip().lower()
            matches = [w for w in gw.getAllWindows() if q in (w.title or "").lower()]
            if not matches:
                return {"ok": False, "error": f"No open window matching '{title_query}'."}
            win = matches[0]
            if win.isMinimized:
                win.restore()
            win.activate()
            return {"ok": True, "focused": win.title}
        except Exception as exc:
            return {"ok": False, "error": f"focus_window failed: {exc}"}

    def run_command(
        self, command: str, shell: str = "powershell", timeout: int = 20
    ) -> dict[str, Any]:
        if err := self._check_guards():
            return err
        dangerous = is_dangerous_command(command)
        if dangerous and self.safe_mode:
            if self.confirm_callback is None:
                return {
                    "ok": False,
                    "blocked": True,
                    "error": (
                        "Command flagged as potentially destructive while Safe Mode is ON. "
                        "Ask the user to confirm or disable Safe Mode in the HUD."
                    ),
                }
            approved = self.confirm_callback("Confirm Sensitive Command", command)
            if not approved:
                return {"ok": False, "blocked": True, "error": "User declined command execution."}

        try:
            if platform.system() == "Windows":
                if shell.lower() == "cmd":
                    argv = ["cmd", "/c", command]
                else:
                    argv = ["powershell", "-NoProfile", "-Command", command]
            else:
                argv = ["bash", "-lc", command]

            proc = subprocess.run(
                argv,
                capture_output=True,
                text=True,
                timeout=max(1, min(60, int(timeout))),
            )
            return {
                "ok": proc.returncode == 0,
                "returncode": proc.returncode,
                "stdout": proc.stdout[-4000:],
                "stderr": proc.stderr[-2000:],
            }
        except subprocess.TimeoutExpired:
            return {"ok": False, "error": f"Command timed out after {timeout}s."}
        except Exception as exc:
            return {"ok": False, "error": f"Command failed: {exc}"}

    def clipboard_get(self) -> dict[str, Any]:
        try:
            import pyperclip  # type: ignore

            return {"ok": True, "text": pyperclip.paste()[:4000]}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def clipboard_set(self, text: str) -> dict[str, Any]:
        try:
            import pyperclip  # type: ignore

            pyperclip.copy(text)
            return {"ok": True, "chars": len(text)}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def media_control(self, action: str) -> dict[str, Any]:
        if err := self._check_guards():
            return err
        if self._pyautogui is None:
            return {"ok": False, "error": "pyautogui is unavailable."}
        key_map = {
            "play_pause": "playpause",
            "next": "nexttrack",
            "prev": "prevtrack",
            "volume_up": "volumeup",
            "volume_down": "volumedown",
            "mute": "volumemute",
        }
        key = key_map.get(action.lower())
        if not key:
            return {"ok": False, "error": f"Unknown media action '{action}'."}
        self._pyautogui.press(key)
        self.human_override.mark_ai_input()
        return {"ok": True, "action": action}

    def get_system_info(self) -> dict[str, Any]:
        info: dict[str, Any] = {
            "ok": True,
            "os": f"{platform.system()} {platform.release()}",
            "machine": platform.machine(),
            "local_time": time.strftime("%Y-%m-%d %H:%M:%S"),
        }
        try:
            import psutil  # type: ignore

            vm = psutil.virtual_memory()
            info["cpu_percent"] = psutil.cpu_percent(interval=0.1)
            info["ram_percent"] = vm.percent
            info["ram_free_gb"] = round(vm.available / (1024**3), 2)
            batt = psutil.sensors_battery()
            if batt:
                info["battery_percent"] = round(batt.percent, 1)
                info["power_plugged"] = bool(batt.power_plugged)
        except Exception:
            pass
        return info

    def file_list(self, directory: str = "~", max_items: int = 50) -> dict[str, Any]:
        try:
            path = Path(directory).expanduser().resolve()
            if not path.is_dir():
                return {"ok": False, "error": f"Not a directory: {path}"}
            items = []
            for entry in sorted(path.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower()))[
                :max_items
            ]:
                items.append(
                    {
                        "name": entry.name,
                        "type": "dir" if entry.is_dir() else "file",
                        "size": entry.stat().st_size if entry.is_file() else None,
                    }
                )
            return {"ok": True, "path": str(path), "items": items}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def file_read(self, file_path: str, max_chars: int = 6000) -> dict[str, Any]:
        try:
            path = Path(file_path).expanduser().resolve()
            content = path.read_text(encoding="utf-8", errors="replace")
            return {
                "ok": True,
                "path": str(path),
                "content": content[:max_chars],
                "truncated": len(content) > max_chars,
            }
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def file_write(self, file_path: str, content: str, append: bool = False) -> dict[str, Any]:
        if err := self._check_guards():
            return err
        try:
            path = Path(file_path).expanduser().resolve()
            path.parent.mkdir(parents=True, exist_ok=True)
            mode = "a" if append else "w"
            with path.open(mode, encoding="utf-8") as f:
                f.write(content)
            return {"ok": True, "path": str(path), "written_chars": len(content)}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}
