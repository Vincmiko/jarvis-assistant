"""Automated test suite for J.A.R.V.I.S. Windows Desktop core modules."""

from __future__ import annotations

import asyncio
import base64
import json
import types
from pathlib import Path
from typing import Any

import pytest
import websockets

from jarvis.config import JarvisConfig
from jarvis.lan_bridge import JarvisLanBridge
from jarvis.live_engine import EngineCallbacks, JarvisLiveEngine
from jarvis.memory import JarvisMemory
from jarvis.tool_registry import ToolDispatcher, build_tool_declarations
from jarvis.wake_word import matches_sleep_word, matches_wake_word
from jarvis.windows_control import WindowsController, is_dangerous_command, norm_to_screen


def test_config_persistence(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("JARVIS_CONFIG_DIR", str(tmp_path))
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)

    cfg = JarvisConfig.load()
    assert cfg.model == "gemini-live-1"
    assert cfg.voice == "Fola"
    assert len(cfg.bridge_pin) == 6

    cfg.api_key = "AIzaTestKey123"
    cfg.safe_mode = False
    cfg.save()

    reloaded = JarvisConfig.load()
    assert reloaded.effective_api_key == "AIzaTestKey123"
    assert reloaded.safe_mode is False
    assert reloaded.bridge_pin == cfg.bridge_pin


def test_memory_crud_and_context(tmp_path: Path) -> None:
    mem = JarvisMemory(db_path=tmp_path / "memory.db")
    mem.remember("wifi_pass", "secret123", tags="home")
    mem.remember("favorite_editor", "VS Code", tags="dev")
    mem.log_turn("user", "Buka VS Code dong")
    mem.log_turn("model", "Siap, VS Code sudah dibuka.")

    hits = mem.recall("VS Code")
    assert len(hits) == 1
    assert hits[0]["key"] == "favorite_editor"

    summary = mem.build_context_summary()
    assert "favorite_editor: VS Code" in summary
    assert len(mem.recent_turns()) == 2

    deleted = mem.forget("wifi_pass")
    assert deleted["deleted"] == 1


def test_coordinate_normalization_and_safety() -> None:
    assert norm_to_screen(0, 0, 1920, 1080) == (0, 0)
    assert norm_to_screen(1000, 1000, 1920, 1080) == (1919, 1079)
    assert norm_to_screen(500, 500, 1920, 1080) == (960, 540)
    assert norm_to_screen(-50, 2000, 1000, 1000) == (0, 999)

    assert is_dangerous_command("rm -rf /")
    assert is_dangerous_command("Remove-Item C:\\temp -Recurse -Force")
    assert is_dangerous_command("shutdown /s /t 0")
    assert not is_dangerous_command("Get-Date")
    assert not is_dangerous_command("echo hello jarvis")


def test_controller_safe_mode_and_files(tmp_path: Path) -> None:
    ctrl = WindowsController(safe_mode=True, confirm_callback=None)
    blocked = ctrl.run_command("rm -rf /tmp/fake_dir")
    assert blocked["ok"] is False
    assert blocked.get("blocked") is True

    ok_cmd = ctrl.run_command("echo jarvis_ok")
    assert ok_cmd["ok"] is True
    assert "jarvis_ok" in ok_cmd["stdout"]

    target = tmp_path / "notes" / "hello.txt"
    w = ctrl.file_write(str(target), "Halo Jarvis!")
    assert w["ok"] is True
    r = ctrl.file_read(str(target))
    assert r["ok"] is True
    assert r["content"] == "Halo Jarvis!"
    ls = ctrl.file_list(str(tmp_path / "notes"))
    assert ls["ok"] is True
    assert ls["items"][0]["name"] == "hello.txt"

    # Emergency stop blocks subsequent mutating actions
    ctrl.trigger_emergency_stop()
    stopped = ctrl.file_write(str(target), "should fail")
    assert stopped["ok"] is False
    assert "Emergency stop" in stopped["error"]


def test_tool_declarations_valid() -> None:
    tools = build_tool_declarations()
    assert tools[0] == {"type": "google_search"}
    names = {t["name"] for t in tools if t.get("type") == "function"}
    expected = {
        "capture_screen",
        "mouse_click",
        "keyboard_type",
        "open_app",
        "run_command",
        "android_remote_action",
        "remember_note",
        "go_to_sleep",
    }
    assert expected.issubset(names)


def test_wake_and_sleep_word_detection() -> None:
    assert matches_wake_word("Jarvis") == (True, "")
    assert matches_wake_word("Hey Jarvis buka YouTube") == (True, "buka YouTube")
    assert matches_wake_word("Halo Jarfis tolong cek jam") == (True, "tolong cek jam")
    assert matches_wake_word("Selamat pagi semua") == (False, "")

    assert matches_sleep_word("bye Jarvis")
    assert matches_sleep_word("Oke dadah Jarvis")
    assert matches_sleep_word("Jarvis tidur sekarang")
    assert not matches_sleep_word("Jarvis buka Chrome")


@pytest.mark.asyncio
async def test_lan_bridge_bidirectional_auth_and_rpc() -> None:
    async def mock_pc_executor(tool: str, args: dict[str, Any]) -> dict[str, Any]:
        return {"ok": True, "pc_ran": tool, "args": args}

    peers_seen: list[list[str]] = []
    bridge = JarvisLanBridge(
        host="127.0.0.1",
        port=18765,
        pin="654321",
        local_tool_executor=mock_pc_executor,
        on_peer_change=lambda p: peers_seen.append(list(p)),
    )
    await bridge.start()
    try:
        # 1. Wrong PIN is rejected
        async with websockets.connect("ws://127.0.0.1:18765") as bad_ws:
            await bad_ws.send(json.dumps({"type": "auth", "pin": "000000", "device": "bad"}))
            reply = json.loads(await bad_ws.recv())
            assert reply["type"] == "auth_error"

        # 2. Valid PIN connects & supports bidirectional RPC
        async with websockets.connect("ws://127.0.0.1:18765") as ws:
            await ws.send(json.dumps({"type": "auth", "pin": "654321", "device": "Pixel-9"}))
            auth_ok = json.loads(await ws.recv())
            assert auth_ok["type"] == "auth_ok"
            assert "Pixel-9" in bridge.connected_devices

            # Android -> PC tool request
            await ws.send(
                json.dumps(
                    {
                        "type": "tool_request",
                        "id": "req-1",
                        "tool": "open_app",
                        "args": {"app_name": "chrome"},
                    }
                )
            )
            resp = json.loads(await ws.recv())
            assert resp["type"] == "tool_response"
            assert resp["id"] == "req-1"
            assert resp["result"]["pc_ran"] == "open_app"

            # PC -> Android tool request
            async def android_responder() -> None:
                msg = json.loads(await ws.recv())
                assert msg["type"] == "tool_request"
                assert msg["tool"] == "toggle_flashlight"
                await ws.send(
                    json.dumps(
                        {
                            "type": "tool_response",
                            "id": msg["id"],
                            "result": {"ok": True, "flashlight": True},
                        }
                    )
                )

            responder_task = asyncio.create_task(android_responder())
            android_res = await bridge.call_android_tool("toggle_flashlight", {"on": True})
            await responder_task
            assert android_res == {"ok": True, "flashlight": True}
    finally:
        await bridge.stop()


@pytest.mark.asyncio
async def test_live_engine_event_handling(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("JARVIS_CONFIG_DIR", str(tmp_path))
    cfg = JarvisConfig.load()
    mem = JarvisMemory(db_path=tmp_path / "mem.db")
    ctrl = WindowsController(safe_mode=True)
    dispatcher = ToolDispatcher(controller=ctrl, memory=mem)

    sent_payloads: list[dict[str, Any]] = []

    class FakeSession:
        async def send(self, payload: dict[str, Any]) -> None:
            sent_payloads.append(payload)

    transcripts: list[tuple[str, str, str, bool]] = []
    engine = JarvisLiveEngine(
        config=cfg,
        memory=mem,
        dispatcher=dispatcher,
        callbacks=EngineCallbacks(
            on_transcript=lambda tid, src, txt, fin: transcripts.append((tid, src, txt, fin)),
        ),
    )
    engine._session = FakeSession()

    # Audio append + interruption flush
    pcm_chunk = base64.b64encode(b"\x01\x02\x03\x04\x05\x06").decode("ascii")
    await engine.handle_server_event(
        types.SimpleNamespace(event_type="output.audio.append", data=pcm_chunk)
    )
    assert not engine.audio_io._play_queue.empty()

    await engine.handle_server_event(types.SimpleNamespace(event_type="output.interrupted"))
    assert engine.audio_io._play_queue.empty()

    # Transcript start/delta/stop
    await engine.handle_server_event(
        types.SimpleNamespace(
            event_type="output.transcript.start", transcript_id="t1", source="model"
        )
    )
    await engine.handle_server_event(
        types.SimpleNamespace(
            event_type="output.transcript.delta",
            transcript_id="t1",
            text="Siap bos!",
            transcription_type="final",
        )
    )
    await engine.handle_server_event(
        types.SimpleNamespace(event_type="output.transcript.stop", transcript_id="t1")
    )
    assert any(t[2] == "Siap bos!" and t[3] is True for t in transcripts)

    # Function call -> function_result
    await engine.handle_server_event(
        types.SimpleNamespace(
            event_type="function_call",
            call_id="call-42",
            name="remember_note",
            arguments={"key": "boss", "content": "Suka kopi hitam"},
        )
    )
    await asyncio.sleep(0.05)
    assert any(
        p.get("event_type") == "function_result"
        and p.get("call_id") == "call-42"
        and p.get("is_error") is False
        for p in sent_payloads
    )

    # Reconnection event
    reconnect = await engine.handle_server_event(
        types.SimpleNamespace(event_type="interaction.requires_reconnection")
    )
    assert reconnect is True


def test_v2_tool_declarations_include_uia_ocr_and_batch() -> None:
    tools = build_tool_declarations()
    names = {t["name"] for t in tools if t.get("type") == "function"}
    for expected in ("find_ui_elements", "click_text", "ocr_screen", "batch_actions"):
        assert expected in names


def test_vision_gate_rulers_dedup_and_dirty_crop() -> None:
    from PIL import Image, ImageDraw

    from jarvis.vision_gate import VisionGate, draw_norm_rulers

    base = Image.new("RGB", (640, 360), (15, 25, 45))
    ruled = draw_norm_rulers(base)
    assert ruled.size == (640, 360)
    # Top ruler strip should be visibly drawn (different from uniform base)
    assert ruled.getpixel((64, 4)) != (15, 25, 45)

    gate = VisionGate(heartbeat_s=30.0)
    # 1) First frame -> full
    f1 = gate.process_frame(base, active_window="Chrome")
    assert f1["decision"] == "full"
    assert isinstance(f1["jpeg_bytes"], bytes) and len(f1["jpeg_bytes"]) > 100

    # 2) Identical frame -> skip (0 bytes)
    f2 = gate.process_frame(base, active_window="Chrome")
    assert f2["decision"] == "skip"
    assert f2["jpeg_bytes"] is None

    # 3) Localized small change -> crop (1:1 dirty region)
    changed = base.copy()
    ImageDraw.Draw(changed).rectangle([200, 120, 290, 190], fill=(250, 220, 40))
    f3 = gate.process_frame(changed, active_window="Chrome")
    assert f3["decision"] == "crop"
    assert isinstance(f3["jpeg_bytes"], bytes)
    assert "crop_box_norm" in f3

    # 4) force_full overrides skip
    f4 = gate.process_frame(changed, active_window="Chrome", force_full=True)
    assert f4["decision"] == "full"
    assert gate.stats["full"] == 2
    assert gate.stats["skipped"] == 1
    assert gate.stats["crop"] == 1


def test_human_override_guard_mouse_and_esc() -> None:
    from jarvis.human_override import HumanOverrideError, HumanOverrideGuard

    pos = [100, 100]
    esc = [False]
    guard = HumanOverrideGuard(
        move_threshold_px=48,
        pause_s=1.0,
        enabled=True,
        pos_fn=lambda: (pos[0], pos[1]),
        esc_fn=lambda: esc[0],
    )
    guard.begin_sequence()
    # Small jitter <= 48px is allowed
    pos[0], pos[1] = 115, 110
    guard.check()

    # AI-own ESC press is ignored during grace window
    guard.mark_ai_escape(grace_ms=300)
    esc[0] = True
    guard.check()
    esc[0] = False

    # Physical mouse grab > 48px trips HumanOverrideError
    pos[0], pos[1] = 220, 150
    with pytest.raises(HumanOverrideError, match="HUMAN_OVERRIDE"):
        guard.check()

    # Reset pause and test physical ESC trip
    guard.reset_pause()
    guard.begin_sequence()
    esc[0] = True
    with pytest.raises(HumanOverrideError, match="ESC"):
        guard.check()


def test_batch_actions_and_override_abort() -> None:
    from jarvis.human_override import HumanOverrideGuard

    pos = [100, 100]
    guard = HumanOverrideGuard(
        move_threshold_px=48,
        pos_fn=lambda: (pos[0], pos[1]),
        esc_fn=lambda: False,
    )
    ctrl = WindowsController(safe_mode=True, human_override=guard)

    res = ctrl.batch_actions(
        [
            {"action": "wait", "ms": 20},
            {"action": "wait", "ms": 20},
        ]
    )
    assert res["ok"] is True
    assert res["completed"] == 2

    # Simulate user physically moving mouse before batch starts
    guard.begin_sequence()
    pos[0] = 500
    try:
        guard.check()
    except Exception:
        pass
    aborted = ctrl.batch_actions([{"action": "wait", "ms": 10}])
    assert aborted["ok"] is False
    assert aborted.get("human_override") is True


def test_smart_eou_and_zipformer_normalization() -> None:
    from jarvis.wake_word import estimate_eou_silence_s, normalize_zipformer_text

    sil_inc, mode_inc = estimate_eou_silence_s("jarvis buka")
    sil_cmp, mode_cmp = estimate_eou_silence_s("jarvis buka chrome dong")
    sil_neu, mode_neu = estimate_eou_silence_s("jarvis buka youtube")
    assert mode_inc == "incomplete" and sil_inc > sil_neu > sil_cmp
    assert mode_cmp == "complete"

    assert normalize_zipformer_text("JARVIS BUKA CHROME 你好") == "jarvis buka chrome"


def test_hub_bus_inbox_and_replies() -> None:
    from jarvis.hub_bus import JarvisHubBus

    bus = JarvisHubBus()
    seen_replies: list[dict[str, Any]] = []
    bus.add_reply_listener(seen_replies.append)

    bus.push_command("buka chrome", source="android:Xiaomi")
    items = bus.pop_commands(timeout_s=0.2)
    assert len(items) == 1
    assert items[0]["text"] == "buka chrome"
    assert items[0]["source"] == "android:Xiaomi"

    # Empty pop times out cleanly
    assert bus.pop_commands(timeout_s=0.05) == []

    bus.push_reply("Siap bos, Chrome sudah dibuka!", target="all")
    assert len(seen_replies) == 1
    assert seen_replies[0]["text"] == "Siap bos, Chrome sudah dibuka!"
    seq, recent = bus.recent_replies(after_seq=0)
    assert seq == 1 and len(recent) == 1


@pytest.mark.asyncio
async def test_lan_bridge_android_voice_relay_and_reply() -> None:
    async def mock_pc_executor(tool: str, args: dict[str, Any]) -> dict[str, Any]:
        return {"ok": True}

    received_voice: list[tuple[str, str]] = []
    bridge = JarvisLanBridge(
        host="127.0.0.1",
        port=18766,
        pin="112233",
        local_tool_executor=mock_pc_executor,
        on_android_voice_command=lambda dev, txt: received_voice.append((dev, txt)),
    )
    await bridge.start()
    try:
        async with websockets.connect("ws://127.0.0.1:18766") as ws:
            await ws.send(json.dumps({"type": "auth", "pin": "112233", "device": "Xiaomi-14"}))
            auth = json.loads(await ws.recv())
            assert auth["type"] == "auth_ok"

            await ws.send(json.dumps({"type": "voice_command", "text": "buka spotify di laptop"}))
            ack = json.loads(await ws.recv())
            assert ack["type"] == "voice_ack" and ack["ok"] is True
            assert received_voice == [("Xiaomi-14", "buka spotify di laptop")]

            sent = await bridge.broadcast_reply_to_android("Spotify sudah dibuka bos!")
            assert sent is True
            reply = json.loads(await ws.recv())
            assert reply == {"type": "assistant_reply", "text": "Spotify sudah dibuka bos!"}
    finally:
        await bridge.stop()


@pytest.mark.asyncio
async def test_fastmcp_server_tools(tmp_path: Path) -> None:
    import sys

    desktop_root = str(Path(__file__).resolve().parents[1])
    if desktop_root not in sys.path:
        sys.path.insert(0, desktop_root)
    from jarvis_mcp import build_mcp_server

    from jarvis.hub_bus import JarvisHubBus

    bus = JarvisHubBus()
    mem = JarvisMemory(db_path=tmp_path / "mcp_mem.db")
    ctrl = WindowsController(safe_mode=True)
    android_calls: list[tuple[str, dict[str, Any]]] = []
    android_replies: list[str] = []

    async def mock_android(action: str, params: dict[str, Any]) -> dict[str, Any]:
        android_calls.append((action, params))
        return {"ok": True, "android_ran": action}

    async def mock_reply_push(text: str) -> bool:
        android_replies.append(text)
        return True

    mcp = build_mcp_server(
        controller=ctrl,
        memory=mem,
        hub_bus=bus,
        android_caller=mock_android,
        android_reply_pusher=mock_reply_push,
    )

    tools = await mcp.list_tools()
    tool_names = {t.name for t in tools}
    assert tool_names == {
        "jarvis_wait_inbox",
        "jarvis_reply",
        "jarvis_see",
        "jarvis_find",
        "jarvis_act",
        "jarvis_android",
    }

    # Push command then pull via jarvis_wait_inbox
    bus.push_command("cek baterai hp", source="windows")
    inbox_res = await mcp.call_tool("jarvis_wait_inbox", {"timeout": 2.0})
    inbox_text = inbox_res[0].text if isinstance(inbox_res, list) else str(inbox_res)
    assert "VOICE_CMD [windows]: cek baterai hp" in inbox_text

    # Call jarvis_android
    and_res = await mcp.call_tool("jarvis_android", {"action": "get_device_status", "params_json": "{}"})
    and_text = and_res[0].text if isinstance(and_res, list) else str(and_res)
    assert '"android_ran": "get_device_status"' in and_text
    assert android_calls == [("get_device_status", {})]

    # Call jarvis_act (wait batch)
    act_res = await mcp.call_tool(
        "jarvis_act", {"steps_json": json.dumps([{"action": "wait", "ms": 15}])}
    )
    act_text = act_res[0].text if isinstance(act_res, list) else str(act_res)
    assert '"ok": true' in act_text

    # Call jarvis_reply
    rep_res = await mcp.call_tool(
        "jarvis_reply", {"text": "Baterai HP 85 persen bos.", "target": "all"}
    )
    rep_text = rep_res[0].text if isinstance(rep_res, list) else str(rep_res)
    assert '"delivered_android": true' in rep_text
    assert android_replies == ["Baterai HP 85 persen bos."]

