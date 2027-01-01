"""Real-time 16 kHz microphone capture and 24 kHz PCM audio playback with barge-in flush."""

from __future__ import annotations

import asyncio
import queue
import threading
from typing import Callable, Optional

import numpy as np

INPUT_SAMPLE_RATE = 16000
OUTPUT_SAMPLE_RATE = 24000
INPUT_CHUNK_SAMPLES = 1600  # 100 ms frames at 16 kHz


class AudioIO:
    """Bidirectional PCM audio engine for Gemini Live API."""

    def __init__(
        self,
        input_device: Optional[int] = None,
        output_device: Optional[int] = None,
        on_mic_level: Optional[Callable[[float], None]] = None,
        on_speaker_level: Optional[Callable[[float], None]] = None,
    ) -> None:
        self.input_device = input_device
        self.output_device = output_device
        self.on_mic_level = on_mic_level
        self.on_speaker_level = on_speaker_level

        self._muted = False
        self._running = False
        self._in_stream = None
        self._out_stream = None
        self._play_queue: queue.Queue[bytes] = queue.Queue(maxsize=256)
        self._play_buf = bytearray()
        self._play_lock = threading.Lock()
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._mic_async_queue: Optional[asyncio.Queue[bytes]] = None

    @property
    def muted(self) -> bool:
        return self._muted

    def set_muted(self, muted: bool) -> None:
        self._muted = muted
        if muted and self.on_mic_level:
            self.on_mic_level(0.0)

    def start(self, loop: asyncio.AbstractEventLoop) -> asyncio.Queue[bytes]:
        """Start audio capture and playback streams; returns async queue of 16 kHz PCM bytes."""
        import sounddevice as sd  # type: ignore

        self._loop = loop
        self._mic_async_queue = asyncio.Queue(maxsize=64)
        self._running = True

        def _in_callback(indata: np.ndarray, frames: int, time_info, status) -> None:
            if not self._running or self._muted:
                return
            pcm = indata.copy().tobytes()
            if self.on_mic_level:
                rms = float(np.sqrt(np.mean(indata.astype(np.float32) ** 2))) / 32768.0
                self.on_mic_level(min(1.0, rms * 6.0))
            if self._loop and self._mic_async_queue:
                def _enqueue() -> None:
                    assert self._mic_async_queue is not None
                    if self._mic_async_queue.full():
                        try:
                            self._mic_async_queue.get_nowait()
                        except asyncio.QueueEmpty:
                            pass
                    try:
                        self._mic_async_queue.put_nowait(pcm)
                    except asyncio.QueueFull:
                        pass

                self._loop.call_soon_threadsafe(_enqueue)

        def _out_callback(outdata: np.ndarray, frames: int, time_info, status) -> None:
            needed_bytes = frames * 2  # int16 mono
            with self._play_lock:
                while len(self._play_buf) < needed_bytes:
                    try:
                        chunk = self._play_queue.get_nowait()
                        self._play_buf.extend(chunk)
                    except queue.Empty:
                        break
                if len(self._play_buf) >= needed_bytes:
                    raw = bytes(self._play_buf[:needed_bytes])
                    del self._play_buf[:needed_bytes]
                else:
                    raw = bytes(self._play_buf) + b"\x00" * (needed_bytes - len(self._play_buf))
                    self._play_buf.clear()

            samples = np.frombuffer(raw, dtype=np.int16)
            outdata[:, 0] = samples
            if self.on_speaker_level:
                rms = float(np.sqrt(np.mean(samples.astype(np.float32) ** 2))) / 32768.0
                self.on_speaker_level(min(1.0, rms * 5.0))

        self._in_stream = sd.InputStream(
            samplerate=INPUT_SAMPLE_RATE,
            channels=1,
            dtype="int16",
            blocksize=INPUT_CHUNK_SAMPLES,
            device=self.input_device,
            callback=_in_callback,
        )
        self._out_stream = sd.OutputStream(
            samplerate=OUTPUT_SAMPLE_RATE,
            channels=1,
            dtype="int16",
            blocksize=1200,  # 50 ms playback buffer for crisp barge-in
            device=self.output_device,
            callback=_out_callback,
        )
        self._in_stream.start()
        self._out_stream.start()
        return self._mic_async_queue

    def enqueue_playback(self, pcm_24k_bytes: bytes) -> None:
        """Queue 24 kHz 16-bit mono PCM audio for playback, skipping tiny zero chunks."""
        if not pcm_24k_bytes:
            return
        if len(pcm_24k_bytes) <= 4 and all(b == 0 for b in pcm_24k_bytes):
            return
        try:
            self._play_queue.put_nowait(pcm_24k_bytes)
        except queue.Full:
            try:
                self._play_queue.get_nowait()
                self._play_queue.put_nowait(pcm_24k_bytes)
            except queue.Empty:
                pass

    def flush_playback(self) -> None:
        """Immediately stop playing buffered audio on user barge-in / interruption."""
        with self._play_lock:
            self._play_buf.clear()
            while True:
                try:
                    self._play_queue.get_nowait()
                except queue.Empty:
                    break
        if self.on_speaker_level:
            self.on_speaker_level(0.0)

    def stop(self) -> None:
        self._running = False
        self.flush_playback()
        for stream in (self._in_stream, self._out_stream):
            if stream is not None:
                try:
                    stream.stop()
                    stream.close()
                except Exception:
                    pass
        self._in_stream = None
        self._out_stream = None
