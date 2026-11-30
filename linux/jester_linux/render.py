"""Pixel helpers for the pixel bot body (pure Python: testable without GTK or cairo)."""
from __future__ import annotations

import math
import sys


def to_cairo_argb32(rgba: bytes, byteorder: str = sys.byteorder) -> bytearray:
    """Straight RGBA -> cairo FORMAT_ARGB32 (premultiplied, native-endian 32-bit words, stride = width * 4)."""
    out = bytearray(len(rgba))
    little = byteorder == "little"
    for i in range(0, len(rgba), 4):
        r, g, b, a = rgba[i], rgba[i + 1], rgba[i + 2], rgba[i + 3]
        if a != 255:
            r, g, b = (r * a + 127) // 255, (g * a + 127) // 255, (b * a + 127) // 255
        if little:
            out[i], out[i + 1], out[i + 2], out[i + 3] = b, g, r, a
        else:
            out[i], out[i + 1], out[i + 2], out[i + 3] = a, r, g, b
    return out


def alpha_from_rgba(rgba: bytes) -> bytes:
    return bytes(rgba[3::4])


def alpha_from_argb32(data: bytes, byteorder: str = sys.byteorder) -> bytes:
    return bytes(data[3::4]) if byteorder == "little" else bytes(data[0::4])


def _box_blur_1d(vals, n, radius):
    out = [0.0] * n
    acc = 0.0
    win = 2 * radius + 1
    for i in range(-radius, radius + 1):
        if 0 <= i < n:
            acc += vals[i]
    for i in range(n):
        out[i] = acc / win
        lo, hi = i - radius, i + radius + 1
        if 0 <= lo < n:
            acc -= vals[lo]
        if 0 <= hi < n:
            acc += vals[hi]
    return out


def glow_mask(alpha: bytes, w: int, h: int, pad: int = 6, radius: int = 2, passes: int = 3):
    """Soft halo around opaque pixels at canvas resolution: (alpha floats 0..1, gw, gh, pad).
    Drawn offset by -pad canvas pixels and scaled up smoothly, tinted with the pack accent."""
    gw, gh = w + 2 * pad, h + 2 * pad
    m = [0.0] * (gw * gh)
    for y in range(h):
        row = y * w
        for x in range(w):
            if alpha[row + x] > 127:
                m[(y + pad) * gw + x + pad] = 1.0
    for _ in range(passes):
        for y in range(gh):
            m[y * gw:(y + 1) * gw] = _box_blur_1d(m[y * gw:(y + 1) * gw], gw, radius)
        for x in range(gw):
            col = _box_blur_1d(m[x::gw], gh, radius)
            for y in range(gh):
                m[y * gw + x] = col[y]
    peak = max(m) if m else 0.0
    peak = peak or 1.0
    return [min(1.0, v / peak) for v in m], gw, gh, pad


def glow_argb32(mask, accent, byteorder: str = sys.byteorder) -> bytearray:
    r, g, b = accent
    rgba = bytearray(len(mask) * 4)
    for i, a in enumerate(mask):
        rgba[i * 4:i * 4 + 4] = bytes((r, g, b, int(a * 255 + 0.5)))
    return to_cairo_argb32(bytes(rgba), byteorder)


# ---------------------------------------------------------------------- animation curves (Mac: animate())
def excited(pose: str) -> bool:
    return pose in ("waiting", "remind")


def anim_fps(pose: str, pack_fps: float) -> float:
    if pose == "sleep":
        return 1.5
    if pose == "working":
        return pack_fps * 1.5
    return pack_fps


def bob_lift(pose: str, bob: float, scale: float, t: float) -> float:
    """Pixels to lift the body above its rest line, same curve as the Mac."""
    amp = bob * 0.5 if pose == "sleep" else bob * (2.2 if excited(pose) else 1.0)
    speed = 4.0 if excited(pose) else 1.8
    y = math.sin(t * speed) * amp * scale / 2
    return max(0.0, y + amp * scale / 2)


def bob_headroom(bob: float, scale: float) -> int:
    return int(math.ceil(bob * 2.2 * scale))


def glow_strength(pose: str, t: float) -> float:
    return 0.55 + 0.35 * abs(math.sin(t * 3)) if excited(pose) else 0.6
