"""Native Windows IUIAutomation inspector & direct element actions (with password redaction)."""

from __future__ import annotations

import os
from typing import Any, Optional

INTERACTIVE_TYPES = {
    "Button",
    "Edit",
    "Hyperlink",
    "TabItem",
    "MenuItem",
    "ListItem",
    "CheckBox",
    "RadioButton",
    "ComboBox",
    "TreeItem",
    "Slider",
    "SplitButton",
    "DataItem",
}


class WindowsUIAEngine:
    """Reads live Windows UI elements & performs direct text-based clicks/fills via UIA."""

    def __init__(self) -> None:
        self._available = os.name == "nt"

    def _get_screen_size(self) -> tuple[int, int]:
        if os.name == "nt":
            try:
                import ctypes

                u = ctypes.windll.user32
                return max(1, int(u.GetSystemMetrics(0))), max(1, int(u.GetSystemMetrics(1)))
            except Exception:
                pass
        return 1920, 1080

    def list_elements(
        self,
        query: str = "",
        control_type: str = "",
        max_items: int = 70,
        max_depth: int = 8,
    ) -> dict[str, Any]:
        """Inspect active foreground window controls via pywinauto UIA backend."""
        if os.name != "nt":
            return {"ok": False, "error": "Windows UIA is only available on Windows.", "elements": []}
        try:
            import ctypes
            from pywinauto import Desktop  # type: ignore

            fg_hwnd = int(ctypes.windll.user32.GetForegroundWindow() or 0)
            if not fg_hwnd:
                return {"ok": False, "error": "No active foreground window.", "elements": []}

            sw, sh = self._get_screen_size()
            win = Desktop(backend="uia").window(handle=fg_hwnd)
            win_title = ""
            try:
                win_title = win.window_text() or ""
            except Exception:
                pass

            q = query.strip().lower()
            ctype_filter = control_type.strip().lower()
            results: list[dict[str, Any]] = []

            def _walk(ctrl: Any, depth: int) -> None:
                if len(results) >= max_items or depth > max_depth:
                    return
                try:
                    info = ctrl.element_info
                    ctype = str(getattr(info, "control_type", "") or "")
                    name = str(getattr(info, "name", "") or "").strip()
                    auto_id = str(getattr(info, "automation_id", "") or "").strip()
                    # Redact password fields for privacy & security
                    is_pw = False
                    try:
                        is_pw = bool(getattr(info.element, "CurrentIsPassword", False))
                    except Exception:
                        pass
                    if is_pw:
                        name = "[PASSWORD_REDACTED]"

                    rect = info.rectangle
                    w = rect.right - rect.left
                    h = rect.bottom - rect.top
                    if w > 2 and h > 2 and rect.right > 0 and rect.bottom > 0:
                        cx = max(0, min(1000, int(round(((rect.left + rect.right) / 2.0 / sw) * 1000))))
                        cy = max(0, min(1000, int(round(((rect.top + rect.bottom) / 2.0 / sh) * 1000))))

                        matches_type = (not ctype_filter) or (ctype_filter in ctype.lower())
                        matches_query = (not q) or (q in name.lower()) or (q in auto_id.lower())
                        is_interesting = (ctype in INTERACTIVE_TYPES) or bool(q and matches_query)

                        if is_interesting and matches_type and matches_query and (name or auto_id):
                            item: dict[str, Any] = {
                                "type": ctype,
                                "name": name[:80],
                                "cx": cx,
                                "cy": cy,
                            }
                            if auto_id:
                                item["id"] = auto_id[:40]
                            results.append(item)
                except Exception:
                    return

                try:
                    for child in ctrl.children():
                        _walk(child, depth + 1)
                        if len(results) >= max_items:
                            break
                except Exception:
                    pass

            _walk(win, 0)
            return {
                "ok": True,
                "window": win_title,
                "screen": [sw, sh],
                "count": len(results),
                "elements": results,
            }
        except ImportError:
            return {
                "ok": False,
                "error": "pywinauto is not installed (run setup_windows.bat).",
                "elements": [],
            }
        except Exception as exc:
            return {"ok": False, "error": f"UIA scan failed: {exc}", "elements": []}

    def find_element_center(
        self, query: str, control_type: str = ""
    ) -> Optional[dict[str, Any]]:
        """Find best matching UIA element and return its normalized (cx, cy) coordinates."""
        res = self.list_elements(query=query, control_type=control_type, max_items=15)
        if not res.get("ok") or not res.get("elements"):
            return None
        q = query.strip().lower()
        exact = next((e for e in res["elements"] if e["name"].lower() == q), None)
        return exact or res["elements"][0]
