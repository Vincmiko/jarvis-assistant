"""Gemini Live tool declarations and safe dispatcher for J.A.R.V.I.S. Desktop."""

from __future__ import annotations

import asyncio
import json
from typing import Any, Awaitable, Callable, Optional

from .memory import JarvisMemory
from .windows_control import WindowsController


def build_tool_declarations() -> list[dict[str, Any]]:
    """Return Live Interactions tool declarations (Google Search + full Windows/Android control)."""
    return [
        {"type": "google_search"},
        {
            "type": "function",
            "name": "capture_screen",
            "description": (
                "Capture the current Windows desktop screen with 0-1000 coordinate rulers (deduplicated via VisionGate) "
                "and stream it into live vision so you can read exact 0-1000 coordinates."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "reason": {"type": "string", "description": "Brief reason for inspecting the screen."},
                    "force_full": {"type": "boolean", "description": "Force full-screen frame even if unchanged."},
                },
            },
        },
        {
            "type": "function",
            "name": "find_ui_elements",
            "description": "Fast native Windows IUIAutomation scan returning interactive controls (buttons, inputs, tabs) with exact 0-1000 cx/cy coordinates (faster and cheaper than screenshots).",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Optional text filter (e.g. 'Search', 'Send')."},
                    "control_type": {"type": "string", "description": "Optional UIA type (Button, Edit, TabItem, Hyperlink)."},
                },
            },
        },
        {
            "type": "function",
            "name": "click_text",
            "description": "Find a button, link, or label by visible text (using native Windows UIA + offline WinRT OCR fallback) and click it immediately.",
            "parameters": {
                "type": "object",
                "properties": {
                    "text": {"type": "string", "description": "Visible text or button label to click."},
                    "button": {"type": "string", "enum": ["left", "right", "middle"]},
                    "clicks": {"type": "integer"},
                },
                "required": ["text"],
            },
        },
        {
            "type": "function",
            "name": "ocr_screen",
            "description": "Offline Windows 11 WinRT OCR (~60ms) returning visible screen text lines and 0-1000 coordinates (great for Canvas, games, videos, and images).",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Optional text substring to filter OCR results."},
                },
            },
        },
        {
            "type": "function",
            "name": "batch_actions",
            "description": (
                "Execute multiple desktop steps in a SINGLE tool call (saves tokens & runs smoothly without pauses). "
                "Pass steps_json as a JSON array of objects, e.g. "
                "'[{\"action\":\"open_app\",\"app_name\":\"chrome\"},{\"action\":\"wait\",\"ms\":900},{\"action\":\"hotkey\",\"keys\":[\"ctrl\",\"l\"]},{\"action\":\"type\",\"text\":\"youtube.com\",\"press_enter\":true}]'. "
                "Supported actions: open_app, open_url, focus_window, click, click_text, move, drag, scroll, type, press, hotkey, wait."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "steps_json": {"type": "string", "description": "JSON array of action step objects."}
                },
                "required": ["steps_json"],
            },
        },
        {
            "type": "function",
            "name": "mouse_move",
            "description": "Move the Windows mouse cursor to normalized screen coordinates (x: 0-1000 left-to-right, y: 0-1000 top-to-bottom).",
            "parameters": {
                "type": "object",
                "properties": {
                    "x": {"type": "number", "description": "Horizontal coordinate 0..1000"},
                    "y": {"type": "number", "description": "Vertical coordinate 0..1000"},
                },
                "required": ["x", "y"],
            },
        },
        {
            "type": "function",
            "name": "mouse_click",
            "description": "Click the Windows mouse at optional normalized coordinates (x: 0-1000, y: 0-1000). Always capture_screen first if you need to locate a UI element.",
            "parameters": {
                "type": "object",
                "properties": {
                    "x": {"type": "number", "description": "Horizontal coordinate 0..1000"},
                    "y": {"type": "number", "description": "Vertical coordinate 0..1000"},
                    "button": {
                        "type": "string",
                        "enum": ["left", "right", "middle"],
                        "description": "Mouse button (default left).",
                    },
                    "clicks": {
                        "type": "integer",
                        "description": "Number of clicks (1 for single, 2 for double click).",
                    },
                },
            },
        },
        {
            "type": "function",
            "name": "mouse_drag",
            "description": "Drag the mouse from (x1, y1) to (x2, y2) in normalized 0..1000 screen coordinates.",
            "parameters": {
                "type": "object",
                "properties": {
                    "x1": {"type": "number"},
                    "y1": {"type": "number"},
                    "x2": {"type": "number"},
                    "y2": {"type": "number"},
                },
                "required": ["x1", "y1", "x2", "y2"],
            },
        },
        {
            "type": "function",
            "name": "mouse_scroll",
            "description": "Scroll the mouse wheel vertically (positive = scroll up, negative = scroll down).",
            "parameters": {
                "type": "object",
                "properties": {
                    "amount": {"type": "integer", "description": "Scroll delta, e.g. -500 down or 500 up"},
                    "x": {"type": "number", "description": "Optional x coordinate 0..1000"},
                    "y": {"type": "number", "description": "Optional y coordinate 0..1000"},
                },
                "required": ["amount"],
            },
        },
        {
            "type": "function",
            "name": "keyboard_type",
            "description": "Type text into the currently focused window (supports Unicode/Indonesian text).",
            "parameters": {
                "type": "object",
                "properties": {
                    "text": {"type": "string", "description": "Text to type."},
                    "press_enter": {
                        "type": "boolean",
                        "description": "Whether to press Enter right after typing.",
                    },
                },
                "required": ["text"],
            },
        },
        {
            "type": "function",
            "name": "keyboard_press",
            "description": "Press a single keyboard key such as enter, escape, tab, backspace, space, up, down, left, right, win, f5.",
            "parameters": {
                "type": "object",
                "properties": {
                    "key": {"type": "string"},
                    "presses": {"type": "integer"},
                },
                "required": ["key"],
            },
        },
        {
            "type": "function",
            "name": "keyboard_hotkey",
            "description": "Press a keyboard shortcut combination like ['ctrl', 'c'], ['alt', 'tab'], ['win', 'd'], ['ctrl', 'shift', 't'].",
            "parameters": {
                "type": "object",
                "properties": {
                    "keys": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "List of keys to press simultaneously.",
                    }
                },
                "required": ["keys"],
            },
        },
        {
            "type": "function",
            "name": "open_app",
            "description": "Launch a Windows application (e.g. chrome, edge, notepad, vscode, spotify, discord, whatsapp, calculator, explorer, terminal, settings, word, excel).",
            "parameters": {
                "type": "object",
                "properties": {
                    "app_name": {"type": "string", "description": "App name or executable."},
                    "args": {"type": "string", "description": "Optional arguments."},
                },
                "required": ["app_name"],
            },
        },
        {
            "type": "function",
            "name": "open_url",
            "description": "Open a website URL in the user's default browser.",
            "parameters": {
                "type": "object",
                "properties": {"url": {"type": "string"}},
                "required": ["url"],
            },
        },
        {
            "type": "function",
            "name": "list_windows",
            "description": "List currently open Windows application window titles and the active window.",
            "parameters": {"type": "object", "properties": {}},
        },
        {
            "type": "function",
            "name": "focus_window",
            "description": "Bring an open Windows application window to the foreground by partial title match.",
            "parameters": {
                "type": "object",
                "properties": {"title_query": {"type": "string"}},
                "required": ["title_query"],
            },
        },
        {
            "type": "function",
            "name": "run_command",
            "description": "Execute a PowerShell or CMD command on Windows and return stdout/stderr.",
            "parameters": {
                "type": "object",
                "properties": {
                    "command": {"type": "string"},
                    "shell": {"type": "string", "enum": ["powershell", "cmd"]},
                },
                "required": ["command"],
            },
        },
        {
            "type": "function",
            "name": "media_control",
            "description": "Control Windows media playback or system volume.",
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "enum": ["play_pause", "next", "prev", "volume_up", "volume_down", "mute"],
                    }
                },
                "required": ["action"],
            },
        },
        {
            "type": "function",
            "name": "clipboard_get",
            "description": "Read the current text from the Windows clipboard.",
            "parameters": {"type": "object", "properties": {}},
        },
        {
            "type": "function",
            "name": "clipboard_set",
            "description": "Copy text to the Windows clipboard.",
            "parameters": {
                "type": "object",
                "properties": {"text": {"type": "string"}},
                "required": ["text"],
            },
        },
        {
            "type": "function",
            "name": "get_system_info",
            "description": "Get Windows CPU usage, RAM usage, battery status, OS info, and local time.",
            "parameters": {"type": "object", "properties": {}},
        },
        {
            "type": "function",
            "name": "file_list",
            "description": "List files and folders in a directory (supports ~ for home directory).",
            "parameters": {
                "type": "object",
                "properties": {"directory": {"type": "string"}},
            },
        },
        {
            "type": "function",
            "name": "file_read",
            "description": "Read a text file from disk.",
            "parameters": {
                "type": "object",
                "properties": {"file_path": {"type": "string"}},
                "required": ["file_path"],
            },
        },
        {
            "type": "function",
            "name": "file_write",
            "description": "Create, overwrite, or append to a text file on disk.",
            "parameters": {
                "type": "object",
                "properties": {
                    "file_path": {"type": "string"},
                    "content": {"type": "string"},
                    "append": {"type": "boolean"},
                },
                "required": ["file_path", "content"],
            },
        },
        {
            "type": "function",
            "name": "remember_note",
            "description": "Save a persistent memory note or user preference so Jarvis remembers it in future sessions.",
            "parameters": {
                "type": "object",
                "properties": {
                    "key": {"type": "string"},
                    "content": {"type": "string"},
                    "tags": {"type": "string"},
                },
                "required": ["key", "content"],
            },
        },
        {
            "type": "function",
            "name": "recall_notes",
            "description": "Search saved Jarvis memory notes.",
            "parameters": {
                "type": "object",
                "properties": {"query": {"type": "string"}},
            },
        },
        {
            "type": "function",
            "name": "android_remote_action",
            "description": (
                "Send a control command to the user's connected Android phone over the Jarvis LAN Bridge. "
                "Supported actions: open_app, open_url, tap, click_text, type_text, swipe, press_global_action, "
                "get_screen_ui_tree, set_alarm, set_timer, adjust_volume, toggle_flashlight, get_device_status."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "description": "Android tool name to invoke."},
                    "params_json": {
                        "type": "string",
                        "description": "JSON-encoded parameters object for the Android tool, e.g. '{\"app_name\": \"WhatsApp\"}'.",
                    },
                },
                "required": ["action"],
            },
        },
        {
            "type": "function",
            "name": "go_to_sleep",
            "description": (
                "Disconnect the active Gemini Live voice session and return J.A.R.V.I.S. to low-power "
                "Wake Word Standby mode until the user calls 'Jarvis' again. Call this when the user "
                "says 'bye Jarvis', 'dadah Jarvis', 'tidur', 'sleep', or asks to turn off."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "reason": {"type": "string", "description": "Optional farewell note."}
                },
            },
        },
    ]


class ToolDispatcher:
    """Executes Jarvis tool calls asynchronously without blocking the audio event loop."""

    def __init__(
        self,
        controller: WindowsController,
        memory: JarvisMemory,
        send_video_frame: Optional[Callable[[str], Awaitable[None]]] = None,
        android_bridge_caller: Optional[
            Callable[[str, dict[str, Any]], Awaitable[dict[str, Any]]]
        ] = None,
        on_tool_event: Optional[Callable[[str, dict[str, Any], dict[str, Any]], None]] = None,
        on_sleep_requested: Optional[Callable[[], None]] = None,
    ) -> None:
        self.controller = controller
        self.memory = memory
        self.send_video_frame = send_video_frame
        self.android_bridge_caller = android_bridge_caller
        self.on_tool_event = on_tool_event
        self.on_sleep_requested = on_sleep_requested

    async def execute(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        args = arguments or {}
        result: dict[str, Any]

        try:
            if name == "capture_screen":
                shot = await asyncio.to_thread(
                    self.controller.capture_screen_b64,
                    1280,
                    70,
                    True,
                    bool(args.get("force_full", False)),
                    True,
                )
                if shot.get("ok") and shot.get("jpeg_b64") and self.send_video_frame:
                    await self.send_video_frame(shot["jpeg_b64"])
                    result = {k: v for k, v in shot.items() if k != "jpeg_b64"}
                    result["message"] = shot.get("note", "Screen frame captured and sent to vision stream.")
                else:
                    result = {k: v for k, v in shot.items() if k != "jpeg_b64"}
            elif name == "find_ui_elements":
                result = await asyncio.to_thread(
                    self.controller.find_ui_elements,
                    args.get("query", ""),
                    args.get("control_type", ""),
                )
            elif name == "click_text":
                result = await asyncio.to_thread(
                    self.controller.click_text,
                    args["text"],
                    args.get("button", "left"),
                    int(args.get("clicks", 1)),
                )
            elif name == "ocr_screen":
                result = await asyncio.to_thread(
                    self.controller.ocr_screen,
                    args.get("query", ""),
                )
            elif name == "batch_actions":
                raw_steps = args.get("steps_json") or args.get("steps") or "[]"
                if isinstance(raw_steps, str):
                    parsed_steps = json.loads(raw_steps)
                elif isinstance(raw_steps, list):
                    parsed_steps = raw_steps
                else:
                    parsed_steps = []
                result = await asyncio.to_thread(self.controller.batch_actions, parsed_steps)
            elif name == "mouse_move":
                result = await asyncio.to_thread(
                    self.controller.mouse_move, args["x"], args["y"]
                )
            elif name == "mouse_click":
                result = await asyncio.to_thread(
                    self.controller.mouse_click,
                    args.get("x"),
                    args.get("y"),
                    args.get("button", "left"),
                    args.get("clicks", 1),
                )
            elif name == "mouse_drag":
                result = await asyncio.to_thread(
                    self.controller.mouse_drag,
                    args["x1"],
                    args["y1"],
                    args["x2"],
                    args["y2"],
                )
            elif name == "mouse_scroll":
                result = await asyncio.to_thread(
                    self.controller.mouse_scroll,
                    args["amount"],
                    args.get("x"),
                    args.get("y"),
                )
            elif name == "keyboard_type":
                result = await asyncio.to_thread(
                    self.controller.keyboard_type,
                    args["text"],
                    bool(args.get("press_enter", False)),
                )
            elif name == "keyboard_press":
                result = await asyncio.to_thread(
                    self.controller.keyboard_press,
                    args["key"],
                    int(args.get("presses", 1)),
                )
            elif name == "keyboard_hotkey":
                result = await asyncio.to_thread(
                    self.controller.keyboard_hotkey, list(args.get("keys") or [])
                )
            elif name == "open_app":
                result = await asyncio.to_thread(
                    self.controller.open_app, args["app_name"], args.get("args", "")
                )
            elif name == "open_url":
                result = await asyncio.to_thread(self.controller.open_url, args["url"])
            elif name == "list_windows":
                result = await asyncio.to_thread(self.controller.list_windows)
            elif name == "focus_window":
                result = await asyncio.to_thread(
                    self.controller.focus_window, args["title_query"]
                )
            elif name == "run_command":
                result = await asyncio.to_thread(
                    self.controller.run_command,
                    args["command"],
                    args.get("shell", "powershell"),
                )
            elif name == "media_control":
                result = await asyncio.to_thread(
                    self.controller.media_control, args["action"]
                )
            elif name == "clipboard_get":
                result = await asyncio.to_thread(self.controller.clipboard_get)
            elif name == "clipboard_set":
                result = await asyncio.to_thread(
                    self.controller.clipboard_set, args["text"]
                )
            elif name == "get_system_info":
                result = await asyncio.to_thread(self.controller.get_system_info)
            elif name == "file_list":
                result = await asyncio.to_thread(
                    self.controller.file_list, args.get("directory", "~")
                )
            elif name == "file_read":
                result = await asyncio.to_thread(self.controller.file_read, args["file_path"])
            elif name == "file_write":
                result = await asyncio.to_thread(
                    self.controller.file_write,
                    args["file_path"],
                    args["content"],
                    bool(args.get("append", False)),
                )
            elif name == "remember_note":
                result = await asyncio.to_thread(
                    self.memory.remember,
                    args["key"],
                    args["content"],
                    args.get("tags", ""),
                )
            elif name == "recall_notes":
                notes = await asyncio.to_thread(self.memory.recall, args.get("query", ""))
                result = {"ok": True, "notes": notes}
            elif name == "android_remote_action":
                if not self.android_bridge_caller:
                    result = {"ok": False, "error": "LAN Bridge is not enabled."}
                else:
                    params_raw = args.get("params_json", "{}")
                    try:
                        parsed_params = (
                            json.loads(params_raw)
                            if isinstance(params_raw, str) and params_raw.strip()
                            else (params_raw if isinstance(params_raw, dict) else {})
                        )
                    except json.JSONDecodeError:
                        parsed_params = {}
                    result = await self.android_bridge_caller(args["action"], parsed_params)
            elif name == "go_to_sleep":
                if self.on_sleep_requested:
                    self.on_sleep_requested()
                result = {"ok": True, "status": "going_to_sleep"}
            else:
                result = {"ok": False, "error": f"Unknown tool: {name}"}
        except Exception as exc:
            result = {"ok": False, "error": f"Tool '{name}' raised error: {exc}"}

        if self.on_tool_event:
            self.on_tool_event(name, args, result)
        return result
