"""VisionGate (blake2b frame deduplication + dirty-region crop) and 0-1000 coordinate rulers."""

from __future__ import annotations

import hashlib
import io
import threading
import time
from typing import Any, Optional, Tuple

import numpy as np
from PIL import Image, ImageDraw


def draw_norm_rulers(img: Image.Image, draw_grid: bool = True) -> Image.Image:
    """Overlay crisp Gemini-native 0..1000 coordinate rulers along top & left edges."""
    out = img.copy().convert("RGBA")
    w, h = out.size
    overlay = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)

    # Semi-transparent dark strips for top and left ruler bars
    bar_h = max(16, int(h * 0.024))
    bar_w = max(26, int(w * 0.028))
    draw.rectangle([0, 0, w, bar_h], fill=(6, 12, 24, 175))
    draw.rectangle([0, 0, bar_w, h], fill=(6, 12, 24, 175))

    grid_color = (56, 232, 255, 42)
    tick_color = (56, 232, 255, 220)
    text_color = (225, 248, 255, 245)

    for v in range(100, 1000, 100):
        px = int(round((v / 1000.0) * (w - 1)))
        py = int(round((v / 1000.0) * (h - 1)))

        if draw_grid:
            draw.line([(px, bar_h), (px, h)], fill=grid_color, width=1)
            draw.line([(bar_w, py), (w, py)], fill=grid_color, width=1)

        # Top ruler tick & label
        draw.line([(px, 0), (px, bar_h)], fill=tick_color, width=1)
        draw.text((px + 3, 2), str(v), fill=text_color)

        # Left ruler tick & label
        draw.line([(0, py), (bar_w, py)], fill=tick_color, width=1)
        draw.text((2, py + 2), str(v), fill=text_color)

    combined = Image.alpha_composite(out, overlay).convert("RGB")
    return combined


def compute_dirty_crop(
    prev_rgb: np.ndarray,
    curr_rgb: np.ndarray,
    diff_threshold: int = 18,
    min_changed_ratio: float = 0.0008,
    max_changed_ratio: float = 0.35,
    pad: int = 36,
) -> Optional[Tuple[int, int, int, int]]:
    """Return (x0, y0, x1, y1) bounding box if a localized region changed, else None."""
    if prev_rgb.shape != curr_rgb.shape:
        return None
    h, w = curr_rgb.shape[:2]
    diff = np.abs(curr_rgb.astype(np.int16) - prev_rgb.astype(np.int16)).max(axis=2)
    mask = diff >= diff_threshold
    changed = int(mask.sum())
    ratio = changed / float(max(1, h * w))
    if ratio < min_changed_ratio or ratio > max_changed_ratio:
        return None

    ys, xs = np.where(mask)
    x0 = max(0, int(xs.min()) - pad)
    y0 = max(0, int(ys.min()) - pad)
    x1 = min(w, int(xs.max()) + pad)
    y1 = min(h, int(ys.max()) + pad)
    if (x1 - x0) < 32 or (y1 - y0) < 32:
        return None
    return (x0, y0, x1, y1)


class VisionGate:
    """Change-gated screenshot deduplicator + localized dirty-crop optimizer to save tokens."""

    def __init__(self, heartbeat_s: float = 25.0) -> None:
        self._lock = threading.Lock()
        self.heartbeat_s = float(heartbeat_s)
        self._last_hash: str = ""
        self._last_win: str = ""
        self._last_full_ts: float = 0.0
        self._last_rgb: Optional[np.ndarray] = None
        self.stats: dict[str, int] = {"full": 0, "crop": 0, "skipped": 0, "bytes_saved": 0}

    def reset(self) -> None:
        with self._lock:
            self._last_hash = ""
            self._last_win = ""
            self._last_full_ts = 0.0
            self._last_rgb = None

    @staticmethod
    def _hash_image(img: Image.Image) -> str:
        thumb = img.resize((160, 90), Image.Resampling.BILINEAR).tobytes()
        return hashlib.blake2b(thumb, digest_size=12).hexdigest()

    @staticmethod
    def _encode_jpeg(img: Image.Image, quality: int = 70) -> bytes:
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=quality, optimize=True)
        return buf.getvalue()

    def process_frame(
        self,
        img: Image.Image,
        *,
        active_window: str = "",
        draw_rulers: bool = True,
        max_width: int = 1280,
        quality: int = 70,
        force_full: bool = False,
        allow_crop: bool = True,
    ) -> dict[str, Any]:
        """Decide between 'skip' (unchanged), 'crop' (localized delta), or 'full' frame."""
        orig_w, orig_h = img.size
        frame_hash = self._hash_image(img)
        now = time.monotonic()
        win_norm = (active_window or "").strip()[:80]
        curr_rgb = np.asarray(img.convert("RGB"))

        with self._lock:
            has_mem = self._last_full_ts > 0.0 and (now - self._last_full_ts) < self.heartbeat_s
            same_win = bool(win_norm and self._last_win and win_norm == self._last_win) or (
                not win_norm and not self._last_win
            )

            # 1. Identical screen within heartbeat -> skip image bytes completely
            if not force_full and has_mem and same_win and frame_hash == self._last_hash:
                self.stats["skipped"] += 1
                return {
                    "decision": "skip",
                    "jpeg_bytes": None,
                    "width": orig_w,
                    "height": orig_h,
                    "note": f"VISION_GATE: UNCHANGED (window='{win_norm or 'desktop'}', reuse prior frame in memory).",
                }

            # 2. Localized dirty-region change on same window -> crisp 1:1 crop with norm box coords
            if allow_crop and not force_full and has_mem and same_win and self._last_rgb is not None:
                crop_box = compute_dirty_crop(self._last_rgb, curr_rgb)
                if crop_box is not None:
                    x0, y0, x1, y1 = crop_box
                    crop_img = img.crop((x0, y0, x1, y1))
                    jpeg_crop = self._encode_jpeg(crop_img, quality=min(85, quality + 8))
                    self._last_hash = frame_hash
                    self._last_rgb = curr_rgb
                    self.stats["crop"] += 1
                    nx0 = int(round((x0 / max(1, orig_w)) * 1000))
                    ny0 = int(round((y0 / max(1, orig_h)) * 1000))
                    nx1 = int(round((x1 / max(1, orig_w)) * 1000))
                    ny1 = int(round((y1 / max(1, orig_h)) * 1000))
                    return {
                        "decision": "crop",
                        "jpeg_bytes": jpeg_crop,
                        "width": orig_w,
                        "height": orig_h,
                        "crop_box_px": [x0, y0, x1, y1],
                        "crop_box_norm": [nx0, ny0, nx1, ny1],
                        "note": (
                            f"VISION_GATE: DIRTY_CROP_1TO1 norm_box=[{nx0},{ny0},{nx1},{ny1}] "
                            f"(use original full-screen 0-1000 coords when clicking)."
                        ),
                    }

            # 3. Full frame (with optional 0-1000 rulers)
            resized = img
            if orig_w > max_width:
                ratio = max_width / float(orig_w)
                resized = img.resize(
                    (max_width, max(1, int(orig_h * ratio))), Image.Resampling.LANCZOS
                )
            final_img = draw_norm_rulers(resized) if draw_rulers else resized
            jpeg_full = self._encode_jpeg(final_img, quality=quality)

            self._last_hash = frame_hash
            self._last_win = win_norm
            self._last_full_ts = now
            self._last_rgb = curr_rgb
            self.stats["full"] += 1

            return {
                "decision": "full",
                "jpeg_bytes": jpeg_full,
                "width": orig_w,
                "height": orig_h,
                "note": "Full-screen frame with 0-1000 coordinate rulers.",
            }
