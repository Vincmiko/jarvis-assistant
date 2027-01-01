"""Persistent Windows 10/11 native WinRT OCR worker (~60ms offline, zero extra pip deps)."""

from __future__ import annotations

import json
import os
import subprocess
import tempfile
import threading
from pathlib import Path
from typing import Any, Optional

from PIL import Image

_PS_OCR_WORKER = r"""
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$asTaskGeneric = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
    $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1'
})[0]
function Await($WinRtTask, $ResultType) {
    $asTask = $asTaskGeneric.MakeGenericMethod($ResultType)
    $netTask = $asTask.Invoke($null, @($WinRtTask))
    $netTask.Wait(-1) | Out-Null
    $netTask.Result
}
$null = [Windows.Storage.Streams.InMemoryRandomAccessStream, Windows.Storage.Streams, ContentType=WindowsRuntime]
$null = [Windows.Graphics.Imaging.BitmapDecoder, Windows.Graphics.Imaging, ContentType=WindowsRuntime]
$null = [Windows.Graphics.Imaging.SoftwareBitmap, Windows.Graphics.Imaging, ContentType=WindowsRuntime]
$null = [Windows.Media.Ocr.OcrEngine, Windows.Foundation, ContentType=WindowsRuntime]
$null = [Windows.Media.Ocr.OcrResult, Windows.Foundation, ContentType=WindowsRuntime]

$engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages()
if ($null -eq $engine) {
    [Console]::Out.WriteLine('{"error":"no_ocr_engine"}')
    [Console]::Out.Flush()
    exit 1
}
[Console]::Out.WriteLine('{"ready":true}')
[Console]::Out.Flush()

while ($true) {
    $line = [Console]::In.ReadLine()
    if ($null -eq $line) { break }
    $path = $line.Trim()
    if ($path -eq '__QUIT__') { break }
    if (-not $path -or -not (Test-Path -LiteralPath $path)) {
        [Console]::Out.WriteLine('{"ok":false,"items":[]}')
        [Console]::Out.Flush()
        continue
    }
    try {
        $bytes = [System.IO.File]::ReadAllBytes($path)
        $ms = New-Object System.IO.MemoryStream (,$bytes)
        try {
            $stream = [System.IO.WindowsRuntimeStreamExtensions]::AsRandomAccessStream($ms)
            try {
                $decoder = Await ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
                $bmp = Await ($decoder.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
                try {
                    $res = Await ($engine.RecognizeAsync($bmp)) ([Windows.Media.Ocr.OcrResult])
                    $items = New-Object System.Collections.Generic.List[object]
                    foreach ($ln in $res.Lines) {
                        $words = @($ln.Words)
                        if ($words.Count -eq 0) { continue }
                        $minX = 999999.0; $minY = 999999.0; $maxX = 0.0; $maxY = 0.0
                        foreach ($w in $words) {
                            $r = $w.BoundingRect
                            if ($r.X -lt $minX) { $minX = $r.X }
                            if ($r.Y -lt $minY) { $minY = $r.Y }
                            if (($r.X + $r.Width) -gt $maxX) { $maxX = $r.X + $r.Width }
                            if (($r.Y + $r.Height) -gt $maxY) { $maxY = $r.Y + $r.Height }
                        }
                        $l = [int][Math]::Round($minX)
                        $t = [int][Math]::Round($minY)
                        $ri = [int][Math]::Round($maxX)
                        $b = [int][Math]::Round($maxY)
                        $cleanText = ([string]$ln.Text -replace '[\x00-\x1F]', ' ').Trim()
                        if (-not $cleanText) { continue }
                        $items.Add(@{
                            text = $cleanText
                            rect = @($l, $t, $ri, $b)
                            center = @([int](($l + $ri) / 2), [int](($t + $b) / 2))
                        })
                    }
                    $json = (@{ ok = $true; items = $items } | ConvertTo-Json -Compress -Depth 5)
                    [Console]::Out.WriteLine($json)
                    [Console]::Out.Flush()
                } finally { if ($bmp) { $bmp.Dispose() } }
            } finally { if ($stream) { $stream.Dispose() } }
        } finally { if ($ms) { $ms.Dispose() } }
    } catch {
        $err = (@{ ok = $false; error = $_.Exception.Message; items = @() } | ConvertTo-Json -Compress)
        [Console]::Out.WriteLine($err)
        [Console]::Out.Flush()
    }
}
"""


class WinRtOcrEngine:
    """Thread-safe resident Windows WinRT OCR worker returning normalized 0..1000 text boxes."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._proc: Optional[subprocess.Popen[str]] = None
        self._ready = False

    def _ensure_started(self) -> bool:
        if os.name != "nt":
            return False
        if self._proc is not None and self._proc.poll() is None and self._ready:
            return True
        self.close()
        try:
            flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            self._proc = subprocess.Popen(
                ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", _PS_OCR_WORKER],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                text=True,
                encoding="utf-8",
                creationflags=flags,
            )
            assert self._proc.stdout is not None
            first = self._proc.stdout.readline().strip()
            data = json.loads(first) if first else {}
            self._ready = bool(data.get("ready"))
            return self._ready
        except Exception:
            self.close()
            return False

    def recognize_image(self, img: Image.Image, query: str = "") -> dict[str, Any]:
        """Run offline WinRT OCR on a PIL image and normalize centers to 0..1000."""
        if os.name != "nt":
            return {"ok": False, "error": "WinRT OCR is only available on Windows.", "items": []}

        w, h = img.size
        with self._lock:
            if not self._ensure_started():
                return {"ok": False, "error": "Windows WinRT OCR engine unavailable.", "items": []}

            tmp_path = Path(tempfile.gettempdir()) / "jarvis_winrt_ocr_frame.png"
            try:
                img.save(tmp_path, format="PNG")
                assert self._proc is not None and self._proc.stdin and self._proc.stdout
                self._proc.stdin.write(f"{tmp_path}\n")
                self._proc.stdin.flush()
                line = self._proc.stdout.readline().strip()
                raw = json.loads(line) if line else {"ok": False, "items": []}
            except Exception as exc:
                self.close()
                return {"ok": False, "error": f"WinRT OCR failed: {exc}", "items": []}

        q = query.strip().lower()
        items = []
        for entry in raw.get("items") or []:
            text = str(entry.get("text") or "").strip()
            if not text:
                continue
            if q and q not in text.lower():
                continue
            center = entry.get("center") or [0, 0]
            cx = max(0, min(1000, int(round((float(center[0]) / max(1, w)) * 1000))))
            cy = max(0, min(1000, int(round((float(center[1]) / max(1, h)) * 1000))))
            items.append({"text": text[:100], "cx": cx, "cy": cy})

        return {"ok": bool(raw.get("ok", True)), "count": len(items), "items": items[:80]}

    def close(self) -> None:
        proc = self._proc
        self._proc = None
        self._ready = False
        if proc is not None:
            try:
                if proc.stdin:
                    proc.stdin.write("__QUIT__\n")
                    proc.stdin.flush()
                proc.terminate()
            except Exception:
                pass
