"""Real-time Gemini Live Interactions (`gemini-live-1`, `v1beta`) engine for J.A.R.V.I.S. Desktop."""

from __future__ import annotations

import asyncio
import base64
import contextlib
import json
from dataclasses import dataclass
from typing import Any, Callable, Optional

from google import genai

from .audio_io import AudioIO
from .config import JarvisConfig
from .memory import JarvisMemory
from .tool_registry import ToolDispatcher, build_tool_declarations
from .wake_word import matches_sleep_word, play_chime


@dataclass
class EngineCallbacks:
    on_status: Callable[[str, str], None] = lambda state, detail: None
    on_transcript: Callable[[str, str, str, bool], None] = (
        lambda transcript_id, source, text, is_final: None
    )
    on_tool_log: Callable[[str, dict[str, Any], dict[str, Any]], None] = (
        lambda name, args, result: None
    )
    on_error: Callable[[str], None] = lambda message: None
    on_mic_level: Callable[[float], None] = lambda level: None
    on_speaker_level: Callable[[float], None] = lambda level: None
    on_slept: Callable[[], None] = lambda: None


class JarvisLiveEngine:
    """Manages bidirectional Gemini Live Interactions WebSocket, audio I/O, vision, and tools."""

    def __init__(
        self,
        config: JarvisConfig,
        memory: JarvisMemory,
        dispatcher: ToolDispatcher,
        callbacks: Optional[EngineCallbacks] = None,
    ) -> None:
        self.config = config
        self.memory = memory
        self.dispatcher = dispatcher
        self.callbacks = callbacks or EngineCallbacks()

        self.audio_io = AudioIO(
            input_device=config.input_device,
            output_device=config.output_device,
            on_mic_level=self.callbacks.on_mic_level,
            on_speaker_level=self.callbacks.on_speaker_level,
        )

        self._stop_event = asyncio.Event()
        self._running = False
        self._session: Any = None
        self._interaction_id: Optional[str] = None
        self._send_lock = asyncio.Lock()
        self._vision_enabled = config.auto_screen_vision
        self._transcript_sources: dict[str, str] = {}
        self._transcript_buffers: dict[str, str] = {}
        self._bg_tasks: set[asyncio.Task[Any]] = set()
        self._sleep_pending = False

        # Wire the screen capture tool and sleep tool callbacks
        self.dispatcher.send_video_frame = self.send_video_frame
        self.dispatcher.on_sleep_requested = self.request_sleep

    @property
    def is_running(self) -> bool:
        return self._running

    @property
    def vision_enabled(self) -> bool:
        return self._vision_enabled

    def set_vision_enabled(self, enabled: bool) -> None:
        self._vision_enabled = enabled

    def set_muted(self, muted: bool) -> None:
        self.audio_io.set_muted(muted)

    def request_sleep(self, delay_s: float = 2.2) -> None:
        """Schedule a graceful sleep after Jarvis finishes speaking its brief goodbye."""
        if self._sleep_pending or not self._running:
            return
        self._sleep_pending = True
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return

        async def _delayed_sleep() -> None:
            await asyncio.sleep(delay_s)
            play_chime(rising=False, output_device=self.config.output_device)
            await self.stop()
            self.callbacks.on_slept()

        task = loop.create_task(_delayed_sleep())
        self._bg_tasks.add(task)
        task.add_done_callback(self._bg_tasks.discard)

    def _build_system_instruction(self) -> str:
        base = self.config.system_instruction.strip()
        notes = self.memory.build_context_summary(max_notes=10)
        if notes:
            return f"{base}\n\n{notes}"
        return base

    async def _safe_send(self, payload: dict[str, Any]) -> None:
        if self._session is None:
            return
        async with self._send_lock:
            if self._session is not None:
                await self._session.send(payload)

    async def send_video_frame(self, jpeg_b64: str) -> None:
        """Send a JPEG frame (from screen capture) into the Gemini Live session."""
        await self._safe_send(
            {
                "event_type": "input.video.append",
                "data": jpeg_b64,
                "mime_type": "image/jpeg",
            }
        )

    async def send_text_barge_in(self, text: str) -> None:
        """Send an immediate text message that interrupts current Jarvis speech if needed."""
        cleaned = text.strip()
        if not cleaned or self._session is None:
            return
        self.audio_io.flush_playback()
        await self._safe_send(
            {
                "event_type": "input",
                "content": [{"type": "text", "text": cleaned}],
                "mode": "immediate",
            }
        )
        self.callbacks.on_transcript(f"text-{id(cleaned)}", "user", cleaned, True)
        self.memory.log_turn("user", cleaned, device="windows")

    async def stop(self) -> None:
        """Gracefully terminate the active Live Interactions session and audio streams."""
        self._stop_event.set()
        self._running = False
        self._sleep_pending = False
        session = self._session
        self._session = None
        if session is not None:
            try:
                await session.complete()
            except Exception:
                try:
                    await session.detach()
                except Exception:
                    pass
        current = asyncio.current_task()
        for task in list(self._bg_tasks):
            if task is not current:
                task.cancel()
        self._bg_tasks.clear()
        self.audio_io.stop()
        self.callbacks.on_status("offline", "Disconnected")

    async def run(self, initial_prompt: str = "") -> None:
        """Connect to Gemini Live Interactions (`gemini-live-1`, `v1beta`) and run until stopped."""
        api_key = self.config.effective_api_key
        if not api_key:
            self.callbacks.on_error(
                "Gemini API Key belum diisi. Buka Settings lalu masukkan API key dari Google AI Studio."
            )
            self.callbacks.on_status("offline", "Missing API Key")
            return

        self._stop_event.clear()
        self._sleep_pending = False
        self._running = True
        self.callbacks.on_status("connecting", "Creating Gemini Live session...")

        client = genai.Client(api_key=api_key, http_options={"api_version": "v1beta"})

        try:
            interaction = await asyncio.to_thread(
                client.interactions.create,
                model=self.config.model or "gemini-live-1",
                store=False,
                system_instruction=self._build_system_instruction(),
                tools=build_tool_declarations(),
                generation_config={
                    "thinking_level": (self.config.thinking_level or "minimal").lower(),
                    "speech_config": [
                        {
                            "voice": self.config.voice or "Fola",
                            "language": self.config.language or "id-ID",
                        }
                    ],
                },
                api_version="v1beta",
            )
            self._interaction_id = interaction.id
        except Exception as exc:
            self._running = False
            self.callbacks.on_error(f"Gagal membuat sesi Gemini Live: {exc}")
            self.callbacks.on_status("error", "Connection failed")
            return

        loop = asyncio.get_running_loop()
        try:
            mic_queue = self.audio_io.start(loop)
        except Exception as exc:
            self._running = False
            self.callbacks.on_error(f"Gagal membuka mikrofon/speaker: {exc}")
            self.callbacks.on_status("error", "Audio device error")
            return

        pending_initial = initial_prompt.strip()
        try:
            while not self._stop_event.is_set():
                reconnect_requested = False
                self.callbacks.on_status("connecting", f"Connecting ({self.config.model})...")
                async with client.aio.interactions.connect(
                    self._interaction_id, api_version="v1beta"
                ) as session:
                    self._session = session
                    self.callbacks.on_status("online", 'Online • Bilang "Bye Jarvis" untuk tidur')

                    if pending_initial:
                        await self.send_text_barge_in(pending_initial)
                        pending_initial = ""

                    mic_task = asyncio.create_task(self._mic_sender_loop(mic_queue))
                    vision_task = asyncio.create_task(self._vision_sender_loop())
                    try:
                        async for event in session.receive():
                            if self._stop_event.is_set():
                                break
                            needs_reconnect = await self.handle_server_event(event)
                            if needs_reconnect:
                                reconnect_requested = True
                                with contextlib.suppress(Exception):
                                    await session.detach()
                                break
                    finally:
                        mic_task.cancel()
                        vision_task.cancel()
                        with contextlib.suppress(asyncio.CancelledError):
                            await mic_task
                        with contextlib.suppress(asyncio.CancelledError):
                            await vision_task
                        self._session = None

                if not reconnect_requested:
                    break
                self.callbacks.on_status("connecting", "Reconnecting to live session...")
                await asyncio.sleep(0.5)
        except asyncio.CancelledError:
            pass
        except Exception as exc:
            if not self._stop_event.is_set():
                self.callbacks.on_error(f"Koneksi Gemini Live terputus: {exc}")
                self.callbacks.on_status("error", "Disconnected with error")
        finally:
            self._running = False
            self.audio_io.stop()
            if not self._stop_event.is_set():
                self.callbacks.on_status("offline", "Session ended")

    async def _mic_sender_loop(self, mic_queue: asyncio.Queue[bytes]) -> None:
        while not self._stop_event.is_set():
            pcm = await mic_queue.get()
            if self._session is None or self.audio_io.muted:
                continue
            b64 = base64.b64encode(pcm).decode("ascii")
            await self._safe_send({"event_type": "input.audio.append", "data": b64})

    async def _vision_sender_loop(self) -> None:
        while not self._stop_event.is_set():
            interval = max(1.0, 1.0 / max(0.1, float(self.config.screen_vision_fps)))
            await asyncio.sleep(interval)
            if not self._vision_enabled or self._session is None:
                continue
            shot = await asyncio.to_thread(
                self.dispatcher.controller.capture_screen_b64, 960, 60
            )
            if shot.get("ok") and shot.get("jpeg_b64"):
                await self.send_video_frame(shot["jpeg_b64"])

    async def handle_server_event(self, event: Any) -> bool:
        """Process one Live Interactions server event. Returns True if reconnection is required."""
        ev_type = getattr(event, "event_type", None) or (
            event.get("event_type") if isinstance(event, dict) else None
        )

        if ev_type == "output.audio.append":
            data_b64 = getattr(event, "data", None) or (
                event.get("data") if isinstance(event, dict) else None
            )
            if data_b64:
                self.audio_io.enqueue_playback(base64.b64decode(data_b64))
            return False

        if ev_type == "output.interrupted":
            self.audio_io.flush_playback()
            self.callbacks.on_status("online", "Listening...")
            return False

        if ev_type == "output.transcript.start":
            tid = str(getattr(event, "transcript_id", None) or "")
            source = str(getattr(event, "source", None) or "model")
            if tid:
                self._transcript_sources[tid] = source
                self._transcript_buffers[tid] = ""
            return False

        if ev_type == "output.transcript.delta":
            tid = str(getattr(event, "transcript_id", None) or "")
            delta_text = getattr(event, "text", None) or ""
            ttype = getattr(event, "transcription_type", None) or "interim"
            source = self._transcript_sources.get(tid, "model")
            if delta_text:
                if ttype == "final":
                    self._transcript_buffers[tid] = delta_text
                else:
                    self._transcript_buffers[tid] = self._transcript_buffers.get(tid, "") + delta_text
                self.callbacks.on_transcript(
                    tid, source, self._transcript_buffers[tid], ttype == "final"
                )
            return False

        if ev_type == "output.transcript.stop":
            tid = str(getattr(event, "transcript_id", None) or "")
            source = self._transcript_sources.pop(tid, "model")
            final_text = self._transcript_buffers.pop(tid, "").strip()
            if final_text:
                self.callbacks.on_transcript(tid, source, final_text, True)
                self.memory.log_turn(source, final_text, device="windows")
                if source == "user" and matches_sleep_word(final_text):
                    self.request_sleep(delay_s=2.5)
            return False

        if ev_type == "function_call":
            call_id = str(getattr(event, "call_id", None) or "")
            name = str(getattr(event, "name", None) or "")
            arguments = getattr(event, "arguments", None) or {}
            if isinstance(arguments, str):
                try:
                    arguments = json.loads(arguments)
                except json.JSONDecodeError:
                    arguments = {}
            task = asyncio.create_task(self._execute_and_reply_tool(call_id, name, arguments))
            self._bg_tasks.add(task)
            task.add_done_callback(self._bg_tasks.discard)
            return False

        if ev_type == "interaction.status_update":
            status = getattr(event, "status", None)
            if status == "in_progress":
                self.callbacks.on_status("speaking", "J.A.R.V.I.S. active...")
            elif status == "requires_action":
                self.callbacks.on_status("acting", "Executing system control...")
            elif status == "idle":
                self.callbacks.on_status("online", "Listening • Live Audio Ready")
            return False

        if ev_type == "interaction.requires_reconnection":
            return True

        if ev_type == "error":
            err_obj = getattr(event, "error", None)
            msg = getattr(err_obj, "message", None) or str(err_obj or "Unknown Live API error")
            self.callbacks.on_error(f"Gemini Live Error: {msg}")
            return False

        return False

    async def _execute_and_reply_tool(
        self, call_id: str, name: str, arguments: dict[str, Any]
    ) -> None:
        self.callbacks.on_status("acting", f"Running {name}...")
        result = await self.dispatcher.execute(name, arguments)
        is_error = not bool(result.get("ok", True))
        await self._safe_send(
            {
                "event_type": "function_result",
                "call_id": call_id,
                "name": name,
                "is_error": is_error,
                "result": result,
            }
        )
        self.callbacks.on_status("online", "Listening • Live Audio Ready")
