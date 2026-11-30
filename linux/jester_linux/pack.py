"""Bot packs: bot.json + parts.px (pixel layers) or PNG frames, or a procedural rig. Pure Python, no GTK.

Port of the macOS loader (mac/app/main.swift, struct Pack):
  * '#' lines and blank lines are skipped; '\\r' is trimmed
  * '@palette' then '<char> r g b' lines; '@layer <name> <x> <y>' then rows ('.' = transparent)
  * a frame is a list of layers (strings or {layer, dx, dy}), drawn in order, or a PNG ("x.png" / {"png": "x.png"})
  * canvas = largest layer extent, or bot.json "size": [w, h]; PNG-only packs take the PNG size
  * missing states fall back like the Mac (remind -> waiting, thinking -> working, ...), then idle
  * "rig": "jester" selects the vector rig; such a pack needs no frames
"""
from __future__ import annotations

import json
import os
import re
import struct
from typing import Dict, List, Optional, Tuple

TRANSPARENT = "."
STATES = ("idle", "thinking", "working", "waiting", "done", "error", "remind", "sleep")
FALLBACK = {"remind": "waiting", "sleep": "idle", "error": "idle", "done": "idle",
            "thinking": "working", "working": "idle", "waiting": "idle"}
MAX_PARTS_BYTES = 512 * 1024
MAX_DIM = 512
NAME_RE = re.compile(r"^[A-Za-z0-9_.-]{1,64}$")
_INT_RE = re.compile(r"^[+-]?[0-9]+$")
_BYTE_RE = re.compile(r"^\+?[0-9]+$")
DEFAULT_ACCENT = (230, 57, 70)


class PackError(ValueError):
    pass


def valid_name(name) -> bool:
    return isinstance(name, str) and bool(NAME_RE.match(name)) and name not in (".", "..")


def _int(s: str):
    return int(s) if _INT_RE.match(s) else None


def _byte(s: str):
    if not _BYTE_RE.match(s):
        return None
    v = int(s)
    return v if 0 <= v <= 255 else None


def _fields(line: str):
    return [p for p in line.split(" ") if p]


def parse_parts(text: str):
    """Return (palette {char: (r, g, b)}, layers {name: (x, y, [rows])}, (w, h) extent)."""
    if len(text.encode("utf-8")) > MAX_PARTS_BYTES:
        raise PackError("parts file is too large")
    palette: Dict[str, Tuple[int, int, int]] = {}
    layers: Dict[str, Tuple[int, int, List[str]]] = {}
    w = h = 0
    mode = cur = ""
    cx = cy = 0
    rows: List[str] = []

    def flush():
        nonlocal cur, rows, w, h
        if cur:
            layers[cur] = (cx, cy, rows)
            w = max(w, cx + max((len(r) for r in rows), default=0))
            h = max(h, cy + len(rows))
        cur, rows = "", []

    for raw in text.split("\n"):
        line = raw.strip("\r")
        if line.startswith("#") or not line.strip():
            continue
        if line.startswith("@palette"):
            flush()
            mode = "p"
            continue
        if line.startswith("@layer"):
            flush()
            f = _fields(line)
            if len(f) < 4:
                continue
            x, y = _int(f[2]), _int(f[3])
            if x is None or y is None:
                continue
            cur, cx, cy, mode = f[1], x, y, "l"
            continue
        if mode == "p":
            f = _fields(line)
            if len(f) == 4:
                r, g, b = _byte(f[1]), _byte(f[2]), _byte(f[3])
                if r is not None and g is not None and b is not None:
                    palette[f[0][0]] = (r, g, b)
        elif mode == "l":
            rows.append(line)
    flush()
    return palette, layers, (w, h)


def png_size(path: str) -> Optional[Tuple[int, int]]:
    """Width and height from a PNG header, without decoding it."""
    try:
        with open(path, "rb") as f:
            head = f.read(24)
    except OSError:
        return None
    if len(head) < 24 or head[:8] != b"\x89PNG\r\n\x1a\n" or head[12:16] != b"IHDR":
        return None
    w, h = struct.unpack(">II", head[16:24])
    return (w, h) if 0 < w <= 4096 and 0 < h <= 4096 else None


def _num(v, default: float) -> float:
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return default
    return float(v)


def _offset(v) -> int:
    return v if isinstance(v, int) and not isinstance(v, bool) else 0


class Frame:
    """A pixel frame (list of layer items) or a PNG file."""

    __slots__ = ("items", "png")

    def __init__(self, items=None, png: Optional[str] = None):
        self.items, self.png = items, png

    def __repr__(self):
        return "Frame(png=%s)" % self.png if self.png else "Frame(%d layers)" % len(self.items or [])


class Pack:
    """A loaded bot pack. Pixel frames render to straight RGBA bytes (row-major, 4 bytes per pixel)."""

    def __init__(self, manifest: dict, parts_text: Optional[str], directory: str = ""):
        if not isinstance(manifest, dict):
            raise PackError("bot.json must be an object")
        self.dir = directory
        self.manifest = manifest
        self.name = manifest["name"] if isinstance(manifest.get("name"), str) else (os.path.basename(directory) or "bot")
        self.rig = manifest["rig"] if isinstance(manifest.get("rig"), str) else None
        self.scale = _num(manifest.get("scale"), 4.0)
        if not 0.1 <= self.scale <= 32:
            self.scale = 4.0
        self.fps = _num(manifest.get("fps"), 6.0)
        if not 0.1 <= self.fps <= 60:
            self.fps = 6.0
        self.bob = max(0.0, min(16.0, _num(manifest.get("bob"), 2.0)))
        self.accent = DEFAULT_ACCENT
        a = manifest.get("accent")
        if isinstance(a, list) and len(a) == 3 and all(isinstance(c, (int, float)) and not isinstance(c, bool) for c in a):
            self.accent = tuple(max(0, min(255, int(round(c)))) for c in a)
        self.palette, self.layers, (w, h) = parse_parts(parts_text or "")
        size = manifest.get("size")
        if isinstance(size, list) and len(size) == 2 and all(isinstance(v, int) and not isinstance(v, bool) for v in size):
            w, h = size
        self.states: Dict[str, List[Frame]] = {}
        png_wh = None
        st = manifest.get("states")
        for state, frames in (st.items() if isinstance(st, dict) else []):
            if not isinstance(frames, list):
                continue
            out = []
            for fr in frames:
                if isinstance(fr, list):
                    if self.layers:
                        out.append(Frame(items=fr))
                    continue
                png = fr.get("png") if isinstance(fr, dict) else fr
                if isinstance(png, str) and png.lower().endswith(".png") and directory:
                    path = os.path.join(directory, os.path.basename(png))   # never leave the pack folder
                    sz = png_size(path)
                    if sz:
                        out.append(Frame(png=path))
                        png_wh = png_wh or sz
            if out:
                self.states[state] = out
        if (w <= 0 or h <= 0) and png_wh:
            w, h = png_wh
        if not self.rig:
            if w <= 0 or h <= 0:
                raise PackError("pack %s has no pixel layers or PNG frames" % self.name)
            if w > MAX_DIM or h > MAX_DIM:
                raise PackError("pack canvas is too large: %dx%d" % (w, h))
            if not self.states.get("idle"):
                raise PackError("pack %s has no idle frames" % self.name)
        self.width, self.height = max(0, w), max(0, h)
        self.stamp = stamp_of(directory) if directory else 0.0
        self._cache: Dict[str, List[bytes]] = {}

    @classmethod
    def load(cls, directory: str) -> "Pack":
        try:
            with open(os.path.join(directory, "bot.json"), encoding="utf-8") as f:
                manifest = json.load(f)
        except (OSError, ValueError) as e:
            raise PackError("bad bot.json in %s: %s" % (directory, e))
        text = None
        parts = manifest.get("parts") if isinstance(manifest, dict) else None
        if isinstance(parts, str):
            path = os.path.join(directory, os.path.basename(parts))
            try:
                if os.path.getsize(path) > MAX_PARTS_BYTES:
                    raise PackError("parts file too large")
                with open(path, encoding="utf-8") as f:
                    text = f.read()
            except OSError:
                text = None
        return cls(manifest, text, directory)

    # ------------------------------------------------------------------ frames
    def frames(self, state: str) -> List[Frame]:
        if self.states.get(state):
            return self.states[state]
        fb = FALLBACK.get(state)
        if fb and self.states.get(fb):
            return self.states[fb]
        return self.states.get("idle", [])

    def anim_key(self, state: str) -> str:
        """The state whose frames are actually used (after fallback)."""
        if self.states.get(state):
            return state
        fb = FALLBACK.get(state)
        if fb and self.states.get(fb):
            return fb
        return "idle"

    def render(self, items) -> bytes:
        """Composite a pixel frame to straight RGBA."""
        w, h = self.width, self.height
        buf = bytearray(w * h * 4)
        for item in items or []:
            if isinstance(item, str):
                name, dx, dy = item, 0, 0
            elif isinstance(item, dict):
                name = item.get("layer") if isinstance(item.get("layer"), str) else ""
                dx, dy = _offset(item.get("dx")), _offset(item.get("dy"))
            else:
                continue
            layer = self.layers.get(name)
            if layer is None:
                continue
            lx, ly, rows = layer
            for r, row in enumerate(rows):
                y = ly + r + dy
                if y < 0 or y >= h:
                    continue
                for c, ch in enumerate(row):
                    if ch == TRANSPARENT:
                        continue
                    col = self.palette.get(ch)
                    if col is None:
                        continue
                    x = lx + c + dx
                    if x < 0 or x >= w:
                        continue
                    i = (y * w + x) * 4
                    buf[i], buf[i + 1], buf[i + 2], buf[i + 3] = col[0], col[1], col[2], 255
        return bytes(buf)


def pixel(rgba: bytes, width: int, x: int, y: int):
    i = (y * width + x) * 4
    return tuple(rgba[i:i + 4])


def stamp_of(directory: str) -> float:
    """Newest mtime in a pack folder (hot reload when a file is saved)."""
    best = 0.0
    try:
        for n in os.listdir(directory):
            try:
                best = max(best, os.path.getmtime(os.path.join(directory, n)))
            except OSError:
                pass
    except OSError:
        pass
    return best


def bundled_dirs() -> List[str]:
    """Where bundled packs live: $JESTER_SHARE/bots, an install's ../bots, the repo's ../../packs."""
    here = os.path.dirname(os.path.abspath(__file__))
    out = []
    share = os.environ.get("JESTER_SHARE")
    if share:
        out.append(os.path.join(share, "bots"))
    out += [os.path.normpath(os.path.join(here, "..", "..", "bots")),
            os.path.normpath(os.path.join(here, "..", "..", "packs"))]
    home = os.environ.get("HOME") or os.path.expanduser("~")
    out.append(os.path.join(home, ".local", "share", "jester", "bots"))
    seen, res = set(), []
    for d in out:
        if d not in seen:
            seen.add(d)
            res.append(d)
    return res


def search_dirs(user_bots: str) -> List[str]:
    return [user_bots] + bundled_dirs()


def locate(name: str, dirs: List[str]) -> Optional[str]:
    if not valid_name(name):
        return None
    for d in dirs:
        p = os.path.join(d, name)
        if os.path.isfile(os.path.join(p, "bot.json")):
            return p
    return None


def available(dirs: List[str]) -> List[str]:
    names = set()
    for d in dirs:
        try:
            for n in os.listdir(d):
                if valid_name(n) and os.path.isfile(os.path.join(d, n, "bot.json")):
                    names.add(n)
        except OSError:
            pass
    return sorted(names)
