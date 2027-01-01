"""Optional 1-click downloader for offline Silero VAD + 8-language Sherpa-ONNX Streaming STT
(supports Indonesian 'id', English 'en', etc. — 100% CPU offline, 0 API key)."""

from __future__ import annotations

import sys
import urllib.request
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent / "models"
VAD_DIR = BASE_DIR / "vad"
STT_DIR = BASE_DIR / "stt" / "sherpa-onnx-streaming-zipformer-ar_en_id_ja_ru_th_vi_zh-2025-02-10"

DOWNLOADS = [
    (
        "https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/silero_vad.onnx",
        VAD_DIR / "silero_vad.onnx",
    ),
    (
        "https://huggingface.co/csukuangfj/sherpa-onnx-streaming-zipformer-ar_en_id_ja_ru_th_vi_zh-2025-02-10/resolve/main/tokens.txt",
        STT_DIR / "tokens.txt",
    ),
    (
        "https://huggingface.co/csukuangfj/sherpa-onnx-streaming-zipformer-ar_en_id_ja_ru_th_vi_zh-2025-02-10/resolve/main/joiner-epoch-75-avg-11-chunk-16-left-128.int8.onnx",
        STT_DIR / "joiner-epoch-75-avg-11-chunk-16-left-128.int8.onnx",
    ),
    (
        "https://huggingface.co/csukuangfj/sherpa-onnx-streaming-zipformer-ar_en_id_ja_ru_th_vi_zh-2025-02-10/resolve/main/decoder-epoch-75-avg-11-chunk-16-left-128.onnx",
        STT_DIR / "decoder-epoch-75-avg-11-chunk-16-left-128.onnx",
    ),
    (
        "https://huggingface.co/csukuangfj/sherpa-onnx-streaming-zipformer-ar_en_id_ja_ru_th_vi_zh-2025-02-10/resolve/main/encoder-epoch-75-avg-11-chunk-16-left-128.int8.onnx",
        STT_DIR / "encoder-epoch-75-avg-11-chunk-16-left-128.int8.onnx",
    ),
]


def _download(url: str, dest: Path) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.is_file() and dest.stat().st_size > 1024:
        print(f"[SKIP] Already exists: {dest.name}")
        return
    print(f"[GET]  {dest.name} ...")

    def _progress(block_num: int, block_size: int, total_size: int) -> None:
        if total_size > 0:
            pct = min(100, int(block_num * block_size * 100 / total_size))
            mb = (block_num * block_size) / (1024 * 1024)
            tot_mb = total_size / (1024 * 1024)
            sys.stdout.write(f"\r       {pct:3d}% ({mb:.1f} / {tot_mb:.1f} MB)")
            sys.stdout.flush()

    urllib.request.urlretrieve(url, dest, reporthook=_progress)
    print(f"\n[OK]   Saved -> {dest}")


def main() -> int:
    print("=== J.A.R.V.I.S. Offline Voice Model Downloader (Silero VAD + 8-Lang Indonesian STT) ===")
    for url, dest in DOWNLOADS:
        _download(url, dest)
    print("\nSelesai! J.A.R.V.I.S. Windows sekarang otomatis memakai Silero VAD + Sherpa-ONNX 100% offline.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
