"""Official Standard MCP Server for J.A.R.V.I.S. (Antigravity Quota Mode — 0 API Key).

Exposes 6 compact MCP tools over Streamable HTTP (http://127.0.0.1:18795/mcp) or stdio:
  - jarvis_wait_inbox : Wait in RAM for voice/text commands from Windows HUD or Android LAN Bridge
  - jarvis_reply      : Push spoken reply back to Windows TTS/HUD and/or Android Siri Overlay/TTS
  - jarvis_see        : VisionGate-deduped screen capture with 0-1000 rulers + native UIA summary
  - jarvis_find       : Fast Windows IUIAutomation + offline WinRT OCR element lookup
  - jarvis_act        : Execute single or batched Windows actions (with HumanOverrideGuard + overlay)
  - jarvis_android    : Forward actions to the user's connected Android phone via LAN Bridge
"""

from __future__ import annotations

import argparse
import asyncio
import json
import threading
from typing import Any, Awaitable, Callable, Optional

from jarvis.config import JarvisConfig
from jarvis.hub_bus import HUB_BUS, JarvisHubBus
from jarvis.memory import JarvisMemory
from jarvis.windows_control import WindowsController


def build_mcp_server(
    *,
    controller: Optional[WindowsController] = None,
    memory: Optional[JarvisMemory] = None,
    hub_bus: Optional[JarvisHubBus] = None,
    android_caller: Optional[Callable[[str, dict[str, Any]], Awaitable[dict[str, Any]]]] = None,
    android_reply_pusher: Optional[Callable[[str], Awaitable[bool]]] = None,
    host: str = "127.0.0.1",
    port: int = 18795,
) -> Any:
    """Construct a standard FastMCP server instance wired to Jarvis controllers and HubBus."""
    from mcp.server.fastmcp import FastMCP
    from mcp.types import ImageContent, TextContent
    from starlette.requests import Request
    from starlette.responses import JSONResponse

    ctrl = controller or WindowsController(safe_mode=True)
    mem = memory or JarvisMemory()
    bus = hub_bus or HUB_BUS

    mcp = FastMCP(
        "jarvis",
        host=host,
        port=port,
        instructions=(
            "J.A.R.V.I.S. Personal Assistant MCP Server (Windows + Android).\n"
            "Voice Loop Protocol:\n"
            "1. Call `jarvis_wait_inbox(timeout=55)`. If it returns `IDLE`, call it again silently.\n"
            "2. When `VOICE_CMD` arrives (from `windows` or `android`), execute the user's request:\n"
            "   - Use `jarvis_find` (UIA/OCR) or `jarvis_see` (0-1000 rulers + VisionGate) to inspect the Windows screen.\n"
            "   - Combine multi-step Windows actions in one `jarvis_act` batch call.\n"
            "   - Use `jarvis_android` to control the connected Android phone.\n"
            "3. Send a crisp, natural spoken reply via `jarvis_reply(text=..., target=...)` in the user's language, "
            "then return to `jarvis_wait_inbox`.\n"
            "4. If `HUMAN_OVERRIDE` occurs, stop automating immediately, notify via `jarvis_reply`, and wait in inbox.\n"
            "5. Only exit the loop if `STOP` is received."
        ),
    )

    @mcp.custom_route("/hub/health", methods=["GET"])
    async def _hub_health(request: Request) -> JSONResponse:
        return JSONResponse({"ok": True, "server": "jarvis-mcp", "port": port})

    @mcp.custom_route("/hub/inbox", methods=["POST"])
    async def _hub_push_inbox(request: Request) -> JSONResponse:
        body = await request.json()
        seq = bus.push_command(
            str(body.get("text") or ""),
            source=str(body.get("source") or "windows"),
            kind=str(body.get("type") or "cmd"),
            meta=body.get("meta") if isinstance(body.get("meta"), dict) else {},
        )
        return JSONResponse({"ok": True, "seq": seq})

    @mcp.custom_route("/hub/replies", methods=["GET"])
    async def _hub_get_replies(request: Request) -> JSONResponse:
        after = int(request.query_params.get("after", "0") or "0")
        seq, items = bus.recent_replies(after_seq=after)
        return JSONResponse({"ok": True, "seq": seq, "items": items})

    @mcp.tool()
    async def jarvis_wait_inbox(timeout: float = 55.0) -> str:
        """Block in RAM waiting for the next voice/text command from Windows HUD or Android."""
        clamped = max(1.0, min(58.0, float(timeout)))
        items = await asyncio.to_thread(bus.pop_commands, clamped)
        if not items:
            return "IDLE"
        lines = []
        for item in items:
            kind = str(item.get("type") or "cmd").upper()
            src = str(item.get("source") or "windows")
            txt = str(item.get("text") or "")
            if kind == "STOP":
                return "STOP"
            lines.append(f"VOICE_CMD [{src}]: {txt}")
        return "\n".join(lines)

    @mcp.tool()
    async def jarvis_reply(text: str, target: str = "all") -> str:
        """Send Jarvis's brief spoken reply back to Windows TTS/HUD and/or Android Siri Overlay/TTS."""
        cleaned = (text or "").strip()
        if not cleaned:
            return json.dumps({"ok": False, "error": "Empty reply text."})
        bus.push_reply(cleaned, target=target)
        mem.log_turn("model", cleaned, device=target)
        android_sent = False
        if target in ("all", "android") and android_reply_pusher is not None:
            try:
                android_sent = await android_reply_pusher(cleaned)
            except Exception:
                android_sent = False
        return json.dumps({"ok": True, "delivered_android": android_sent, "chars": len(cleaned)})

    @mcp.tool()
    async def jarvis_see(force_full: bool = False, include_uia: bool = True) -> list[Any]:
        """Inspect Windows screen using VisionGate (dedup + dirty-crop + 0-1000 rulers) and optional UIA."""
        shot = await asyncio.to_thread(
            ctrl.capture_screen_b64, 1280, 70, True, bool(force_full), True
        )
        summary: dict[str, Any] = {k: v for k, v in shot.items() if k != "jpeg_b64"}
        if include_uia:
            uia = await asyncio.to_thread(ctrl.find_ui_elements, "", "")
            if uia.get("ok"):
                summary["uia_elements"] = (uia.get("elements") or [])[:35]

        content: list[Any] = [
            TextContent(type="text", text=json.dumps(summary, ensure_ascii=False))
        ]
        if shot.get("ok") and shot.get("jpeg_b64"):
            content.append(
                ImageContent(type="image", data=shot["jpeg_b64"], mimeType="image/jpeg")
            )
        return content

    @mcp.tool()
    async def jarvis_find(
        query: str = "", control_type: str = "", use_ocr: bool = False
    ) -> str:
        """Find Windows UI elements via native IUIAutomation and/or offline WinRT OCR (0-1000 coords)."""
        out: dict[str, Any] = {}
        uia = await asyncio.to_thread(ctrl.find_ui_elements, query, control_type)
        out["uia"] = uia
        if use_ocr or not (uia.get("ok") and uia.get("elements")):
            ocr = await asyncio.to_thread(ctrl.ocr_screen, query)
            out["ocr"] = ocr
        return json.dumps(out, ensure_ascii=False)

    @mcp.tool()
    async def jarvis_act(steps_json: str) -> str:
        """Execute single or batched Windows actions protected by HumanOverrideGuard & highlight overlay.

        steps_json: JSON array of steps (or single step object), e.g.:
          [{"action":"open_app","app_name":"chrome"},{"action":"wait","ms":800},{"action":"click_text","text":"Search"}]
        Supported actions: open_app, open_url, focus_window, click, click_text, move, drag,
        scroll, type, press, hotkey, wait, run_command, media_control, remember_note, recall_notes.
        """
        try:
            parsed = json.loads(steps_json) if isinstance(steps_json, str) else steps_json
        except json.JSONDecodeError as exc:
            return json.dumps({"ok": False, "error": f"Invalid JSON: {exc}"})

        if isinstance(parsed, dict):
            parsed = [parsed]
        if not isinstance(parsed, list):
            return json.dumps({"ok": False, "error": "steps_json must be a JSON list or object."})

        # Handle special non-GUI utility steps cleanly alongside GUI batch_actions
        if len(parsed) == 1:
            act = str(parsed[0].get("action") or "").lower()
            if act == "run_command":
                res = await asyncio.to_thread(
                    ctrl.run_command,
                    str(parsed[0].get("command", "")),
                    str(parsed[0].get("shell", "powershell")),
                )
                return json.dumps(res, ensure_ascii=False)
            if act == "media_control":
                res = await asyncio.to_thread(ctrl.media_control, str(parsed[0].get("value", "play_pause")))
                return json.dumps(res, ensure_ascii=False)
            if act == "remember_note":
                res = await asyncio.to_thread(
                    mem.remember,
                    str(parsed[0].get("key", "")),
                    str(parsed[0].get("content", "")),
                    str(parsed[0].get("tags", "")),
                )
                return json.dumps(res, ensure_ascii=False)
            if act == "recall_notes":
                notes = await asyncio.to_thread(mem.recall, str(parsed[0].get("query", "")))
                return json.dumps({"ok": True, "notes": notes}, ensure_ascii=False)

        res = await asyncio.to_thread(ctrl.batch_actions, parsed)
        return json.dumps(res, ensure_ascii=False)

    @mcp.tool()
    async def jarvis_android(action: str, params_json: str = "{}") -> str:
        """Control the user's connected Android phone over the Jarvis LAN Bridge."""
        if android_caller is None:
            return json.dumps(
                {
                    "ok": False,
                    "error": "Android LAN Bridge is not attached (launch J.A.R.V.I.S. Desktop HUD to link Android).",
                }
            )
        try:
            params = json.loads(params_json) if params_json.strip() else {}
        except json.JSONDecodeError:
            params = {}
        res = await android_caller(action, params)
        return json.dumps(res, ensure_ascii=False)

    return mcp


def start_embedded_mcp_thread(
    *,
    controller: WindowsController,
    memory: JarvisMemory,
    hub_bus: JarvisHubBus,
    android_caller: Callable[[str, dict[str, Any]], Awaitable[dict[str, Any]]],
    android_reply_pusher: Callable[[str], Awaitable[bool]],
    host: str = "127.0.0.1",
    port: int = 18795,
) -> Optional[threading.Thread]:
    """Start Streamable HTTP FastMCP server inside a background daemon thread of the HUD."""
    try:
        mcp = build_mcp_server(
            controller=controller,
            memory=memory,
            hub_bus=hub_bus,
            android_caller=android_caller,
            android_reply_pusher=android_reply_pusher,
            host=host,
            port=port,
        )
    except Exception:
        return None

    def _serve() -> None:
        try:
            mcp.run(transport="streamable-http")
        except Exception:
            pass

    t = threading.Thread(target=_serve, name="JarvisMCPHttpServer", daemon=True)
    t.start()
    return t


def main() -> int:
    parser = argparse.ArgumentParser(description="J.A.R.V.I.S. Standard MCP Server")
    parser.add_argument("--http", action="store_true", help="Run as Streamable HTTP MCP server")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=18795)
    args = parser.parse_args()

    cfg = JarvisConfig.load()
    ctrl = WindowsController(safe_mode=cfg.safe_mode)
    mem = JarvisMemory()
    mcp = build_mcp_server(controller=ctrl, memory=mem, host=args.host, port=args.port)

    if args.http:
        mcp.run(transport="streamable-http")
    else:
        mcp.run(transport="stdio")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
