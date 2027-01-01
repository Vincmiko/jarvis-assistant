"""Local WebSocket LAN Bridge connecting J.A.R.V.I.S. Windows Desktop <-> Android.

Supports:
1) Bidirectional remote device tool RPC (`tool_request` / `tool_response`)
2) Android -> Windows Antigravity MCP voice relay (`voice_command`)
3) Windows -> Android spoken reply push (`assistant_reply`)
"""

from __future__ import annotations

import asyncio
import json
import socket
import uuid
from typing import Any, Awaitable, Callable, Optional

import websockets
from websockets.asyncio.server import ServerConnection


def get_local_ip() -> str:
    """Best-effort LAN IPv4 address for displaying in the HUD pairing card."""
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.connect(("8.8.8.8", 80))
        ip = sock.getsockname()[0]
        sock.close()
        return ip
    except Exception:
        return "127.0.0.1"


class JarvisLanBridge:
    """Authenticated local WebSocket bridge for cross-device control & Antigravity MCP relay."""

    def __init__(
        self,
        host: str,
        port: int,
        pin: str,
        local_tool_executor: Callable[[str, dict[str, Any]], Awaitable[dict[str, Any]]],
        on_peer_change: Optional[Callable[[list[str]], None]] = None,
        on_android_voice_command: Optional[Callable[[str, str], None]] = None,
    ) -> None:
        self.host = host
        self.port = port
        self.pin = pin
        self.local_tool_executor = local_tool_executor
        self.on_peer_change = on_peer_change
        self.on_android_voice_command = on_android_voice_command

        self._server: Any = None
        self._peers: dict[str, ServerConnection] = {}
        self._pending: dict[str, asyncio.Future[dict[str, Any]]] = {}

    @property
    def connected_devices(self) -> list[str]:
        return list(self._peers.keys())

    async def start(self) -> None:
        self._server = await websockets.serve(self._handler, self.host, self.port)

    async def stop(self) -> None:
        for fut in self._pending.values():
            if not fut.done():
                fut.cancel()
        self._pending.clear()
        for ws in list(self._peers.values()):
            try:
                await ws.close()
            except Exception:
                pass
        self._peers.clear()
        if self._server is not None:
            self._server.close()
            await self._server.wait_closed()
            self._server = None

    def _notify_peers(self) -> None:
        if self.on_peer_change:
            self.on_peer_change(self.connected_devices)

    async def _handler(self, ws: ServerConnection) -> None:
        device_name: Optional[str] = None
        try:
            raw_auth = await asyncio.wait_for(ws.recv(), timeout=10.0)
            auth = json.loads(raw_auth)
            if auth.get("type") != "auth" or str(auth.get("pin", "")) != str(self.pin):
                await ws.send(json.dumps({"type": "auth_error", "error": "Invalid PIN"}))
                await ws.close(code=4001, reason="Invalid PIN")
                return

            device_name = str(auth.get("device") or "android").strip()
            self._peers[device_name] = ws
            await ws.send(
                json.dumps(
                    {
                        "type": "auth_ok",
                        "server": "jarvis-windows",
                        "device": device_name,
                    }
                )
            )
            self._notify_peers()

            async for raw in ws:
                msg = json.loads(raw)
                msg_type = msg.get("type")

                if msg_type == "tool_request":
                    req_id = str(msg.get("id") or uuid.uuid4().hex)
                    tool_name = str(msg.get("tool") or "")
                    args = msg.get("args") or {}
                    try:
                        result = await self.local_tool_executor(tool_name, args)
                    except Exception as exc:
                        result = {"ok": False, "error": str(exc)}
                    await ws.send(
                        json.dumps(
                            {
                                "type": "tool_response",
                                "id": req_id,
                                "result": result,
                            }
                        )
                    )
                elif msg_type == "tool_response":
                    req_id = str(msg.get("id") or "")
                    fut = self._pending.pop(req_id, None)
                    if fut and not fut.done():
                        fut.set_result(msg.get("result") or {"ok": True})
                elif msg_type == "voice_command":
                    # Android in Antigravity MCP Mode forwards user's spoken text to Windows HubBus
                    text = str(msg.get("text") or "").strip()
                    if text and self.on_android_voice_command:
                        self.on_android_voice_command(device_name or "android", text)
                    await ws.send(json.dumps({"type": "voice_ack", "ok": True}))
                elif msg_type == "ping":
                    await ws.send(json.dumps({"type": "pong"}))
        except Exception:
            pass
        finally:
            if device_name and self._peers.get(device_name) is ws:
                del self._peers[device_name]
                self._notify_peers()

    async def broadcast_reply_to_android(self, text: str) -> bool:
        """Push an Antigravity MCP spoken reply to all connected Android peers."""
        if not self._peers or not text.strip():
            return False
        payload = json.dumps({"type": "assistant_reply", "text": text.strip()}, ensure_ascii=False)
        sent = False
        for ws in list(self._peers.values()):
            try:
                await ws.send(payload)
                sent = True
            except Exception:
                pass
        return sent

    async def call_android_tool(
        self,
        tool: str,
        args: dict[str, Any],
        timeout: float = 15.0,
    ) -> dict[str, Any]:
        """Forward a tool call to the first connected Android peer."""
        if not self._peers:
            return {
                "ok": False,
                "error": "No Android device connected to the Jarvis LAN Bridge.",
            }
        _, ws = next(iter(self._peers.items()))
        req_id = uuid.uuid4().hex
        loop = asyncio.get_running_loop()
        fut: asyncio.Future[dict[str, Any]] = loop.create_future()
        self._pending[req_id] = fut
        try:
            await ws.send(
                json.dumps(
                    {
                        "type": "tool_request",
                        "id": req_id,
                        "tool": tool,
                        "args": args,
                    }
                )
            )
            return await asyncio.wait_for(fut, timeout=timeout)
        except asyncio.TimeoutError:
            self._pending.pop(req_id, None)
            return {"ok": False, "error": f"Android device timed out on '{tool}'."}
        except Exception as exc:
            self._pending.pop(req_id, None)
            return {"ok": False, "error": f"Bridge call failed: {exc}"}
