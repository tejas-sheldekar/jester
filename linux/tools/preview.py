#!/usr/bin/python3
"""Preview the jester rig.

  preview.py --strip OUT.png   render every state at a few timestamps into one PNG (headless)
  preview.py --window          live GTK window cycling through the states (Esc / q / close to quit)
  preview.py --bench           time step() and draw() per state on an offscreen ImageSurface

Options: --zoom Z (default 1.0 for --bench/--window, 1.5 for --strip), --vector (draw without baked sprites),
--both (strip only: a sprite row and a vector row per state), --seconds S (window: seconds per state).
"""

import argparse
import math
import os
import random
import sys
import time

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import cairo  # noqa: E402

from jester_linux.rig import JesterRig  # noqa: E402

# (label, state, tool, snapshot times in seconds after the state became active)
SHOTS = [
    ("sleep", "sleep", "", (0.5, 2.0, 4.0)),
    ("idle", "idle", "", (0.3, 1.2, 2.5)),
    ("thinking", "thinking", "", (0.5, 1.5, 3.0)),
    ("working:juggle", "working", "Agent", (0.5, 1.1, 2.0)),
    ("working:fast", "working", "Bash", (0.5, 1.0, 1.7)),
    ("working:scribe", "working", "Edit", (0.5, 1.5, 3.4)),
    ("working:read", "working", "Read", (0.5, 1.5, 3.0)),
    ("waiting", "waiting", "", (0.3, 1.0, 1.25)),
    ("remind", "remind", "", (0.3, 0.8, 2.0)),
    ("done", "done", "", (0.1, 0.45, 0.6, 1.0, 1.5, 2.5, 4.0)),
    ("error", "error", "", (0.1, 0.35, 0.65, 1.5, 3.0)),
]
# idle tricks forced by index (they are random in normal play)
TRICKS = [("trick %d" % i, i, (0.4, 1.0, 1.5)) for i in range(6)]
TRICK_NAMES = ("hat jingle", "shuffle", "card", "juggle", "peek", "yawn")

FPS = 60.0
BG = (0.07, 0.03, 0.04)


def _bg(cr, w, h):
    cr.save()
    cr.set_source_rgb(*BG)
    cr.rectangle(0, 0, w, h)
    cr.fill()
    cr.restore()


def _activate(rig, state, tool, t, touch=None, w=200, h=200):
    """step at 60 fps until the request has become the active key; returns the time it switched"""
    rig.request(state, tool)
    want = JesterRig.key_for(state, tool)
    for _ in range(int(5 * FPS)):
        t += 1.0 / FPS
        rig.step(t, (0.0, 0.0), touch, w, h)
        if rig.key == want:
            return t
    raise RuntimeError("state %s never activated" % want)


def _run_to(rig, t, until, touch=None, w=200, h=200):
    while t + 1.0 / FPS <= until + 1e-9:
        t += 1.0 / FPS
        rig.step(t, (0.0, 0.0), touch, w, h)
    return t


def _cell(rig, zoom, use_sprites):
    rig.zoom = zoom
    rig.use_sprites = use_sprites
    w, h = rig.size()
    surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, w, h)
    cr = cairo.Context(surf)
    rig.draw(cr, w, h)
    surf.flush()
    return surf


def _label(cr, x, y, text, size=13):
    cr.save()
    cr.select_font_face("Sans", cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
    cr.set_font_size(size)
    cr.set_source_rgb(0.95, 0.85, 0.65)
    ext = cr.text_extents(text)
    cr.move_to(x - ext.x_advance / 2, y)
    cr.show_text(text)
    cr.restore()


def strip(out, zoom, modes):
    random.seed(7)
    rows = []  # (row label, [(cell label, {mode: surface})])
    for label, state, tool, times in SHOTS:
        rig = JesterRig(0.0)
        if state != "sleep":
            # start from idle so the switch reads like a real session
            t = _activate(rig, "idle", "", 0.0) if state != "idle" else 0.0
            t = _run_to(rig, t, t + 1.0)
            t0 = _activate(rig, state, tool, t)
        else:
            t0 = 0.0
        t = t0
        cells = []
        for s in times:
            t = _run_to(rig, t, t0 + s, touch=(150.0, 150.0))
            cells.append(("t=%.2f" % s, {m: _cell(rig, zoom, m) for m in modes}))
        rows.append((label, cells))
    for name, idx, times in TRICKS:
        random.seed(11 + idx)
        rig = JesterRig(0.0)
        t = _activate(rig, "idle", "", 0.0)
        t = _run_to(rig, t, t + 2.0)
        rig._trick = idx
        rig._trick_start = t
        rig._fired.discard("trick")
        t0 = t
        cells = []
        for s in times:
            t = _run_to(rig, t, t0 + s, touch=(40.0, 150.0))
            cells.append(("t=%.2f" % s, {m: _cell(rig, zoom, m) for m in modes}))
        rows.append(("idle: " + TRICK_NAMES[idx], cells))

    probe = JesterRig(0.0)
    probe.zoom = zoom
    cw, ch = probe.size()
    pad = 8
    label_w = 150
    lab_h = 22
    ncols = max(len(r[1]) for r in rows)
    row_h = (ch + lab_h) * len(modes) + pad
    W = label_w + ncols * (cw + pad) + pad
    H = len(rows) * row_h + pad
    surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, W, H)
    cr = cairo.Context(surf)
    _bg(cr, W, H)
    for ri, (label, cells) in enumerate(rows):
        y0 = pad + ri * row_h
        for mi, m in enumerate(modes):
            yy = y0 + mi * (ch + lab_h)
            _label(cr, label_w / 2, yy + ch / 2, label + ("" if len(modes) == 1 else (" (sprites)" if m else " (vector)")))
            for ci, (cl, imgs) in enumerate(cells):
                x = label_w + ci * (cw + pad)
                cr.save()
                cr.set_source_rgb(0.11, 0.05, 0.07)
                cr.rectangle(x, yy, cw, ch)
                cr.fill()
                # ground line
                cr.set_source_rgba(1, 1, 1, 0.08)
                gy = yy + ch - probe.ground_pad
                cr.rectangle(x, gy, cw, 1)
                cr.fill()
                cr.set_source_surface(imgs[m], x, yy)
                cr.paint()
                cr.restore()
                _label(cr, x + cw / 2, yy + ch + 15, cl, 11)
    surf.write_to_png(out)
    print("wrote %s (%dx%d, %d rows)" % (out, W, H, len(rows)))


def bench(zoom, use_sprites, seconds=6.0, fps=60.0):
    random.seed(3)
    print("zoom %.2f, %s, %.0f fps simulated, %.0fs per state, offscreen cairo.ImageSurface"
          % (zoom, "sprites" if use_sprites else "vector", fps, seconds))
    print("%-16s %9s %9s %9s %9s %9s" % ("state", "step avg", "step max", "draw avg", "draw max", "total avg"))
    allstep = []
    alldraw = []
    for label, state, tool, _ in SHOTS:
        rig = JesterRig(0.0)
        rig.zoom = zoom
        rig.use_sprites = use_sprites
        w, h = rig.size()
        surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, w, h)
        cr = cairo.Context(surf)
        t = 0.0
        if state != "sleep":
            t = _activate(rig, state, tool, t, w=w, h=h)
        # warm the sprite cache
        for _ in range(10):
            t += 1.0 / fps
            rig.step(t, (0.0, 0.0), (w * 0.7, h * 0.6), w, h)
            rig.draw(cr, w, h)
        st = []
        dr = []
        n = int(seconds * fps)
        for i in range(n):
            t += 1.0 / fps
            touch = (w * 0.5 + 40 * math.sin(i * 0.05), h * 0.6) if i % 2 == 0 else None
            a = time.perf_counter()
            rig.step(t, (3.0 if i % 120 < 3 else 0.0, 0.0), touch, w, h)
            b = time.perf_counter()
            cr.save()
            cr.set_operator(cairo.OPERATOR_CLEAR)
            cr.paint()
            cr.restore()
            c0 = time.perf_counter()
            rig.draw(cr, w, h)
            surf.flush()
            d = time.perf_counter()
            st.append((b - a) * 1e3)
            dr.append((d - c0) * 1e3)
        allstep += st
        alldraw += dr
        print("%-16s %8.3fms %8.3fms %8.3fms %8.3fms %8.3fms" % (
            label, sum(st) / n, max(st), sum(dr) / n, max(dr), (sum(st) + sum(dr)) / n))
    n = len(allstep)
    print("%-16s %8.3fms %8.3fms %8.3fms %8.3fms %8.3fms" % (
        "ALL", sum(allstep) / n, max(allstep), sum(alldraw) / n, max(alldraw), (sum(allstep) + sum(alldraw)) / n))


def window(zoom, use_sprites, secs):
    import gi
    gi.require_version("Gtk", "3.0")
    gi.require_version("Gdk", "3.0")
    from gi.repository import Gtk, Gdk, GLib

    rig = JesterRig(time.monotonic())
    rig.zoom = zoom
    rig.use_sprites = use_sprites
    rig.on_sound = lambda s: print("sound:", s)
    order = [(s[1], s[2]) for s in SHOTS]
    state = {"i": -1, "next": 0.0, "touch": None, "st": [], "dr": [], "stat_t": time.monotonic()}

    win = Gtk.Window(title="Jester rig preview")
    w0, h0 = rig.size()
    area = Gtk.DrawingArea()
    area.set_size_request(w0, h0 + 24)
    win.add(area)
    area.add_events(Gdk.EventMask.POINTER_MOTION_MASK | Gdk.EventMask.LEAVE_NOTIFY_MASK)

    def on_motion(_w, ev):
        state["touch"] = (ev.x, ev.y)

    def on_leave(_w, _ev):
        state["touch"] = None

    def on_draw(widget, cr):
        w = widget.get_allocated_width()
        h = widget.get_allocated_height()
        now = time.monotonic()
        if now >= state["next"]:
            state["i"] = (state["i"] + 1) % len(order)
            st, tool = order[state["i"]]
            rig.request(st, tool)
            state["next"] = now + secs
        tc = state["touch"]
        # GTK is y-down; the rig wants y-up view coordinates
        a = time.perf_counter()
        rig.step(now, (0.0, 0.0), (tc[0], h - tc[1]) if tc else None, w, h)
        b = time.perf_counter()
        cr.set_source_rgb(*BG)
        cr.paint()
        c0 = time.perf_counter()
        rig.draw(cr, w, h)
        d = time.perf_counter()
        state["st"].append((b - a) * 1e3)
        state["dr"].append((d - c0) * 1e3)
        if now - state["stat_t"] >= 1.0 and state["st"]:
            st, dr = state["st"], state["dr"]
            print("%-15s %3d frames  step avg %.3f max %.3f ms  draw avg %.3f max %.3f ms" % (
                rig.key, len(st), sum(st) / len(st), max(st), sum(dr) / len(dr), max(dr)), flush=True)
            state["st"], state["dr"], state["stat_t"] = [], [], now
        _label(cr, w / 2, 16, rig.key, 12)
        return False

    def tick():
        area.queue_draw()
        return True

    def on_key(_w, ev):
        if ev.keyval in (0xff1b, ord("q")):
            Gtk.main_quit()

    area.connect("draw", on_draw)
    area.connect("motion-notify-event", on_motion)
    area.connect("leave-notify-event", on_leave)
    win.connect("key-press-event", on_key)
    win.connect("destroy", Gtk.main_quit)
    GLib.timeout_add(16, tick)
    win.show_all()
    Gtk.main()


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--strip", metavar="OUT.png")
    ap.add_argument("--window", action="store_true")
    ap.add_argument("--bench", action="store_true")
    ap.add_argument("--zoom", type=float, default=None)
    ap.add_argument("--vector", action="store_true", help="draw with the vector path instead of baked sprites")
    ap.add_argument("--both", action="store_true", help="strip: one sprite row and one vector row per state")
    ap.add_argument("--seconds", type=float, default=6.0, help="window: seconds per state; bench: seconds per state")
    a = ap.parse_args()
    if not (a.strip or a.window or a.bench):
        ap.print_help()
        return 2
    if a.strip:
        modes = [True, False] if a.both else [not a.vector]
        strip(a.strip, a.zoom or 1.5, modes)
    if a.bench:
        bench(a.zoom or 1.0, not a.vector, seconds=a.seconds)
    if a.window:
        window(a.zoom or 1.0, not a.vector, a.seconds)
    return 0


if __name__ == "__main__":
    sys.exit(main())
