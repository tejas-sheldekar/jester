"""Jester for Linux (X11, tuned for i3 + picom): a floating mascot that shows what Claude Code sessions are doing.

Window: an override-redirect popup (GTK POPUP), so i3 never manages or tiles it and it shows on every workspace.
It is raised every 2 s to stay above other windows (skipped while a screen locker runs, while dragging or while the
menu is open). With a compositor the window is ARGB and the X11 input shape keeps clicks only on the character and
the bubble (click-through elsewhere); without one, the bounding shape is cut from the drawn pixels.

Files (same contract as the macOS app, see mac/README.md):
  ~/.cache/jester/sessions/<id>.json   session state from the hook (polled 4x/s)
  ~/.cache/jester/disabled             present: stay hidden
  ~/.cache/jester/voice-test           present: speak a test line once, then delete it
  ~/.config/jester/config.json         polled every second, applied live; the app writes x, y, size, bot, sfx
  ~/.config/jester/bots/<name>/        user bot packs (hot reload)

Linux config additions: "size" (scale, 0.5-2.5, default 1.0), "hidden" (bool), "hidden_until" (epoch seconds:
"hidden" turns itself off then; written by the menu's "Hide for 1 hour"), "jump_warp_pointer" (bool, default
true: after focusing a session window, park the pointer in it so focus-follows-mouse does not undo the jump).
"x"/"y" here are the window's top-left corner in X root-window pixels.

Not built yet (seams left in sessions.Controller and below): the optional hub and reminders, the Ask box,
resume summaries through the claude CLI, global hotkeys.
"""
from __future__ import annotations

import fcntl
import json
import os
import queue
import signal
import sys
import threading
import time
from typing import Dict, Optional

os.environ.setdefault("GDK_BACKEND", "x11")     # shapes and override-redirect need X11

import gi  # noqa: E402

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
gi.require_version("Pango", "1.0")
gi.require_version("PangoCairo", "1.0")
from gi.repository import Gdk, GLib, Gtk, Pango, PangoCairo  # noqa: E402
import cairo  # noqa: E402

from . import i3  # noqa: E402
from . import pack as packmod  # noqa: E402
from . import render as R  # noqa: E402
from . import sessions as S  # noqa: E402
from .audio import Audio, Voice  # noqa: E402
from .x11 import X11  # noqa: E402

APP_CLASS = "Jester"
APP_NAME = "jester"
SIZES = (("Small", 0.75), ("Medium", 1.0), ("Large", 1.4))
SIZE_MIN, SIZE_MAX = 0.5, 2.5
BUBBLE_MAX_W = 340
BUBBLE_MAX_H = 108
BUBBLE_FONT = "Monospace Medium 8.5"
TEXT_RGB = (1.0, 236 / 255, 232 / 255)
GLASS_RGB = (28 / 255, 16 / 255, 20 / 255)
TYPE_CPS = 40.0                 # typewriter characters per second (Mac: 2 chars per 20 Hz tick)
HIDE_FOR = 3600


# ---------------------------------------------------------------------- paths, log, config
class Paths:
    def __init__(self, home: Optional[str] = None):
        self.home = home or os.environ.get("HOME") or os.path.expanduser("~")
        self.cache = os.path.join(self.home, ".cache", "jester")
        self.sessions = os.path.join(self.cache, "sessions")
        self.disabled = os.path.join(self.cache, "disabled")
        self.voice_test = os.path.join(self.cache, "voice-test")
        self.log = os.path.join(self.cache, "mascot.log")
        self.lock = os.path.join(self.cache, "app.lock")
        self.config_dir = os.path.join(self.home, ".config", "jester")
        self.config = os.path.join(self.config_dir, "config.json")
        self.user_bots = os.path.join(self.config_dir, "bots")


_LOG_PATH: Optional[str] = None


def log(msg: str) -> None:
    line = "%s %s\n" % (time.strftime("%Y-%m-%dT%H:%M:%S"), msg)
    if _LOG_PATH is None:
        sys.stderr.write(line)
        return
    try:
        if os.path.exists(_LOG_PATH) and os.path.getsize(_LOG_PATH) > 1_000_000:
            os.replace(_LOG_PATH, _LOG_PATH + ".1")
        fd = os.open(_LOG_PATH, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        with os.fdopen(fd, "a", encoding="utf-8") as f:
            f.write(line)
    except OSError:
        pass


def read_json(path: str) -> Optional[dict]:
    try:
        with open(path, encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else None
    except (OSError, ValueError):
        return None


def update_config(path: str, changes: Dict[str, object]) -> bool:
    """Read-modify-write config.json atomically, keeping unknown keys. Refuses to clobber a file that is not JSON."""
    cur: dict = {}
    if os.path.exists(path):
        d = read_json(path)
        if d is None:
            log("config: %s is not valid JSON; not writing" % path)
            return False
        cur = d
    for k, v in changes.items():
        if v is None:
            cur.pop(k, None)             # None removes the key
        else:
            cur[k] = v
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = "%s.tmp%d" % (path, os.getpid())
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(cur, f, indent=1, sort_keys=True)
            f.write("\n")
        os.replace(tmp, path)
        return True
    except OSError as e:
        log("config: write failed: %s" % e)
        return False


def cfg_size(cfg: dict) -> float:
    v = cfg.get("size")
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return 1.0
    return max(SIZE_MIN, min(SIZE_MAX, float(v)))


def cfg_fps_cap(cfg: dict) -> float:
    v = cfg.get("fps")
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return 30.0     # cairo in Python: ~3-7 ms per rig frame, so 60 fps would cost a third of a core
    return max(15.0, min(144.0, float(v)))


def load_rig_class():
    """The vector jester lives in rig.py (separate module). Any failure means: use the pixel pack."""
    try:
        from .rig import JesterRig
        return JesterRig
    except Exception as e:   # noqa: BLE001 - a broken rig must never stop the app
        log("rig unavailable (%r); using the pixel pack" % e)
        return None


# ---------------------------------------------------------------------- bodies
class PixelBody:
    """A pixel / PNG bot pack, drawn like the Mac BotView: floor shadow, accent glow, nearest-neighbour sprite, bob."""

    PAD = 10    # Mac: the sprite is drawn inset 10 px in its view (room for the glow)

    def __init__(self, pack: packmod.Pack, size: float):
        self.pack = pack
        self.s = pack.scale * size
        self.headroom = R.bob_headroom(pack.bob, self.s)
        self.w = int(round(pack.width * self.s)) + 2 * self.PAD
        self.h = int(round(pack.height * self.s)) + 2 * self.PAD + self.headroom
        self.state = "idle"
        self.state_t0 = 0.0
        self.t0 = time.monotonic()
        self._surf: Dict[tuple, tuple] = {}
        self._glow: Dict[tuple, tuple] = {}
        self.key = "idle"

    def size(self):
        return self.w, self.h

    def set_state(self, state: str, tool: str, now: float):
        if state != self.state:
            self.state, self.state_t0 = state, now
        self.key = state

    def fps(self, cap: float) -> float:
        return 20.0

    def step(self, now: float, drag, touch):
        pass

    def _frame(self, now: float):
        akey = self.pack.anim_key(self.state)
        frames = self.pack.frames(self.state)
        n = len(frames)
        if n == 0:
            return akey, 0, None
        fps = R.anim_fps(self.state, self.pack.fps)
        idx = int((now - self.state_t0) * fps) % n
        return akey, idx, frames[idx]

    def surface(self, akey: str, idx: int, fr: packmod.Frame):
        k = (akey, idx)
        if k not in self._surf:
            if fr.png:
                surf = cairo.ImageSurface.create_from_png(fr.png)
                data = None
            else:
                rgba = self.pack.render(fr.items)
                data = R.to_cairo_argb32(rgba)
                w, h = self.pack.width, self.pack.height
                surf = cairo.ImageSurface.create_for_data(data, cairo.FORMAT_ARGB32, w, h, w * 4)
            self._surf[k] = (surf, data)    # keep the buffer alive as long as the surface
        return self._surf[k][0]

    def glow(self, akey: str, idx: int, surf):
        k = (akey, idx)
        if k not in self._glow:
            surf.flush()
            w, h = surf.get_width(), surf.get_height()
            stride = surf.get_stride()
            raw = bytes(surf.get_data())
            rows = b"".join(raw[y * stride:y * stride + w * 4] for y in range(h))
            mask, gw, gh, pad = R.glow_mask(R.alpha_from_argb32(rows), w, h)
            data = R.glow_argb32(mask, self.pack.accent)
            g = cairo.ImageSurface.create_for_data(data, cairo.FORMAT_ARGB32, gw, gh, gw * 4)
            self._glow[k] = (g, data, pad)
        g, _, pad = self._glow[k]
        return g, pad

    def draw(self, cr, w: float, h: float, now: float, composited: bool):
        akey, idx, fr = self._frame(now)
        if fr is None:
            return
        surf = self.surface(akey, idx, fr)
        sw, sh = surf.get_width(), surf.get_height()
        sx = (w - 2 * self.PAD) / max(1, sw)
        sy = (h - 2 * self.PAD - self.headroom) / max(1, sh)
        t = now - self.t0
        sleeping = self.state == "sleep"
        lift = R.bob_lift(self.state, self.pack.bob, self.s, t) if composited else 0.0
        x, y = self.PAD, self.PAD + self.headroom - lift
        if composited:
            cr.save()   # floor shadow
            cr.translate(w / 2, h - 5)
            cr.scale((w - 2 * self.PAD) * 0.28, 3.5)
            cr.arc(0, 0, 1, 0, 6.2832)
            cr.restore()
            cr.set_source_rgba(0, 0, 0, 0.12 if sleeping else 0.22)
            cr.fill()
            g, gpad = self.glow(akey, idx, surf)
            cr.save()
            cr.translate(x - gpad * sx, y - gpad * sy)
            cr.scale(sx, sy)
            pat = cairo.SurfacePattern(g)
            pat.set_filter(cairo.FILTER_BILINEAR)
            cr.set_source(pat)
            cr.paint_with_alpha(R.glow_strength(self.state, t) * (0.5 if sleeping else 1.0))
            cr.restore()
        cr.save()
        cr.translate(x, y)
        cr.scale(sx, sy)
        pat = cairo.SurfacePattern(surf)
        pat.set_filter(cairo.FILTER_NEAREST)
        cr.set_source(pat)
        cr.paint_with_alpha(0.6 if (sleeping and composited) else 1.0)
        cr.restore()


class RigBody:
    """The vector jester (rig.py): stepped with real time every frame."""

    def __init__(self, rig_class, pack: packmod.Pack, size: float):
        self.rig = rig_class(time.monotonic())
        self.rig.zoom = pack.scale * size
        a = pack.accent
        try:
            self.rig.accent = (a[0] / 255.0, a[1] / 255.0, a[2] / 255.0, 1.0)
        except Exception:   # noqa: BLE001
            pass
        self.w, self.h = self.rig.size()
        self.key = "sleep"

    def size(self):
        return self.w, self.h

    def set_state(self, state: str, tool: str, now: float):
        self.rig.request(state, tool)

    def fps(self, cap: float) -> float:
        # JesterView.kt fps(): asleep 15, something fast on screen -> max, calm 20
        if self.rig.key == "sleep":
            return 15.0
        if self.rig.wants_high_fps:
            return cap
        return 20.0

    def step(self, now: float, drag, touch):
        self.rig.step(now, drag, touch, float(self.w), float(self.h))
        self.key = self.rig.key

    def draw(self, cr, w: float, h: float, now: float, composited: bool):
        self.rig.draw(cr, w, h)


# ---------------------------------------------------------------------- scene (no Gtk.Window: drawable headless)
class Bubble:
    def __init__(self):
        self.full = ""
        self.shown = 0.0
        self.alpha = 0.0
        self.rect = None        # (x, y, w, h) in window coordinates, None when never laid out
        self.target = False     # want visible

    def set(self, text: str) -> bool:
        """Returns True when the text is new (not just a continuation)."""
        if text == self.full:
            return False
        if self.full and text.startswith(self.full):
            self.full = text        # streaming: keep typing from where we are
            return False
        self.full, self.shown = text, 0.0
        return True


class Scene:
    """Everything that is drawn: geometry, body, bubble. paint(cr) works on any cairo context."""

    def __init__(self, body, accent, dpi: float = 96.0):
        self.body = body
        self.accent = accent
        self.dpi = dpi if dpi and dpi > 0 else 96.0
        self.bubble = Bubble()
        self.composited = True
        self.layout_geometry()

    def layout_geometry(self):
        bw, bh = self.body.size()
        self.bot_w, self.bot_h = bw, bh
        self.W = int(max(bw + 250, BUBBLE_MAX_W + 40))
        self.H = int(bh + BUBBLE_MAX_H - 4)
        self.bot_x = self.W - bw
        self.bot_y = self.H - bh
        if self.bubble.full:
            self._place_bubble()

    def bot_rect(self):
        return (self.bot_x, self.bot_y, self.bot_w, self.bot_h)

    def click_rect(self):
        """Clickable part of the character (Mac: the bot frame inset by 10)."""
        x, y, w, h = self.bot_rect()
        ix, iy = max(10, int(w * 0.12)), max(10, int(h * 0.06))
        return (x + ix, y + iy, max(1, w - 2 * ix), max(1, h - 2 * iy))

    def _layout(self, ctx_cr, text: str):
        layout = PangoCairo.create_layout(ctx_cr)
        PangoCairo.context_set_resolution(layout.get_context(), self.dpi)
        layout.context_changed()
        layout.set_font_description(Pango.FontDescription.from_string(BUBBLE_FONT))
        layout.set_width(self._max_text_w() * Pango.SCALE)
        layout.set_wrap(Pango.WrapMode.WORD_CHAR)
        layout.set_ellipsize(Pango.EllipsizeMode.END)
        layout.set_height(-5)        # at most 5 lines
        layout.set_text(text, -1)
        return layout

    def _max_text_w(self):
        return min(BUBBLE_MAX_W, self.W - 30) - 24

    def _place_bubble(self):
        tmp = cairo.ImageSurface(cairo.FORMAT_ARGB32, 1, 1)
        tw, th = self._layout(cairo.Context(tmp), self.bubble.full).get_pixel_size()
        bw = min(self._max_text_w() + 24, tw + 24)
        bh = min(BUBBLE_MAX_H, th + 18)
        bx = max(4, self.bot_x + 30 - bw)            # Mac: right edge 30 px into the bot
        by = max(0, self.bot_y + 14 - bh)            # Mac: bottom edge 14 px into the bot
        self.bubble.rect = (bx, by, bw, bh)

    def set_text(self, text: Optional[str]) -> bool:
        """Show / hide the bubble. Returns True when a new line starts (for babble)."""
        want = text or ""
        if not want:
            self.bubble.target = False
            return False
        new = self.bubble.set(want)
        self.bubble.target = True
        self._place_bubble()
        return new

    def advance(self, dt: float):
        b = self.bubble
        if b.target:
            b.alpha = min(1.0, b.alpha + dt / 0.3)
            b.shown = min(float(len(b.full)), b.shown + TYPE_CPS * dt)
        else:
            b.alpha = max(0.0, b.alpha - dt / 0.35)
            if b.alpha == 0.0:
                b.full, b.shown = "", 0.0

    def bubble_visible(self) -> bool:
        return self.bubble.alpha > 0.5 and self.bubble.rect is not None and bool(self.bubble.full)

    def input_rects(self):
        rects = [self.click_rect()]
        if self.bubble_visible():
            rects.append(self.bubble.rect)
        return rects

    def paint(self, cr, now: float):
        cr.save()
        cr.set_operator(cairo.OPERATOR_SOURCE)
        cr.set_source_rgba(0, 0, 0, 0)
        cr.paint()
        cr.restore()
        cr.save()
        cr.translate(self.bot_x, self.bot_y)
        cr.rectangle(0, 0, self.bot_w, self.bot_h)
        cr.clip()
        self.body.draw(cr, float(self.bot_w), float(self.bot_h), now, self.composited)
        cr.restore()
        if self.bubble.full and self.bubble.alpha > 0 and self.bubble.rect:
            self.paint_bubble(cr)

    def paint_bubble(self, cr):
        b = self.bubble
        bx, by, bw, bh = b.rect
        a = b.alpha if self.composited else 1.0
        rise = (1.0 - a) * 10                        # slides up 10 px while fading in
        cr.save()
        cr.translate(0, rise)
        if self.composited:
            r = 14
            cr.new_sub_path()
            cr.arc(bx + bw - r, by + r, r, -1.5708, 0)
            cr.arc(bx + bw - r, by + bh - r, r, 0, 1.5708)
            cr.arc(bx + r, by + bh - r, r, 1.5708, 3.1416)
            cr.arc(bx + r, by + r, r, 3.1416, 4.7124)
            cr.close_path()
        else:
            cr.rectangle(bx, by, bw, bh)             # shape mask is pixel-hard: no rounded corners
        cr.set_source_rgba(*GLASS_RGB, (0.88 if self.composited else 1.0) * a)
        cr.fill_preserve()
        ar, ag, ab = (c / 255 for c in self.accent)
        cr.set_source_rgba(ar, ag, ab, 0.85 * a)
        cr.set_line_width(1.5)
        cr.stroke()
        layout = self._layout(cr, b.full[:int(b.shown)])
        cr.move_to(bx + 12, by + 9)
        cr.set_source_rgba(*TEXT_RGB, a)
        PangoCairo.show_layout(cr, layout)
        cr.restore()


# ---------------------------------------------------------------------- window watcher (worker thread)
class WindowWatch:
    """Off the main loop: i3 tree + session -> window resolution every 1.5 s, lock check every 1.5 s, jumps."""

    def __init__(self, deliver):
        self.deliver = deliver           # called on the worker thread; must hand over via GLib.idle_add
        self.sessions: Dict[str, dict] = {}
        self.hints: Dict[str, int] = {}  # session -> window focused at its last prompt (replaced, never mutated)
        self.resolver = i3.Resolver()
        self.q: "queue.Queue" = queue.Queue()
        self.stop = threading.Event()
        self.enabled = i3.available()
        self.tree: Dict[int, i3.Win] = {}
        self.thread = threading.Thread(target=self.run, name="jester-windows", daemon=True)
        self.thread.start()

    def kick(self):
        self.q.put(("refresh", None))

    def jump(self, raw: dict, hint: int, warp: bool):
        self.q.put(("jump", (raw, hint, warp)))

    def run(self):
        next_lock = 0.0
        locked = False
        while not self.stop.is_set():
            try:
                job = self.q.get(timeout=1.5)
            except queue.Empty:
                job = ("refresh", None)
            if self.stop.is_set():
                break
            try:
                now = time.monotonic()
                if now >= next_lock:
                    next_lock = now + 1.4     # a locked screen must hide the bubble quickly
                    locked = i3.screen_locked()
                tree = i3.get_tree() if self.enabled else None
                if tree is not None:
                    self.tree = tree
                hints = self.hints
                resolved = {}            # only sure matches: a guess must not swallow nudges
                for sid, raw in list(self.sessions.items()):
                    wid, sure = self.resolver.resolve_ex(raw, self.tree, hints.get(sid, 0))
                    resolved[sid] = wid if sure else 0
                result = None
                if job[0] == "jump":
                    raw, hint, warp = job[1]
                    wid = self.resolver.resolve(raw, self.tree, hint)
                    ok = i3.focus(wid, self.tree, warp=warp) if wid else False
                    result = (raw.get("session_id"), wid, ok)
                self.deliver(self.tree, resolved, locked, result)
            except Exception as e:   # noqa: BLE001 - keep watching whatever happens
                log("windows: %r" % e)


# ---------------------------------------------------------------------- the app
class Mascot:
    def __init__(self, paths: Paths):
        self.p = paths
        for d in (self.p.sessions, self.p.user_bots):
            try:
                os.makedirs(d, mode=0o700, exist_ok=True)
            except OSError:
                pass
        self.cfg: dict = read_json(self.p.config) or {}
        self.cfg_hidden = self.cfg.get("hidden") is True
        self.size = cfg_size(self.cfg)
        self.ctl = S.Controller()
        self.ctl.configure(self.cfg)
        self.ctl.where = self.where
        self.ctl.user_is_in = self.user_is_in
        self.picker = S.LinePicker()
        self.audio = Audio(log=log)
        self.voice = Voice(log=log)
        self.x11 = X11()
        self.rig_class = load_rig_class()
        self.rig_broken = False
        self.pack_name = self.cfg["bot"] if packmod.valid_name(self.cfg.get("bot")) else "jester"
        self.pack: Optional[packmod.Pack] = None
        self.tree: Dict[int, i3.Win] = {}
        self.resolved: Dict[str, int] = {}
        self.focus_hints: Dict[str, int] = {}
        self.active_win: Optional[int] = None
        self.locked = False
        self.disabled = False
        self.menu_open = False
        self.press = None
        self.win_xy = (0, 0)
        self.last_frame_xy = None
        self.drag_acc = [0.0, 0.0]
        self.cfg_xy = (self.cfg.get("x"), self.cfg.get("y"))
        self.display = S.Display("sleep", None, "", "")
        self.frame_timer = None
        self.frame_fps = 0.0
        self.last_tick = time.monotonic()
        self.last_shape = None
        self.last_input = None
        self.shown = False

        body = self.make_body()
        self.win = Gtk.Window(type=Gtk.WindowType.POPUP)
        self.win.set_title("Jester")
        self.win.set_wmclass(APP_NAME, APP_CLASS)
        self.win.set_app_paintable(True)
        self.win.set_decorated(False)
        self.win.set_resizable(False)
        self.win.set_accept_focus(False)
        self.win.set_skip_taskbar_hint(True)
        self.win.set_skip_pager_hint(True)
        self.screen = self.win.get_screen()
        visual = self.screen.get_rgba_visual()
        if visual is not None:
            self.win.set_visual(visual)
        dpi = self.screen.get_resolution()
        self.scene = Scene(body, self.pack.accent if self.pack else packmod.DEFAULT_ACCENT, dpi if dpi > 0 else 96.0)
        self.scene.composited = bool(visual is not None and self.screen.is_composited())
        self.screen.connect("composited-changed", self.on_composited_changed)
        self.win.add_events(Gdk.EventMask.BUTTON_PRESS_MASK | Gdk.EventMask.BUTTON_RELEASE_MASK
                            | Gdk.EventMask.POINTER_MOTION_MASK)
        self.win.connect("draw", self.on_draw)
        self.win.connect("button-press-event", self.on_press)
        self.win.connect("button-release-event", self.on_release)
        self.win.connect("motion-notify-event", self.on_motion)
        self.win.connect("realize", lambda *_: self.update_shapes(force=True))
        self.apply_geometry(initial=True)

        self.watch = WindowWatch(self.on_windows_threaded)
        self.poll()
        self.apply_visibility()
        GLib.timeout_add(250, self.poll)
        GLib.timeout_add(1000, self.reload_config)
        GLib.timeout_add(2000, self.keep_on_top)
        for sig in (signal.SIGINT, signal.SIGTERM):
            GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, sig, self.quit)
        log("started pid=%d window=override-redirect compositor=%s body=%s"
            % (os.getpid(), "yes" if self.scene.composited else "no (shape mask)", type(body).__name__))

    # ------------------------------------------------------------------ bodies / packs
    def make_body(self):
        dirs = packmod.search_dirs(self.p.user_bots)
        names = [self.pack_name, "jester", "pixel"]
        for name in names:
            d = packmod.locate(name, dirs)
            if not d:
                continue
            try:
                pk = packmod.Pack.load(d)
            except packmod.PackError as e:
                log("pack %s: %s" % (d, e))
                continue
            if pk.rig:
                if pk.rig != "jester" or self.rig_class is None or self.rig_broken:
                    continue
                try:
                    body = RigBody(self.rig_class, pk, self.size)
                except Exception as e:   # noqa: BLE001
                    log("rig failed to start (%r); using the pixel pack" % e)
                    self.rig_broken = True
                    continue
            else:
                body = PixelBody(pk, self.size)
            self.pack = pk
            if self.rig_class is not None and isinstance(body, RigBody):
                body.rig.on_sound = self.sfx
            log("pack loaded: %s from %s" % (pk.name, d))
            return body
        raise SystemExit("jester: no usable bot pack (looked in %s)" % ", ".join(dirs))

    def switch_body(self):
        """Rebuild the body (pack, size or rig failure) keeping the window's bottom-right corner in place."""
        body = self.make_body()
        self.scene.body = body
        self.scene.accent = self.pack.accent
        self.scene.layout_geometry()
        self.apply_geometry()
        self.update_shapes(force=True)
        self.win.queue_draw()

    # ------------------------------------------------------------------ geometry / placement
    def monitor_areas(self):
        disp = Gdk.Display.get_default()
        areas = []
        for i in range(disp.get_n_monitors()):
            r = disp.get_monitor(i).get_workarea()
            areas.append((r.x, r.y, r.width, r.height))
        prim = disp.get_primary_monitor()
        if prim is not None:
            r = prim.get_workarea()
            pa = (r.x, r.y, r.width, r.height)
            if pa in areas:
                areas.remove(pa)
            areas.insert(0, pa)
        return areas or [(0, 0, 1920, 1080)]

    @staticmethod
    def area_containing(x, y, areas):
        for a in areas:
            if a[0] <= x < a[0] + a[2] and a[1] <= y < a[1] + a[3]:
                return a
        return None

    def clamp(self, x, y):
        W, H = self.scene.W, self.scene.H
        areas = self.monitor_areas()
        # keep the character (bottom-right part of the window) on the monitor that holds it
        bx, by, bw, bh = self.scene.bot_rect()
        a = self.area_containing(x + bx + bw // 2, y + by + bh // 2, areas) or areas[0]
        ax, ay, aw, ah = a
        x = min(max(x, ax - bx), ax + aw - W)
        y = min(max(y, ay - by + 0), ay + ah - H)
        return int(x), int(y)

    def default_xy(self):
        ax, ay, aw, ah = self.monitor_areas()[0]
        return ax + aw - self.scene.W - 16, ay + ah - self.scene.H - 36

    def apply_geometry(self, initial: bool = False):
        W, H = self.scene.W, self.scene.H
        old = getattr(self, "_wh", None)
        self.win.set_size_request(W, H)
        self.win.resize(W, H)
        if initial:
            x, y = self.cfg.get("x"), self.cfg.get("y")
            if isinstance(x, (int, float)) and isinstance(y, (int, float)) and not isinstance(x, bool) \
                    and not isinstance(y, bool):
                x, y = self.clamp(int(x), int(y))
            else:
                x, y = self.default_xy()
            self.move(x, y)
        elif old and old != (W, H):
            ox, oy = self.win_xy
            x, y = self.clamp(ox + old[0] - W, oy + old[1] - H)     # anchor bottom-right
            self.move(x, y)
            self.save_position()
        self._wh = (W, H)

    def move(self, x, y):
        self.win_xy = (int(x), int(y))
        self.win.move(int(x), int(y))

    def save_position(self):
        x, y = self.win_xy
        if self.cfg_xy == (x, y):
            return
        self.cfg_xy = (x, y)
        if update_config(self.p.config, {"x": x, "y": y}):
            self.cfg["x"], self.cfg["y"] = x, y

    # ------------------------------------------------------------------ config
    def reload_config(self):
        c = read_json(self.p.config)
        if c is None:
            c = {} if not os.path.exists(self.p.config) else self.cfg   # keep the last good config while broken
        self.cfg = c
        self.ctl.configure(c)
        hidden = c.get("hidden") is True
        until = c.get("hidden_until")
        if hidden and isinstance(until, (int, float)) and not isinstance(until, bool) and time.time() >= until:
            hidden = False                   # "Hide for 1 hour" is over
            update_config(self.p.config, {"hidden": False, "hidden_until": None})
            c = self.cfg = read_json(self.p.config) or c
        elif not hidden and "hidden_until" in c:
            update_config(self.p.config, {"hidden_until": None})   # shown early: forget the expiry
        self.cfg_hidden = hidden
        vn = c.get("voice_name")
        self.voice.voice_name = vn if isinstance(vn, str) and vn.replace(" ", "").replace("-", "").isalnum() else ""
        rebuild = False
        name = c["bot"] if packmod.valid_name(c.get("bot")) else "jester"
        if name != self.pack_name:
            self.pack_name = name
            rebuild = True
        size = cfg_size(c)
        if abs(size - self.size) > 1e-6:
            self.size = size
            rebuild = True
        if self.pack is not None and self.pack.dir and packmod.stamp_of(self.pack.dir) != self.pack.stamp:
            rebuild = True               # a pack file was saved: hot reload
        if rebuild:
            self.switch_body()
        xy = (c.get("x"), c.get("y"))
        if xy != self.cfg_xy and self.press is None:
            self.cfg_xy = xy
            if all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in xy):
                x, y = self.clamp(int(xy[0]), int(xy[1]))
                if (x, y) != self.win_xy:
                    self.move(x, y)
        self.apply_visibility()
        return True

    # ------------------------------------------------------------------ session polling
    def poll(self):
        now = time.time()
        self.disabled = os.path.exists(self.p.disabled)
        if os.path.exists(self.p.voice_test):
            try:
                os.remove(self.p.voice_test)
            except OSError:
                pass
            self.voice.speak(S.TEST_LINE, "test", min_gap=0)
        aw = self.x11.active_window()
        if aw is not None and aw != self.active_win:
            self.active_win = aw
            self.ctl.focus_changed(i3.sessions_in_window(self.resolved, aw))
        fresh = S.load_sessions(self.p.sessions, now)
        self.learn_windows(fresh, now)
        self.watch.sessions = {sid: s.raw for sid, s in fresh.items()}
        self.ctl.update(fresh, now)
        for r in self.ctl.drain_new_reminders():
            log("remind: %s" % r.key)
            self.sfx("tinkle")
            self.maybe_speak(r)
        self.refresh_display(now)
        self.apply_visibility()
        return True

    def learn_windows(self, fresh: Dict[str, S.Session], now: float):
        """A prompt was just submitted in a session: the focused window is where the user typed it."""
        learned = False
        for sid, s in fresh.items():
            old = self.ctl.sessions.get(sid)
            if (old is None or old.ts != s.ts) and s.event == "UserPromptSubmit" and now - s.ts < 5 \
                    and self.active_win and self.focus_hints.get(sid) != self.active_win:
                self.focus_hints[sid] = self.active_win
                learned = True
        for sid in [k for k in self.focus_hints if k not in fresh]:
            del self.focus_hints[sid]
            learned = True
        if learned:
            self.watch.hints = dict(self.focus_hints)
            self.watch.kick()

    def refresh_display(self, now: float):
        d = self.ctl.display(now)
        self.display = d
        self.scene.body.set_state(d.state, d.tool, time.monotonic())
        if self.scene.set_text(d.text) and d.text:
            self.babble(d.text)

    def on_windows_threaded(self, tree, resolved, locked, result):
        GLib.idle_add(self.on_windows, tree, resolved, locked, result)

    def on_windows(self, tree, resolved, locked, result):
        self.tree, self.resolved = tree, resolved
        if locked != self.locked:
            log("screen %s" % ("locked" if locked else "unlocked"))
            self.locked = locked
            self.apply_visibility()
        if result is not None:
            sid, wid, ok = result
            log("jump: session %s -> window %s %s" % (sid, wid or "?", "ok" if ok else "FAILED"))
            if not wid:
                self.ctl.say("can't find that session's window", 4, time.time())
                self.refresh_display(time.time())
        return False

    # ------------------------------------------------------------------ window knowledge for the controller
    def where(self, s: S.Session) -> str:
        wid = self.resolved.get(s.id) or 0
        w = self.tree.get(wid) if wid else None
        if w is not None:
            t = S.clean_title(w.name)
            return "ws%s · %s" % (w.workspace, s.project if (not t or t == "Claude Code") else t)
        return S.default_where(s)

    def user_is_in(self, s: S.Session) -> bool:
        wid = self.resolved.get(s.id) or 0
        return bool(wid) and self.active_win == wid

    def jump(self, sid: str):
        s = self.ctl.sessions.get(sid)
        if s is None:
            return
        log("jump: request %s" % sid)
        self.watch.jump(dict(s.raw), self.focus_hints.get(sid, 0), self.cfg.get("jump_warp_pointer") is not False)

    # ------------------------------------------------------------------ sound and voice
    def idle_seconds(self):
        return self.x11.idle_seconds()

    def is_hidden(self) -> bool:
        """Window hidden: disabled, hidden by config / menu, or the screen is locked."""
        return self.muted() or self.locked

    def muted(self) -> bool:
        """Sound and voice off: disabled or hidden on purpose (a locked screen means away: keep talking)."""
        return self.disabled or self.cfg_hidden

    def sfx(self, name: str):
        if not S.sfx_allowed(self.cfg, self.muted(), time.localtime().tm_hour, self.idle_seconds()):
            return
        self.audio.volume = S.sfx_volume(self.cfg)
        self.audio.play(name, gain=0.6 if name == "tinkle" else 1.0, min_gap=0.7 if name == "tinkle" else 0.12)

    def babble(self, text: str):
        if not isinstance(self.scene.body, RigBody) or self.cfg.get("babble") is False:
            return
        line = text.split("\n", 1)[0]

        def later():
            if not self.voice.is_speaking() and S.sfx_allowed(self.cfg, self.muted(), time.localtime().tm_hour,
                                                               self.idle_seconds()):
                self.audio.volume = S.sfx_volume(self.cfg)
                self.audio.babble(line)
            return False
        GLib.timeout_add(250, later)

    def maybe_speak(self, r: S.Reminder):
        if not S.voice_allowed(self.cfg, self.muted(), time.localtime().tm_hour, self.idle_seconds()):
            return
        line = S.spoken_line(r, self.ctl.sessions, self.picker)
        if line:
            log("voice: %s" % r.key)
            self.voice.speak(S.plain(line), r.key)

    # ------------------------------------------------------------------ frames
    def target_fps(self) -> float:
        fps = self.scene.body.fps(cfg_fps_cap(self.cfg))
        if self.scene.bubble.target and self.scene.bubble.shown < len(self.scene.bubble.full):
            fps = max(fps, 20.0)
        if not self.scene.composited:
            fps = min(fps, 10.0)        # every frame recomputes the X shape
        return fps

    def start_frames(self):
        if self.frame_timer is None:
            self.frame_fps = self.target_fps()
            self.last_tick = time.monotonic()
            self.frame_timer = GLib.timeout_add(max(5, int(1000 / self.frame_fps)), self.tick)

    def stop_frames(self):
        if self.frame_timer is not None:
            GLib.source_remove(self.frame_timer)
            self.frame_timer = None

    def pointer_local(self):
        """Pointer in the body's coordinates, y-up (what the rig wants), or None."""
        try:
            seat = Gdk.Display.get_default().get_default_seat()
            _, px, py = seat.get_pointer().get_position()
        except Exception:   # noqa: BLE001
            return None
        wx, wy = self.win_xy
        lx = px - wx - self.scene.bot_x
        ly = py - wy - self.scene.bot_y
        return (float(lx), float(self.scene.bot_h - ly))

    def tick(self):
        mono = time.monotonic()
        dt = min(0.25, max(0.0, mono - self.last_tick))
        self.last_tick = mono
        xy = self.win_xy
        if self.last_frame_xy is not None:
            self.drag_acc[0] += xy[0] - self.last_frame_xy[0]
            self.drag_acc[1] += xy[1] - self.last_frame_xy[1]
        self.last_frame_xy = xy
        body = self.scene.body
        try:
            touch = self.pointer_local() if isinstance(body, RigBody) else None
            body.step(mono, (self.drag_acc[0], -self.drag_acc[1]), touch)
        except Exception as e:   # noqa: BLE001
            self.rig_failed(e)
        self.drag_acc = [0.0, 0.0]
        self.scene.advance(dt)
        self.update_shapes()
        self.win.queue_draw()
        want = self.target_fps()
        if abs(want - self.frame_fps) > 0.5:
            self.frame_timer = None
            self.start_frames()
            return False
        return True

    def rig_failed(self, e):
        log("rig error (%r); switching to the pixel pack" % e)
        self.rig_broken = True
        self.switch_body()

    # ------------------------------------------------------------------ drawing
    def on_draw(self, widget, cr):
        now = time.monotonic()
        try:
            if self.scene.composited:
                self.scene.paint(cr, now)
            else:
                surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, self.scene.W, self.scene.H)
                self.scene.paint(cairo.Context(surf), now)
                region = Gdk.cairo_region_create_from_surface(surf)
                if self.last_shape is None or not region.equal(self.last_shape):
                    self.last_shape = region
                    self.win.shape_combine_region(region)
                cr.set_operator(cairo.OPERATOR_SOURCE)
                cr.set_source_surface(surf, 0, 0)
                cr.paint()
        except Exception as e:   # noqa: BLE001
            err = e
            if isinstance(self.scene.body, RigBody) and not self.rig_broken:
                self.rig_broken = True          # switch once, from the main loop (not inside a draw)
                GLib.idle_add(lambda: (self.rig_failed(err), False)[1])
            else:
                log("draw error: %r" % err)
        return True

    def update_shapes(self, force: bool = False):
        if self.win.get_window() is None:
            return
        rects = self.scene.input_rects()
        key = (tuple(rects), self.scene.composited)
        if key == self.last_input and not force:
            return
        self.last_input = key
        region = cairo.Region([cairo.RectangleInt(*map(int, r)) for r in rects])
        if self.scene.composited:
            self.win.shape_combine_region(None)          # alpha does the visual cut-out
            self.last_shape = None
        self.win.input_shape_combine_region(region)      # click-through outside character + bubble

    def on_composited_changed(self, screen):
        self.scene.composited = bool(screen.get_rgba_visual() is not None and screen.is_composited())
        log("compositor %s" % ("on: ARGB" if self.scene.composited else "off: shape mask"))
        self.update_shapes(force=True)
        self.stop_frames()
        self.apply_visibility()
        self.win.queue_draw()

    # ------------------------------------------------------------------ visibility
    def apply_visibility(self):
        if not self.is_hidden():
            if not self.shown:
                self.shown = True
                self.win.show_all()
                self.move(*self.win_xy)
                self.update_shapes(force=True)
            self.start_frames()
        else:
            self.stop_frames()
            if self.shown:
                self.shown = False
                self.win.hide()
        return False

    def keep_on_top(self):
        if self.press is None and not self.menu_open and self.shown and not self.locked:
            gw = self.win.get_window()
            if gw is not None:
                gw.raise_()
        return True

    # ------------------------------------------------------------------ input
    @staticmethod
    def _inside(r, x, y) -> bool:
        return r is not None and r[0] <= x < r[0] + r[2] and r[1] <= y < r[1] + r[3]

    def on_press(self, widget, ev):
        if ev.type != Gdk.EventType.BUTTON_PRESS:
            return True                  # ignore double / triple click synthesis
        on_bubble = self.scene.bubble_visible() and self._inside(self.scene.bubble.rect, ev.x, ev.y)
        if ev.button == 3:
            if on_bubble:
                self.dismiss()
            else:
                self.popup_menu(ev)
            return True
        if ev.button != 1:
            return True
        self.press = {"rx": ev.x_root, "ry": ev.y_root, "wx": self.win_xy[0], "wy": self.win_xy[1],
                      "bubble": on_bubble, "dragged": False}
        return True

    def on_motion(self, widget, ev):
        p = self.press
        if not p or p["bubble"]:
            return False
        dx, dy = int(ev.x_root - p["rx"]), int(ev.y_root - p["ry"])
        if not p["dragged"] and abs(dx) + abs(dy) > 3:
            p["dragged"] = True
        if p["dragged"]:
            self.move(p["wx"] + dx, p["wy"] + dy)
        return True

    def on_release(self, widget, ev):
        p = self.press
        if ev.button != 1 or not p:
            return True
        self.press = None
        now = time.time()
        if p["dragged"]:
            x, y = self.clamp(*self.win_xy)
            self.move(x, y)
            self.save_position()
            return True
        if p["bubble"]:
            sid = self.ctl.bubble_clicked(now)
        else:
            sid = self.ctl.bot_clicked(now)
        log("click: %s -> %s" % ("bubble" if p["bubble"] else "bot", sid or "nothing"))
        if sid:
            self.jump(sid)
        self.refresh_display(now)
        return True

    def dismiss(self):
        what = self.ctl.dismiss_top(time.time())
        log("dismiss: %s" % what)
        self.refresh_display(time.time())

    # ------------------------------------------------------------------ menu
    def popup_menu(self, ev):
        m = Gtk.Menu()

        def item(label, cb=None, sensitive=True):
            it = Gtk.MenuItem(label=label)
            if cb:
                it.connect("activate", lambda *_: cb())
            it.set_sensitive(sensitive)
            m.append(it)
            return it

        now = time.time()
        live = self.ctl.live_sessions(now)
        item("No live sessions" if not live else "Sessions (click to jump)", sensitive=False)
        for s in live[:12]:
            st = "idle " + self.ago(now - (s.done_at or s.ts)) if s.state in ("done", "idle") else s.state
            item("  %s · %s" % (self.where(s), st), (lambda sid=s.id: self.jump(sid)))
        m.append(Gtk.SeparatorMenuItem())
        item("Hide for 1 hour", self.hide_for_hour)

        size_menu = Gtk.Menu()
        group = None
        for label, val in SIZES:
            ri = Gtk.RadioMenuItem.new_with_label_from_widget(group, label)
            group = ri
            ri.set_active(abs(self.size - val) < 0.01)
            ri.connect("toggled", lambda w, v=val: w.get_active() and self.set_config({"size": v}))
            size_menu.append(ri)
        si = Gtk.MenuItem(label="Size")
        si.set_submenu(size_menu)
        m.append(si)

        bot_menu = Gtk.Menu()
        group = None
        for name in packmod.available(packmod.search_dirs(self.p.user_bots)):
            ri = Gtk.RadioMenuItem.new_with_label_from_widget(group, name)
            group = ri
            ri.set_active(name == self.pack_name)
            ri.connect("toggled", lambda w, nm=name: w.get_active() and self.set_config({"bot": nm}))
            bot_menu.append(ri)
        bi = Gtk.MenuItem(label="Bot")
        bi.set_submenu(bot_menu)
        m.append(bi)

        sfx_on = self.cfg.get("sfx", "on") != "off"
        ci = Gtk.CheckMenuItem(label="Sounds")
        ci.set_active(sfx_on)
        ci.connect("toggled", lambda w: self.set_config({"sfx": "on" if w.get_active() else "off"}))
        m.append(ci)
        item("Clear reminders", self.clear_reminders, sensitive=bool(self.ctl.reminders))
        m.append(Gtk.SeparatorMenuItem())
        item("Quit", self.quit)
        m.show_all()
        m.connect("deactivate", lambda *_: setattr(self, "menu_open", False))
        self.menu_open = True
        self._menu = m       # keep a reference while it is shown
        m.popup_at_pointer(ev)

    @staticmethod
    def ago(s: float) -> str:
        return "%dm ago" % (s // 60) if s < 3600 else ("%dh ago" % (s // 3600) if s < 86400 else "%dd ago" % (s // 86400))

    def set_config(self, changes: dict):
        if update_config(self.p.config, changes):
            self.reload_config()

    def hide_for_hour(self):
        """Stored in config.json (hidden + hidden_until) so `jester show` brings the bot straight back."""
        log("hidden for 1 hour")
        self.set_config({"hidden": True, "hidden_until": int(time.time()) + HIDE_FOR})

    def clear_reminders(self):
        self.ctl.clear_reminders()
        self.refresh_display(time.time())

    def quit(self, *_):
        log("quit")
        self.watch.stop.set()
        self.watch.kick()
        self.audio.stop()
        Gtk.main_quit()
        return False


def acquire_lock(path: str):
    """One mascot per user: a second start exits quietly."""
    try:
        os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
        fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        os.ftruncate(fd, 0)
        os.write(fd, str(os.getpid()).encode())
        return fd
    except BlockingIOError:
        return None
    except OSError:
        return -1       # cannot lock (read-only cache?): run anyway


def main(argv=None) -> int:
    global _LOG_PATH
    paths = Paths()
    try:
        os.makedirs(paths.cache, mode=0o700, exist_ok=True)
        _LOG_PATH = paths.log
    except OSError:
        pass
    if not os.environ.get("DISPLAY"):
        log("no DISPLAY: start from the X session (systemctl --user import-environment DISPLAY XAUTHORITY)")
        return 1
    lock = acquire_lock(paths.lock)
    if lock is None:
        log("another Jester is already running; exiting")
        return 0
    GLib.set_prgname(APP_NAME)
    GLib.set_application_name("Jester")
    Gdk.set_program_class(APP_CLASS)
    if not Gtk.init_check([APP_NAME])[0]:
        log("cannot open the display %s" % os.environ.get("DISPLAY"))
        return 1
    Mascot(paths)
    Gtk.main()
    return 0


if __name__ == "__main__":
    sys.exit(main())
