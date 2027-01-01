"""Offline Silero VAD + Sherpa-ONNX Streaming Zipformer (with Smart EOU & 250ms pre-roll)
plus Wake/Sleep Word detector and lightweight Windows TTS for Antigravity MCP Mode.

Automatically uses local `sherpa-onnx` + `silero_vad.onnx` when installed (0 API key, 0 cloud STT,
instant ~250ms Smart EOU), falling back seamlessly to `SpeechRecognition` if models aren't downloaded yet.
"""

from __future__ import annotations

import os
import re
import subprocess
import threading
import time
from collections import deque
from pathlib import Path
from typing import Callable, Optional, Tuple

import numpy as np

SAMPLE_RATE = 16000
BLOCK_SAMPLES = 512  # 32 ms frames (exact native Silero VAD window size!)

DEFAULT_MODELS_DIR = Path(__file__).resolve().parents[1] / "models"
DEFAULT_VAD_PATH = DEFAULT_MODELS_DIR / "vad" / "silero_vad.onnx"
DEFAULT_STT_DIR = (
    DEFAULT_MODELS_DIR
    / "stt"
    / "sherpa-onnx-streaming-zipformer-ar_en_id_ja_ru_th_vi_zh-2025-02-10"
)

WAKE_PATTERNS = [
    re.compile(r"\b(hey\s+|hai\s+|halo\s+|ok\s+|oke\s+)?jarv[ie]s\b", re.IGNORECASE),
    re.compile(r"\b(hey\s+|hai\s+|halo\s+)?jarf[ie]s\b", re.IGNORECASE),
    re.compile(r"\bjarvish\b", re.IGNORECASE),
    re.compile(r"\bjarpis\b", re.IGNORECASE),
]

SLEEP_PATTERNS = [
    re.compile(r"\b(bye|dadah|dada|goodbye|selamat tinggal)\s+jarv[ie]s\b", re.IGNORECASE),
    re.compile(r"\bjarv[ie]s\s+(bye|tidur|sleep|off|matikan|istirahat|stop)\b", re.IGNORECASE),
    re.compile(r"\b(bye|dadah)\s+jarf[ie]s\b", re.IGNORECASE),
    re.compile(r"\b(makasih|terima kasih|udah|cukup)\s+jarv[ie]s\b", re.IGNORECASE),
]

# Smart End-of-Utterance (Indonesian + English) inspired by Asadive Silero VAD
_INCOMPLETE_TAILS = (
    "buka", "cari", "klik", "ketik", "kirim", "tolong", "coba", "terus", "lalu",
    "dan", "atau", "tapi", "yang", "di", "ke", "dari", "untuk", "buat", "sama",
    "eh", "emm", "anu", "open", "and", "then", "or", "but", "the", "to", "for", "with",
)
_COMPLETE_TAILS = (
    "dong", "ya", "deh", "aja", "sekarang", "langsung", "yaudah", "makasih",
    "please", "now", "thanks", "thank you", "jarvis",
)


def estimate_eou_silence_s(
    partial_text: str, *, fast_s: float = 0.30, neutral_s: float = 0.58, slow_s: float = 0.95
) -> Tuple[float, str]:
    """Return adaptive silence window (seconds) so complete commands fire fast (~300ms)."""
    s = " ".join(str(partial_text or "").strip().lower().strip(".,!?…").split())
    if not s:
        return neutral_s, "neutral"
    for ph in _INCOMPLETE_TAILS:
        if s == ph or s.endswith(" " + ph):
            return slow_s, "incomplete"
    for ph in _COMPLETE_TAILS:
        if s == ph or s.endswith(" " + ph):
            return fast_s, "complete"
    return neutral_s, "neutral"


def normalize_zipformer_text(raw: str) -> str:
    """Clean ALL-CAPS multilingual Zipformer output and strip non-Latin hallucinated noise."""
    s = re.sub(
        r"[\u0400-\u04FF\u0600-\u06FF\u0E00-\u0E7F\u3040-\u30FF\u4E00-\u9FFF\uAC00-\uD7AF]+",
        " ",
        str(raw or ""),
    )
    s = re.sub(r"\s+", " ", s).strip()
    if not s:
        return ""
    alpha = [c for c in s if c.isalpha()]
    if alpha and sum(1 for c in alpha if c.isupper()) / len(alpha) > 0.7:
        s = s.lower()
    return s


def matches_wake_word(text: str) -> tuple[bool, str]:
    """Return (matched, trailing_command) if text contains the wake word 'Jarvis'."""
    cleaned = (text or "").strip()
    if not cleaned:
        return False, ""
    for pat in WAKE_PATTERNS:
        m = pat.search(cleaned)
        if m:
            trailing = cleaned[m.end() :].strip(" ,.!?:;-")
            return True, trailing
    return False, ""


def matches_sleep_word(text: str) -> bool:
    """Return True if text contains a sleep command like 'bye Jarvis'."""
    cleaned = (text or "").strip()
    if not cleaned:
        return False
    return any(pat.search(cleaned) for pat in SLEEP_PATTERNS)


def play_chime(rising: bool = True, output_device: Optional[int] = None) -> None:
    """Play a brief futuristic wake (rising) or sleep (falling) chime via sounddevice."""
    try:
        import sounddevice as sd  # type: ignore

        sr = 24000
        freqs = (587.33, 880.0) if rising else (659.25, 440.0)
        parts = []
        for f in freqs:
            t = np.linspace(0, 0.085, int(sr * 0.085), endpoint=False)
            env = np.linspace(1.0, 0.05, len(t))
            tone = (np.sin(2 * np.pi * f * t) * env * 0.22).astype(np.float32)
            parts.append(tone)
        sd.play(np.concatenate(parts), sr, device=output_device, blocking=False)
    except Exception:
        pass


def speak_windows_tts(text: str) -> None:
    """Speak text aloud on Windows using built-in SAPI SpeechSynthesizer (0 API key, async)."""
    cleaned = (text or "").strip()
    if not cleaned or os.name != "nt":
        return

    def _run() -> None:
        safe = cleaned.replace("'", "''")[:500]
        ps = (
            "Add-Type -AssemblyName System.Speech; "
            "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
            "$s.Rate = 1; "
            f"$s.Speak('{safe}');"
        )
        try:
            flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            subprocess.run(
                ["powershell", "-NoProfile", "-Command", ps],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=flags,
                timeout=30,
            )
        except Exception:
            pass

    threading.Thread(target=_run, daemon=True).start()


def _find_sherpa_stt_files(model_dir: Path) -> Optional[tuple[str, str, str, str]]:
    if not model_dir.is_dir():
        return None
    tokens = model_dir / "tokens.txt"
    if not tokens.is_file():
        return None
    enc = next(iter(sorted(model_dir.glob("encoder*.int8.onnx"))), None) or next(
        iter(sorted(model_dir.glob("encoder*.onnx"))), None
    )
    dec = next(iter(sorted(model_dir.glob("decoder*.int8.onnx"))), None) or next(
        iter(sorted(model_dir.glob("decoder*.onnx"))), None
    )
    joi = next(iter(sorted(model_dir.glob("joiner*.int8.onnx"))), None) or next(
        iter(sorted(model_dir.glob("joiner*.onnx"))), None
    )
    if not (enc and dec and joi):
        return None
    return str(enc), str(dec), str(joi), str(tokens)


class WakeWordListener:
    """Hands-free voice listener supporting:
    1) Offline Silero VAD + Sherpa-ONNX Streaming Zipformer (0 API key, Smart EOU, 250ms pre-roll)
    2) Automatic fallback to sounddevice energy VAD + SpeechRecognition when models aren't present.

    Can operate either in:
      - `require_wake_word=True` (Standby mode: triggers on "Jarvis" + trailing command)
      - `require_wake_word=False` (Direct hands-free command mode for Antigravity MCP inbox)
    """

    def __init__(
        self,
        on_wake: Callable[[str], None],
        on_level: Optional[Callable[[float], None]] = None,
        on_status: Optional[Callable[[str], None]] = None,
        on_partial: Optional[Callable[[str], None]] = None,
        input_device: Optional[int] = None,
        language: str = "id-ID",
        energy_threshold: float = 0.018,
        require_wake_word: bool = True,
        continuous: bool = False,
        vad_model_path: Optional[Path] = None,
        stt_model_dir: Optional[Path] = None,
    ) -> None:
        self.on_wake = on_wake
        self.on_level = on_level
        self.on_status = on_status
        self.on_partial = on_partial
        self.input_device = input_device
        self.language = language
        self.energy_threshold = energy_threshold
        self.require_wake_word = require_wake_word
        self.continuous = continuous
        self.vad_model_path = vad_model_path or DEFAULT_VAD_PATH
        self.stt_model_dir = stt_model_dir or DEFAULT_STT_DIR

        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None

    @property
    def is_running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def has_offline_sherpa(self) -> bool:
        try:
            import sherpa_onnx  # noqa: F401
        except Exception:
            return False
        return self.vad_model_path.is_file() and _find_sherpa_stt_files(self.stt_model_dir) is not None

    def start(self) -> None:
        if self.is_running:
            return
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._run_loop, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=2.0)
        self._thread = None
        if self.on_level:
            self.on_level(0.0)

    def _recognize_fallback_pcm(self, pcm_bytes: bytes) -> str:
        import speech_recognition as sr  # type: ignore

        recognizer = sr.Recognizer()
        audio_data = sr.AudioData(pcm_bytes, SAMPLE_RATE, 2)
        try:
            return str(recognizer.recognize_google(audio_data, language=self.language))
        except Exception:
            return ""

    def _handle_final_text(self, text: str) -> bool:
        """Process recognized phrase; return True if listener should exit after trigger."""
        cleaned = text.strip()
        if not cleaned:
            return False
        if self.require_wake_word:
            matched, trailing = matches_wake_word(cleaned)
            if not matched:
                return False
            self.on_wake(trailing)
            return not self.continuous
        self.on_wake(cleaned)
        return not self.continuous

    def _run_loop(self) -> None:
        if self.has_offline_sherpa():
            self._run_sherpa_offline_loop()
        else:
            self._run_energy_fallback_loop()

    def _run_sherpa_offline_loop(self) -> None:
        """100% offline Silero VAD + Sherpa-ONNX Streaming Zipformer loop with 250ms pre-roll + Smart EOU."""
        try:
            import sherpa_onnx  # type: ignore
            import sounddevice as sd  # type: ignore
        except Exception:
            self._run_energy_fallback_loop()
            return

        stt_files = _find_sherpa_stt_files(self.stt_model_dir)
        if not stt_files:
            self._run_energy_fallback_loop()
            return
        enc, dec, joi, tok = stt_files

        try:
            vad_cfg = sherpa_onnx.VadModelConfig()
            vad_cfg.silero_vad.model = str(self.vad_model_path)
            vad_cfg.silero_vad.threshold = 0.48
            vad_cfg.silero_vad.min_silence_duration = 0.25
            vad_cfg.silero_vad.min_speech_duration = 0.18
            vad_cfg.silero_vad.window_size = BLOCK_SAMPLES
            vad_cfg.sample_rate = SAMPLE_RATE
            vad_cfg.num_threads = 1
            vad = sherpa_onnx.VoiceActivityDetector(vad_cfg, buffer_size_in_seconds=20)

            recognizer = sherpa_onnx.OnlineRecognizer.from_transducer(
                tokens=tok,
                encoder=enc,
                decoder=dec,
                joiner=joi,
                num_threads=3,
                sample_rate=SAMPLE_RATE,
                feature_dim=80,
                decoding_method="greedy_search",
            )
        except Exception as exc:
            if self.on_status:
                self.on_status(f"Sherpa init failed ({exc}), using fallback")
            self._run_energy_fallback_loop()
            return

        if self.on_status:
            label = (
                'Standby (Offline Silero+Sherpa) • Bilang "Jarvis"'
                if self.require_wake_word
                else "Hands-Free Offline Silero+Sherpa Ready"
            )
            self.on_status(label)

        preroll: deque[np.ndarray] = deque(maxlen=8)  # 8 * 32ms = 256ms pre-roll
        stream = None
        in_speech = False
        silence_s = 0.0
        last_partial = ""
        tail_pad = np.zeros(int(SAMPLE_RATE * 0.14), dtype=np.float32)

        try:
            with sd.InputStream(
                samplerate=SAMPLE_RATE,
                channels=1,
                dtype="int16",
                blocksize=BLOCK_SAMPLES,
                device=self.input_device,
            ) as mic:
                while not self._stop_event.is_set():
                    data, _ = mic.read(BLOCK_SAMPLES)
                    f32 = (data[:, 0].astype(np.float32)) * (1.0 / 32768.0)
                    rms = float(np.sqrt(np.mean(f32 * f32)))
                    if self.on_level:
                        self.on_level(min(1.0, rms * 5.0))

                    vad.accept_waveform(f32)
                    speaking_now = vad.is_speech_detected()

                    if speaking_now:
                        silence_s = 0.0
                        if not in_speech:
                            in_speech = True
                            stream = recognizer.create_stream()
                            last_partial = ""
                            for prev in preroll:
                                stream.accept_waveform(SAMPLE_RATE, prev)
                            preroll.clear()
                        if stream is not None:
                            stream.accept_waveform(SAMPLE_RATE, f32)
                            while recognizer.is_ready(stream):
                                recognizer.decode_stream(stream)
                            partial = normalize_zipformer_text(recognizer.get_result(stream))
                            if partial and partial != last_partial:
                                last_partial = partial
                                if self.on_partial:
                                    self.on_partial(partial)
                    else:
                        if not in_speech:
                            preroll.append(f32.copy())
                        else:
                            silence_s += BLOCK_SAMPLES / float(SAMPLE_RATE)
                            if stream is not None:
                                stream.accept_waveform(SAMPLE_RATE, f32)
                                while recognizer.is_ready(stream):
                                    recognizer.decode_stream(stream)
                            target_sil, _ = estimate_eou_silence_s(last_partial)
                            if silence_s >= target_sil:
                                final_text = last_partial
                                if stream is not None:
                                    stream.accept_waveform(SAMPLE_RATE, tail_pad)
                                    stream.input_finished()
                                    while recognizer.is_ready(stream):
                                        recognizer.decode_stream(stream)
                                    final_text = normalize_zipformer_text(recognizer.get_result(stream)) or last_partial
                                stream = None
                                in_speech = False
                                silence_s = 0.0
                                last_partial = ""
                                vad.reset()
                                if self._handle_final_text(final_text):
                                    self._stop_event.set()
                                    return
        except Exception as exc:
            if self.on_status and not self._stop_event.is_set():
                self.on_status(f"Offline voice error: {exc}")
        finally:
            if self.on_level:
                self.on_level(0.0)

    def _run_energy_fallback_loop(self) -> None:
        try:
            import sounddevice as sd  # type: ignore
        except Exception as exc:
            if self.on_status:
                self.on_status(f"Wake listener unavailable: {exc}")
            return

        if self.on_status:
            self.on_status(
                'Standby • Bilang "Jarvis" untuk mengaktifkan'
                if self.require_wake_word
                else "Hands-Free Standby (MCP Mode)"
            )

        block = 1600  # 100ms
        preroll: deque[bytes] = deque(maxlen=3)  # 300ms pre-roll
        speech_frames: list[bytes] = []
        in_speech = False
        silence_blocks = 0
        max_blocks = 45

        try:
            with sd.InputStream(
                samplerate=SAMPLE_RATE,
                channels=1,
                dtype="int16",
                blocksize=block,
                device=self.input_device,
            ) as stream:
                while not self._stop_event.is_set():
                    data, _ = stream.read(block)
                    raw = data.copy().tobytes()
                    rms = float(np.sqrt(np.mean(data.astype(np.float32) ** 2))) / 32768.0
                    if self.on_level:
                        self.on_level(min(1.0, rms * 5.0))

                    if rms >= self.energy_threshold:
                        if not in_speech:
                            in_speech = True
                            speech_frames.extend(preroll)
                            preroll.clear()
                        silence_blocks = 0
                        speech_frames.append(raw)
                    elif in_speech:
                        speech_frames.append(raw)
                        silence_blocks += 1
                    else:
                        preroll.append(raw)

                    if in_speech and (silence_blocks >= 6 or len(speech_frames) >= max_blocks):
                        pcm = b"".join(speech_frames)
                        speech_frames.clear()
                        in_speech = False
                        silence_blocks = 0

                        if len(pcm) >= SAMPLE_RATE * 2 * 0.3:
                            text = self._recognize_fallback_pcm(pcm)
                            if self._handle_final_text(text):
                                self._stop_event.set()
                                return
        except Exception as exc:
            if self.on_status and not self._stop_event.is_set():
                self.on_status(f"Wake listener error: {exc}")
        finally:
            if self.on_level:
                self.on_level(0.0)
