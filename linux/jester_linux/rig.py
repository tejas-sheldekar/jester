"""Procedural vector jester rig (two-bone IK limbs, spring-physics hat tails, juggling, particles).

Python + pycairo port of the Android JesterRig.kt, which is itself a port of the macOS Jester.swift. Same constants,
timings, colours, poses, state names and sound cues. World space is y-up with the ground at y = 0; draw() flips the
cairo context once.

Typical host loop (see JesterView.kt for the Android original):

    rig = JesterRig(time.monotonic())
    rig.zoom = 1.0
    rig.on_sound = play_cue
    rig.request("working", "Bash")
    # every frame, in a widget of rig.size():
    rig.step(time.monotonic(), (dx, dy), touch, w, h)
    rig.draw(cr, w, h)
"""

import math
import random

from .rig_core import (
    PI, JC, ZERO, IDENTITY, TR, JPose, Particle, Tail, Limb, Item, Frame,
    CONFETTI, SPARKLE, ZZZ, NOTE, PUFF, CARD, INK,
    add, sub, mul, length, norm, mixf, mixp, clamp, smooth, ease_out, ease_in, seg, osc, fract, bez, rnd, kmod,
    translated, rotated, scaled, apply, ik, timeline, rgb,
)

_sin = math.sin
_cos = math.cos
_floor = math.floor

#: every state name request() understands (anything else maps to "idle")
STATES = ("idle", "thinking", "working", "waiting", "done", "error", "remind", "sleep")
#: animation keys (JesterRig.key values)
KEYS = ("sleep", "idle", "thinking", "working:juggle", "working:fast", "working:scribe", "working:read",
        "waiting", "remind", "done", "error")
#: sound cue names passed to on_sound
SOUNDS = ("whoosh", "boing", "tada", "giggle", "slide", "thud", "jingle", "tinkle", "flick")

_URGENT = frozenset(("waiting", "error", "done", "remind"))
_HIGH_FPS = frozenset(("waiting", "done", "error"))
_SCRIBE_TOOLS = frozenset(("Edit", "Write", "MultiEdit", "NotebookEdit"))
_READ_TOOLS = frozenset(("Read", "Grep", "Glob", "LS", "WebFetch", "WebSearch", "ToolSearch"))
_FAST_TOOLS = frozenset(("Bash", "BashOutput"))
_PLAIN = frozenset(("idle", "thinking", "waiting", "done", "error", "remind", "sleep"))
_TRICK_LEN = (1.5, 2.6, 2.5, 3.4, 2.3, 2.6)

_PUFF_COL = rgb(235, 220, 215, 0.9)
_SPARKLE_COLS = (JC.gold, JC.blush, JC.white)
_NOTE_COLS = (JC.crimson, JC.amber, JC.rose)

# hat tails: base (head space) and rest offsets for mid and tip; droop bends them down for sleep
_REST_BASE = ((-9.0, 16.0), (0.0, 19.0), (9.0, 16.0))
_REST_MID = (((-13.0, 8.0), (-11.0, -2.0)), ((1.0, 13.0), (4.0, 8.0)), ((13.0, 8.0), (11.0, -2.0)))
_REST_TIP = (((-25.0, 0.0), (-17.0, -14.0)), ((7.0, 25.0), (15.0, 4.0)), ((25.0, 0.0), (17.0, -14.0)))

# juggling geometry
_THROW = ((-8.0, 15.0), (8.0, 15.0))
_CATCH = ((-27.0, 21.0), (27.0, 21.0))
_SCOOP = ((-17.0, 8.0), (17.0, 8.0))


def key_for(state, tool=""):
    """Map a (state, tool) request to an animation key (Swift: key(for:tool:), Kotlin: JesterRig.key(state, tool))."""
    if state == "working":
        if tool in _SCRIBE_TOOLS:
            return "working:scribe"
        if tool in _READ_TOOLS:
            return "working:read"
        if tool in _FAST_TOOLS:
            return "working:fast"
        return "working:juggle"
    if state in _PLAIN:
        return state
    return "idle"


class JesterRig:
    """The jester. step() advances the simulation to an absolute time (seconds), draw() paints it into cairo."""

    key_for = staticmethod(key_for)

    def __init__(self, t0=0.0):
        t0 = float(t0)
        self.key = "sleep"
        self._key_start = t0
        self._prev_key = "sleep"
        self._prev_start = t0
        self._blend_start = 0.0
        self._blend_dur = 0.0
        self._requested = "sleep"
        self._fired = set()
        self._trick = -1
        self._trick_start = 0.0
        self._next_trick = t0 + 6
        self._blink_at = t0 + 2
        self._next_blink = t0 + 3
        self._last_spawn = {}
        self.particles = []
        self.tails = [Tail(13.0, 15.0, JC.amber), Tail(13.0, 14.0, JC.red), Tail(13.0, 15.0, JC.amber)]
        self.pose = JPose()
        self._face_w = (0.0, 98.0)
        self._mouse = None  # world space
        #: px per rig unit; may change at any time (the painter re-bakes its sprites)
        self.zoom = 0.8
        #: sound cue callback, called with one of SOUNDS
        self.on_sound = None
        self.glow_center = (0.0, 68.0)
        self.glow_alpha = 0.45
        #: glow colour (r, g, b, a) floats
        self.accent = JC.crimson
        # geometry caches filled by _solve(), read by frame()/draw()
        self.T = IDENTITY
        self.Tt = IDENTITY
        self.Th = IDENTITY
        self.now = t0
        #: True: draw baked cairo.ImageSurface sprites (fast, default). False: the full vector path.
        self.use_sprites = True
        self._painter = None
        self._feat_key = [0] * 9

    # MARK: public surface
    @property
    def ground_pad(self):
        """px between the view bottom and the ground line (Mac: 10 + 12 * zoom)"""
        return 10.0 + 12.0 * self.zoom

    def size(self):
        """preferred widget size in px: (int(170 * zoom), int(205 * zoom + ground_pad))"""
        return (int(170.0 * self.zoom), int(205.0 * self.zoom + self.ground_pad))

    @property
    def wants_high_fps(self):
        """True while something fast is on screen (juggling, flips, hops, tricks, cross-fades)."""
        k = self.key
        return (k.startswith("working") or k in _HIGH_FPS or (k == "idle" and self._trick >= 0)
                or self.now - self._blend_start < self._blend_dur or len(self.particles) > 8)

    def request(self, state, tool=""):
        """Ask for a state ("idle", "thinking", "working", "waiting", "done", "error", "remind", "sleep"); tool picks
        the working variant. Takes effect on a later step() (non-urgent changes are held briefly so they can be read)."""
        self._requested = key_for(state, tool)

    def step(self, time, drag, touch, w, h):
        """Advance to absolute time `time` (seconds).
        drag: (dx, dy) px the window moved since the last frame, y-UP (pass (dx, -dy) for screen deltas), so the hat
              tails swing when the window is dragged.
        touch: pointer position (x, y) in view px with the origin at the BOTTOM-left (y-up, like the Kotlin rig;
               from GTK pass (x, h - y)), or None.
        w, h: view size in px."""
        now = float(time)
        dt = min(1.0 / 20, max(1.0 / 240, now - self.now))
        self.now = now
        self._apply_request()
        self._mouse = self._to_world(touch, w) if touch is not None else None

        # idle tricks
        if self.key == "idle":
            if self._trick >= 0 and now - self._trick_start > self._trick_length(self._trick):
                self._trick = -1
                self._next_trick = now + rnd(8.0, 18.0)
            if self._trick < 0 and now > self._next_trick and now - self._key_start > 1.5:
                self._trick = random.randrange(6)
                self._trick_start = now
                self._fired.discard("trick")
        # blinks
        if now > self._next_blink:
            self._blink_at = now
            self._next_blink = now + (0.28 if random.random() < 0.2 else rnd(2.2, 5.5))

        p = self._pose_for(self.key, now - self._key_start)
        bw = (now - self._blend_start) / self._blend_dur if self._blend_dur > 0 else 1.0
        if bw < 1:
            p = JPose.mix(self._pose_for(self._prev_key, now - self._prev_start), p, smooth(bw))
        # blink (not while eyes are already shut or smiling)
        bk = now - self._blink_at
        if bk < 0.14 and p.happy < 0.5 and p.dizzy < 0.5:
            p.eyeOpen *= 1 - _sin(PI * bk / 0.14)
        # eyes (and a touch of head) follow the cursor
        m = self._mouse
        if p.followMouse > 0 and m is not None:
            d = sub(m, self._face_w)
            l = length(d)
            target = mul(norm(d), min(1.0, l / 140.0))
            p.look = mixp(p.look, target, p.followMouse)
            p.headTilt += -0.07 * p.followMouse * clamp(d[0] / 300.0, -1.0, 1.0)
        self.pose = p
        self._solve()
        self._events(now - self._key_start)
        z = self.zoom
        self._simulate_tails(dt, (drag[0] / z, drag[1] / z) if drag else ZERO)
        self._simulate_particles(dt)

    def draw(self, cr, w, h):
        """Paint into cairo context `cr` (a w x h px view). Transparent background: the caller clears.
        The ground sits ground_pad px above the bottom edge."""
        if self._painter is None:
            from .rig_paint import JesterPainter
            self._painter = JesterPainter()
        pr = self._painter
        pr.use_sprites = self.use_sprites
        cr.save()
        cr.translate(w / 2.0, h - self.ground_pad)
        cr.scale(self.zoom, -self.zoom)
        pr.draw(self, cr)
        cr.restore()

    # MARK: state requests
    def _apply_request(self):
        req = self._requested
        if req == self.key:
            return
        urgent = req in _URGENT
        shown = self.now - self._key_start
        both_work = self.key.startswith("working") and req.startswith("working")
        # tools flip every second during a run; hold a juggling/scribing variant long enough to read
        if not urgent and shown < (2.5 if both_work else 0.6):
            return
        self._prev_key = self.key
        self._prev_start = self._key_start
        self.key = req
        self._key_start = self.now
        self._blend_start = self.now
        if self._prev_key == "error":
            self._blend_dur = 0.75
        elif self.key == "done":
            self._blend_dur = 0.18
        elif self.key == "sleep" or self._prev_key == "sleep":
            self._blend_dur = 0.9
        else:
            self._blend_dur = 0.32
        self._fired.clear()
        if self.key == "idle":
            self._trick = -1
            self._next_trick = self.now + rnd(5.0, 10.0)

    def _to_world(self, local, view_w):
        z = self.zoom
        return ((local[0] - view_w / 2.0) / z, (local[1] - self.ground_pad) / z)

    def _solve(self):
        p = self.pose
        T = rotated(translated(TR(p.root), 0.0, 52.0), p.rot)
        T = translated(T, 0.0, -52.0)
        self.T = T
        self.Tt = rotated(translated(T, 0.0, p.hipY), p.lean)
        self.Th = translated(rotated(translated(self.Tt, 0.0, 37.0), p.headTilt), 0.0, 17.0 + p.headNod)
        self._face_w = (self.Th[4], self.Th[5])
        self.glow_center = apply(T, (0.0, 68.0))
        self.glow_alpha = clamp(p.glow)

    def features_changed(self, last):
        """Change signature of the face (Swift featuresKey): the face sprite is re-rendered only when this changes.
        Updates `last` (a list of 9 ints) in place and returns True when anything differed."""
        p = self.pose
        fk = self._feat_key
        fk[0] = _floor(p.eyeOpen * 40 + 0.5)
        fk[1] = 40 if p.happy > 0.5 else 0
        fk[2] = _floor(p.mouthOpen * 40 + 0.5)
        fk[3] = _floor(p.smile * 40 + 0.5)
        fk[4] = _floor(p.brow * 40 + 0.5)
        fk[5] = 40 if p.tongue > 0.5 else 0
        fk[6] = _floor(p.look[0] * 40 + 0.5)
        fk[7] = _floor(p.look[1] * 40 + 0.5)
        fk[8] = int(self.now * 40) if p.dizzy > 0.5 else 0
        ch = False
        for i in range(9):
            if fk[i] != last[i]:
                ch = True
                last[i] = fk[i]
        return ch

    # MARK: choreography
    @staticmethod
    def _trick_length(i):
        return _TRICK_LEN[max(0, min(5, i))]

    @staticmethod
    def _standing(t):
        p = JPose()
        p.squash = 1 + 0.014 * osc(t, 0.3)
        p.root = (2 * osc(t, 0.12), 0.0)
        p.lean = -0.04 * osc(t, 0.12)
        p.headTilt = 0.06 * osc(t, 0.12, 0.8)
        p.handL = (-19.0, 6 + 1.2 * osc(t, 0.3, 0.4))
        p.handR = (18.0, 8 + 1.2 * osc(t, 0.3, 0.9))
        p.marotte = 1.0
        p.marotteAngle = 0.12 + 0.05 * osc(t, 0.25)
        p.marotteGrip = 0.3
        p.followMouse = 0.85
        return p

    def _pose_for(self, k, t):
        if k == "idle":
            return self._idle(t)
        if k == "thinking":
            return self._thinking(t)
        if k == "working:juggle":
            return self._juggling(t, 0.27, 92.0)
        if k == "working:fast":
            return self._juggling(t, 0.2, 78.0)
        if k == "working:scribe":
            return self._scribe(t)
        if k == "working:read":
            return self._reading(t)
        if k == "waiting":
            return self._waiting(t)
        if k == "remind":
            return self._remind(t)
        if k == "done":
            return self._done(t)
        if k == "error":
            return self._error(t)
        return self._sleep(t)

    def _idle(self, t):
        base = self._standing(t)
        if self.key != "idle" or self._trick < 0:
            return base
        trick = self._trick
        k = self.now - self._trick_start
        L = self._trick_length(trick)
        w = smooth(k / 0.3) * smooth((L - k) / 0.3)
        p = base.copy()
        if trick == 0:  # hat jingle: shake the head so the bells ring
            env = _sin(PI * clamp(k / L))
            p.headTilt += 0.26 * osc(k, 5.5) * env
            p.root = (p.root[0], p.root[1] + 2 * abs(osc(k, 2.75)) * env)
            p.happy = 1.0
            p.smile = 1.0
            p.mouthOpen = 0.45
            p.followMouse = 0.0
        elif trick == 1:  # shuffle dance
            b = osc(k, 2.0)
            p.root = (p.root[0] + 4 * osc(k, 1.0), 3.5 * abs(b))
            p.footL = (-11 + 2 * osc(k, 1.0), max(0.0, 7 * b))
            p.footR = (11 + 2 * osc(k, 1.0), max(0.0, -7 * b))
            p.handL = (-21.0, 16 + 9 * b)
            p.handR = (21.0, 16 - 9 * b)
            p.marotteAngle = 0.4 * b
            p.lean = 0.08 * osc(k, 1.0)
            p.headTilt = -0.12 * osc(k, 2.0)
            p.happy = 1.0
            p.smile = 1.0
            p.mouthOpen = 0.35
            p.followMouse = 0.0
        elif trick == 2:  # card flourish with the left hand
            up = smooth(seg(k, 0.0, 0.5))
            flick = seg(k, 1.35, 1.6)
            p.handL = mixp(base.handL, (-11.0, 32.0), up)
            if flick > 0:
                p.handL = mixp((-11.0, 32.0), (-25.0, 42.0), ease_out(flick))
            if k > 1.6:
                p.handL = mixp((-25.0, 42.0), base.handL, smooth(seg(k, 1.6, 2.3)))
            p.card = up if k < 1.45 else 0.0
            p.cardFlip = k * 9
            p.look = (-0.6, 0.1)
            p.followMouse = 0.0
            p.brow = 0.5
            p.smile = 0.9
            p.headTilt = 0.1
        elif trick == 3:  # quick juggle
            p = self._juggling(k, 0.26, 84.0)
            p.marotte = 0.0
        elif trick == 4:  # shade the eyes and peek at the cursor
            d = 1.0
            if self._mouse is not None:
                d = 1.0 if self._mouse[0] >= 0 else -1.0
            p.root = (p.root[0] + 4 * d, p.root[1])
            p.lean = -0.13 * d
            p.headTilt = -0.1 * d
            p.handL = (-10.0, 54.0)
            p.brow = 0.8
            p.followMouse = 1.0
            p.smile = 0.4
            p.mouthOpen = 0.2
        else:  # big yawn and stretch
            s = _sin(PI * clamp(k / L))
            p.handL = (-11.0, 60.0)
            p.handR = (11.0, 60.0)
            p.marotte = 0.0
            p.squash = 1 + 0.07 * s
            p.eyeOpen = 0.15
            p.mouthOpen = 0.9
            p.smile = 0.1
            p.followMouse = 0.0
            p.headTilt = 0.1 * osc(k, 0.5)
        return JPose.mix(base, p, w)

    def _thinking(self, t):
        p = self._standing(t)
        p.marotte = 0.0
        p.followMouse = 0.0
        p.lean = 0.05
        p.headTilt = 0.12 + 0.05 * osc(t, 0.25)
        p.handL = (-14.0, 22 + 1.5 * osc(t, 0.5))
        p.orb = 1.0
        p.handR = (6 + 1.2 * osc(t, 1.3), 40.0)
        p.headNod = -0.5
        g = smooth(0.5 + 0.5 * _sin(t * 2 * PI / 6) * 3)  # alternate: gaze at the orb, then up
        p.look = mixp((-0.65, -0.55), (0.55, 0.8), g)
        p.brow = 0.55
        p.smile = 0.05
        p.mouthOpen = 0.04
        p.thought = 1.0
        p.glow = 0.55
        return p

    def _juggling(self, t, beat, height):
        """Three-ball cascade. Each ball: flight 2.1 beats, dwell 0.9 beats in the catching hand; hands alternate."""
        p = self._standing(t)
        p.marotte = 0.0
        p.balls = 1.0
        p.followMouse = 0.0
        T = t / beat
        D = 0.9
        F = 3 - D
        held = [None, None]
        balls = []
        for i in range(3):
            u = kmod(T - i, 3.0)
            uu = u + 3 if u < 0 else u
            throw_beat = int(_floor(T - uu + 0.0001))
            h = throw_beat % 2  # Python % is already non-negative: ((x % 2) + 2) % 2
            o = 1 - h
            if uu < F:
                s = uu / F
                a = _THROW[h]
                b = _CATCH[o]
                balls.append((mixf(a[0], b[0], s), mixf(a[1], b[1], s) + 4 * height * s * (1 - s)))
            else:
                s = (uu - F) / D
                b = bez(_CATCH[o], _SCOOP[o], _THROW[o], s)
                balls.append(b)
                held[o] = b
        for h in range(2):
            hb = held[h]
            if hb is not None:
                hp = (hb[0], hb[1] - 4)
            else:
                last = _floor(T)
                if int(math.fmod(int(last), 2)) != h:
                    last -= 1
                s = clamp((T - last) / (2 - D))
                tp = _THROW[h]
                cp = _CATCH[h]
                c = ((tp[0] + cp[0]) * 0.5, (tp[1] + cp[1]) * 0.5 + 9)
                hp = bez(tp, c, cp, smooth(s))
                hp = (hp[0], hp[1] - 4)
            if h == 0:
                p.handL = hp
            else:
                p.handR = hp
        p.ball0, p.ball1, p.ball2 = balls
        top = balls[0]
        for b in balls:
            if b[1] > top[1]:
                top = b
        p.look = mul(norm((top[0], top[1] - 54)), 0.9)
        p.headTilt = -0.004 * top[0]
        p.root = (p.root[0], 1.2 * abs(_sin(PI * T)))
        p.lean = 0.03 * osc(t, 0.4)
        p.tongue = 1.0
        p.smile = 0.35
        p.brow = 0.3
        p.mouthOpen = 0.08
        return p

    def _scribe(self, t):
        p = self._standing(t)
        p.marotte = 0.0
        p.followMouse = 0.0
        p.scroll = 1.0
        p.quill = 1.0
        p.scrollPos = (-3.0, 15.0)
        p.handL = (-17.0, 14.0)
        cyc = 1.05
        lines = t / cyc
        line = kmod(_floor(lines), 5.0)
        s = fract(lines)
        p.writeProgress = line + s
        p.handR = (-13 + 20 * s + 3, 23 - 4 * min(line, 3.0) + 1.3 * osc(t, 7.0) + 2)
        p.look = (-0.1 + 0.5 * s, -0.85)
        p.headTilt = -0.1
        p.headNod = -1.5
        p.tongue = 1.0
        p.brow = 0.25
        p.smile = 0.3
        return p

    def _reading(self, t):
        p = self._standing(t)
        p.marotte = 0.0
        p.followMouse = 0.0
        p.scroll = 1.0
        p.writeProgress = 4.0
        p.scrollPos = (0.0, 22.0)
        p.handL = (-17.0, 22.0)
        p.handR = (17.0, 22.0)
        lines = t / 0.9
        s = fract(lines)
        line = kmod(_floor(lines), 4.0)
        p.look = (-0.7 + 1.4 * smooth(s), -0.25 - 0.18 * line)
        p.headTilt = 0.05 * (s - 0.5)
        p.brow = 0.4
        p.smile = 0.15
        p.mouthOpen = 0.12
        return p

    @staticmethod
    def _hop(t, height, p):
        # anticipation squash -> airborne stretch -> landing squash
        if t < 0.14:
            c = _sin(PI * t / 0.14)
            p.hipY -= 6 * c
            p.squash -= 0.12 * c
        elif t < 0.5:
            s = (t - 0.14) / 0.36
            p.root = (p.root[0], p.root[1] + height * 4 * s * (1 - s))
            p.squash += 0.07 * (1 - s)
            p.feetAttach = 0.85 * _sin(PI * s)
            p.footL = (-9.0, 3.0)
            p.footR = (9.0, 3.0)
        elif t < 0.62:
            c = _sin(PI * (t - 0.5) / 0.12)
            p.hipY -= 5 * c
            p.squash -= 0.13 * c

    def _waiting(self, t):
        p = self._standing(t)
        period = 0.9 if t < 6 else 2.2
        self._hop(kmod(t, period), 20.0 if t < 6 else 14.0, p)
        p.handR = (14 + 8 * osc(t, 2.2), 60.0)
        p.marotteAngle = 0.4 * osc(t, 2.2, 0.6)
        p.marotteGrip = 0.22
        p.handL = (-21.0, 32 + 7 * osc(t, 2.2, PI))
        p.eyeOpen = 1.15
        p.brow = 0.8
        p.mouthOpen = 0.55
        p.smile = 0.2
        p.followMouse = 1.0
        p.alert = 1.0
        p.glow = 0.5 + 0.4 * abs(_sin(3 * t))
        return p

    def _remind(self, t):
        p = self._standing(t)
        p.marotte = 0.0
        self._hop(kmod(t, 2.6), 9.0, p)
        p.handR = (20 + 6 * osc(t, 1.6), 54.0)
        p.handL = (-17.0, 13.0)
        p.happy = 1.0 if t < 1.2 else 0.0
        p.smile = 0.95
        p.mouthOpen = 0.35
        p.followMouse = 1.0
        p.brow = 0.4
        p.glow = 0.5 + 0.3 * abs(_sin(2.2 * t))
        return p

    def _done(self, t):
        base = self._standing(t)
        hop = self._hop

        def crouch(_t):
            p = base.copy()
            p.marotte = 0.0
            p.hipY = 34.0
            p.squash = 0.82
            p.handL = (-21.0, -3.0)
            p.handR = (21.0, -3.0)
            p.brow = 0.5
            p.smile = 1.0
            p.mouthOpen = 0.3
            p.followMouse = 0.0
            return p

        def flip(t):
            p = base.copy()
            p.marotte = 0.0
            s = seg(t, 0.22, 0.86)
            p.root = (p.root[0], 48 * 4 * s * (1 - s))
            p.rot = 2 * PI * smooth(s)
            p.squash = 1.12 if s < 0.15 else 1.0
            p.feetAttach = 1.0
            tuck = _sin(PI * clamp(s * 1.15))
            p.footL = mixp((-11.0, 0.0), (-7.0, 24.0), tuck)
            p.footR = mixp((11.0, 0.0), (7.0, 24.0), tuck)
            p.handL = mixp((-24.0, 40.0), (-11.0, -2.0), tuck)
            p.handR = mixp((24.0, 40.0), (11.0, -2.0), tuck)
            p.happy = 1.0
            p.mouthOpen = 0.6
            p.smile = 1.0
            p.followMouse = 0.0
            return p

        def land(t):
            p = base.copy()
            p.marotte = 0.0
            l = seg(t, 0.86, 1.12)
            p.squash = 1 - 0.22 * _sin(PI * l)
            p.hipY = 44 - 9 * _sin(PI * l)
            p.footL = (-14.0, 0.0)
            p.footR = (14.0, 0.0)
            p.handL = (-27.0, 22.0)
            p.handR = (27.0, 22.0)
            p.happy = 1.0
            p.smile = 1.0
            p.mouthOpen = 0.5
            p.followMouse = 0.0
            return p

        def tada(t):
            p = base.copy()
            p.marotte = 0.0
            p.footL = (-14.0, 0.0)
            p.footR = (14.0, 0.0)
            p.handL = (-24.0, 58.0)
            p.handR = (24.0, 58.0)
            p.root = (p.root[0], 2 * _sin(PI * seg(t, 1.12, 1.9)))
            p.happy = 1.0
            p.smile = 1.0
            p.mouthOpen = 0.7
            p.followMouse = 0.0
            p.glow = 0.8
            return p

        def bow(t):
            p = base.copy()
            p.marotte = 0.0
            s = seg(t, 1.9, 3.1)
            b = _sin(PI * s)
            p.hipY = 44 - 6 * b
            p.headNod = -8 * b
            p.headTilt = 0.18 * b
            p.squash = 1 - 0.06 * b
            p.handR = bez((22.0, 52.0), (14.0, 30.0), (2.0, 12.0), smooth(seg(t, 1.9, 2.4)))
            if s > 0.6:
                p.handR = mixp((2.0, 12.0), (20.0, 8.0), smooth((s - 0.6) / 0.4))
            p.handL = (-29.0, 20.0)
            p.eyeOpen = 0.0
            p.happy = 1.0
            p.smile = 1.0
            p.mouthOpen = 0.15
            p.followMouse = 0.0
            return p

        def bounce(t):
            p = base.copy()
            u = t - 3.1
            amp = math.exp(-u / 4)
            hop(kmod(u, 0.75), 10 * amp, p)
            p.handL = mixp(base.handL, (-21.0, 30 + 24 * max(0.0, osc(u, 0.7))), amp)
            p.handR = mixp(base.handR, (21.0, 30 + 24 * max(0.0, -osc(u, 0.7))), amp)
            p.marotte = 1 - amp
            p.happy = 1.0 if u < 8 else 0.0
            p.smile = 1.0
            p.mouthOpen = 0.2 + 0.4 * amp
            p.glow = 0.45 + 0.3 * amp
            return p

        return timeline(t, ((0.0, crouch), (0.22, flip), (0.86, land), (1.12, tada), (1.9, bow), (3.1, bounce)), 0.07)

    def _error(self, t):
        base = self._standing(t)

        def sitting(t):
            p = base.copy()
            p.marotte = 0.0
            p.followMouse = 0.0
            p.hipY = 15.0
            p.root = (0.0, p.root[1])
            p.footL = (-25.0, 0.0)
            p.footR = (25.0, 0.0)
            p.lean = 0.09 * osc(t, 0.7)
            p.headTilt = 0.16 * osc(t, 0.9, 1.0)
            p.handL = (-25.0, -2.0)
            p.handR = (25.0, -2.0)
            p.dizzy = 1.0
            p.stars = 1.0
            p.sweat = 1.0
            p.smile = -0.35
            p.mouthOpen = 0.2
            p.brow = -0.6
            return p

        def shock(_t):
            p = base.copy()
            p.marotte = 0.0
            p.handL = (-24.0, 48.0)
            p.handR = (24.0, 48.0)
            p.brow = -0.8
            p.eyeOpen = 1.2
            p.mouthOpen = 0.75
            p.smile = -0.5
            p.squash = 1.05
            p.followMouse = 0.0
            return p

        def slip(t):
            p = base.copy()
            p.marotte = 0.0
            s = seg(t, 0.18, 0.56)
            p.root = (p.root[0], 16 * _sin(PI * s))
            p.rot = 0.4 * s
            p.hipY = mixf(44.0, 22.0, ease_in(s))
            p.feetAttach = 1.0
            p.footL = (-10.0, mixf(0.0, 34.0, _sin(PI * s)))
            p.footR = (16.0, mixf(0.0, 40.0, _sin(PI * s)))
            a = 2 * PI * 3 * s
            p.handL = (-18 + 9 * _cos(a), 34 + 9 * _sin(a))
            p.handR = (18 - 9 * _cos(a), 34 - 9 * _sin(a))
            p.eyeOpen = 1.25
            p.mouthOpen = 0.9
            p.smile = -0.6
            p.brow = -1.0
            p.followMouse = 0.0
            return p

        def thud(t):
            p = sitting(t)
            p.dizzy = 0.0
            p.stars = 0.0
            l = seg(t, 0.56, 0.78)
            p.squash = 1 - 0.24 * _sin(PI * l)
            p.eyeOpen = 0.2
            p.mouthOpen = 0.5
            return p

        return timeline(t, ((0.0, shock), (0.18, slip), (0.56, thud), (0.78, sitting)), 0.08)

    @staticmethod
    def _sleep(t):
        p = JPose()
        p.hipY = 41.0
        p.lean = -0.08
        p.root = (-2.0, 0.0)
        p.squash = 1 + 0.02 * osc(t, 0.22)
        p.headTilt = -0.32 + 0.03 * osc(t, 0.22)
        p.headNod = -3.0
        p.eyeOpen = 0.0
        p.mouthOpen = 0.18 + 0.1 * osc(t, 0.22)
        p.smile = 0.1
        p.handR = (17.0, 10.0)
        p.marotte = 1.0
        p.marotteAngle = 0.04
        p.marotteGrip = 0.95
        p.handL = (-18.0, 3.0)
        p.droop = 1.0
        p.glow = 0.15
        return p

    # MARK: one-shot effects
    def _once(self, ident, at, t):
        """True exactly once per state entry, at the first frame with t >= at"""
        if t >= at and ident not in self._fired:
            self._fired.add(ident)
            return True
        return False

    def _every(self, ident, secs):
        if self.now - self._last_spawn.get(ident, 0.0) >= secs:
            self._last_spawn[ident] = self.now
            return True
        return False

    def _snd(self, name):
        cb = self.on_sound
        if cb is not None:
            cb(name)

    def _events(self, t):
        key = self.key
        head = apply(self.Th, (0.0, 20.0))
        parts = self.particles
        if key == "done":
            if self._once("takeoff", 0.2, t):
                self._snd("whoosh")
            if self._once("giggle", 1.35, t):
                self._snd("giggle")
            if self._once("land", 0.86, t):
                self._snd("boing")
                for _ in range(44):
                    a = rnd(0.25 * PI, 0.75 * PI)
                    sp = rnd(130.0, 330.0)
                    parts.append(Particle(CONFETTI, (rnd(-12.0, 12.0), 30.0), (_cos(a) * sp, _sin(a) * sp),
                                          life=rnd(1.4, 2.4), rot=rnd(0.0, 6.0), spin=rnd(-14.0, 14.0),
                                          size=rnd(3.0, 5.5), color=random.choice(JC.confetti)))
                self._puff((-14.0, 2.0))
                self._puff((14.0, 2.0))
            if self._once("tada", 1.15, t):
                self._snd("tada")
                for _ in range(6):
                    self._sparkle((rnd(-40.0, 40.0), 70.0 + rnd(-10.0, 40.0)))
            if 3 < t < 9 and self._every("cele", 0.5):
                self._sparkle((rnd(-45.0, 45.0), rnd(40.0, 120.0)))
        elif key == "error":
            if self._once("slip", 0.2, t):
                self._snd("slide")
            if self._once("thud", 0.58, t):
                self._snd("thud")
                self._puff((-10.0, 3.0))
                self._puff((10.0, 3.0))
                self._puff((0.0, 2.0))
        elif key == "sleep":
            if self._every("z", 1.7):
                parts.append(Particle(ZZZ, (head[0] + 10, head[1] + 6), (14.0, 18.0), life=2.6, rot=0.2, spin=0.1,
                                      size=9.0, color=JC.rose))
        elif key == "waiting":
            if self._once("ask", 0.05, t):
                self._snd("tinkle")
        elif key == "remind":
            if self._once("hello", 0.05, t):
                self._snd("jingle")
            if self._every("note", 1.3):
                self._note((head[0] - 18, head[1] + 4))
        elif key == "thinking":
            if self._every("orb", 0.45):
                hl = apply(self.Tt, self.pose.handL)
                self._sparkle((hl[0] + rnd(-10.0, 10.0), hl[1] + rnd(8.0, 24.0)), small=True)
        elif key == "working:scribe":
            if self._every("ink", 0.35):
                parts.append(Particle(INK, apply(self.Tt, self.pose.handR), (rnd(-20.0, 20.0), rnd(10.0, 40.0)),
                                      life=0.5, size=1.6, color=JC.ink))
        elif key == "idle":
            if self._trick >= 0:
                k = self.now - self._trick_start
                if self._trick == 0 and self._once("trick", 0.1, k):
                    self._snd("jingle")
                    self._note((head[0] - 16, head[1] + 6))
                    self._note((head[0] + 16, head[1] + 10))
                if self._trick == 2 and self._once("trick", 1.45, k):
                    self._snd("flick")
                    parts.append(Particle(CARD, apply(self.Tt, self.pose.handL), (-120.0, 230.0), life=1.1, rot=0.0,
                                          spin=14.0, size=7.0, color=JC.white))
                if self._trick == 5 and self._once("trick", 0.8, k):
                    self._sparkle((head[0], head[1] + 10), small=True)

    def _puff(self, at):
        for _ in range(4):
            self.particles.append(Particle(PUFF, at, (rnd(-40.0, 40.0), rnd(6.0, 30.0)), life=0.6,
                                           size=rnd(4.0, 7.0), color=_PUFF_COL))

    def _sparkle(self, at, small=False):
        self.particles.append(Particle(SPARKLE, at, (0.0, 10.0), life=0.6 if small else 0.9, rot=rnd(0.0, 1.0),
                                       spin=2.0, size=3.5 if small else 6.0, color=random.choice(_SPARKLE_COLS)))

    def _note(self, at):
        self.particles.append(Particle(NOTE, at, (rnd(-12.0, 12.0), 34.0), life=1.6, rot=rnd(-0.3, 0.3),
                                       size=11.0, color=random.choice(_NOTE_COLS)))

    # MARK: physics
    def _simulate_tails(self, dt, window_delta):
        d = self.pose.droop
        Th = self.Th
        a, b, c, dd, tx, ty = Th
        steps = max(1, int(math.ceil(dt / (1.0 / 240))))
        h = dt / steps
        wdx, wdy = window_delta
        hyp = math.hypot
        for i in range(3):
            tl = self.tails[i]
            rb = _REST_BASE[i]
            m0, m1 = _REST_MID[i]
            t0, t1 = _REST_TIP[i]
            rmx = rb[0] + m0[0] + (m1[0] - m0[0]) * d
            rmy = rb[1] + m0[1] + (m1[1] - m0[1]) * d
            rtx = rb[0] + t0[0] + (t1[0] - t0[0]) * d
            rty = rb[1] + t0[1] + (t1[1] - t0[1]) * d
            bx = a * rb[0] + c * rb[1] + tx
            by = b * rb[0] + dd * rb[1] + ty
            mTx = a * rmx + c * rmy + tx
            mTy = b * rmx + dd * rmy + ty
            tTx = a * rtx + c * rty + tx
            tTy = b * rtx + dd * rty + ty
            if not tl.ready:
                tl.mid = (mTx, mTy)
                tl.tip = (tTx, tTy)
                tl.ready = True
            tl.base = (bx, by)
            # inertia when the window is dragged
            mx = tl.mid[0] - wdx
            my = tl.mid[1] - wdy
            px = tl.tip[0] - wdx
            py = tl.tip[1] - wdy
            vmx, vmy = tl.vMid
            vtx, vty = tl.vTip
            l1 = tl.l1
            l2 = tl.l2
            for _ in range(steps):
                aMx = (mTx - mx) * 240 - vmx * 13
                aMy = (mTy - my) * 240 - vmy * 13 - 70
                aTx = (tTx - px) * 120 - vtx * 8
                aTy = (tTy - py) * 120 - vty * 8 - 70
                vmx += aMx * h
                vmy += aMy * h
                vtx += aTx * h
                vty += aTy * h
                mx += vmx * h
                my += vmy * h
                px += vtx * h
                py += vty * h
                ex = mx - bx
                ey = my - by
                l = hyp(ex, ey)
                if l < 1e-6:
                    ex, ey = 0.0, 1.0
                else:
                    ex /= l
                    ey /= l
                mx = bx + ex * l1
                my = by + ey * l1
                ex = px - mx
                ey = py - my
                l = hyp(ex, ey)
                if l < 1e-6:
                    ex, ey = 0.0, 1.0
                else:
                    ex /= l
                    ey /= l
                px = mx + ex * l2
                py = my + ey * l2
            tl.mid = (mx, my)
            tl.tip = (px, py)
            tl.vMid = (vmx, vmy)
            tl.vTip = (vtx, vty)
            if hyp(vtx, vty) > 280 and self.now - tl.lastJingle > 0.18:
                tl.lastJingle = self.now
                self._snd("tinkle")
                self._sparkle((px + rnd(-4.0, 4.0), py + rnd(-4.0, 4.0)), small=True)

    def _simulate_particles(self, dt):
        parts = self.particles
        if not parts:
            return
        k_conf = 0.12 ** dt
        k_puff = 0.05 ** dt
        for q in parts:
            q.age += dt
            kind = q.kind
            vx, vy = q.v
            if kind == CONFETTI:
                vx = vx * k_conf
                vy = vy * k_conf - 260 * dt
                vx += 30 * _sin(q.age * 9 + q.rot) * dt
            elif kind == CARD:
                vy -= 380 * dt
            elif kind == INK:
                vy -= 200 * dt
            elif kind == PUFF:
                vx *= k_puff
                vy *= k_puff
            elif kind == NOTE or kind == ZZZ:
                vx += 18 * _sin(q.age * 4) * dt
            q.v = (vx, vy)
            q.p = (q.p[0] + vx * dt, q.p[1] + vy * dt)
            q.rot += q.spin * dt
        keep = [q for q in parts if q.age < q.life and q.p[1] >= -20]
        if len(keep) > 160:
            keep = keep[len(keep) - 160:]
        self.particles = keep

    # MARK: frame data (all transforms + alphas)
    def frame(self):
        """All per-frame transforms and alphas (a fresh Frame each call)."""
        p = self.pose
        t = self.now
        T = self.T
        Tt = self.Tt
        Th = self.Th
        f = Frame()
        foot_rot = math.atan2(T[1], T[0]) * p.feetAttach
        upx = -_sin(foot_rot)
        upy = _cos(foot_rot)
        for side in (-1.0, 1.0):
            foot = p.footL if side < 0 else p.footR
            col = JC.amber if side < 0 else JC.crimson
            hip = apply(T, (8 * side, p.hipY - 3))
            fw = mixp(foot, apply(T, foot), p.feetAttach)
            knee, end = ik(hip, (fw[0] + upx * 4, fw[1] + upy * 4), 20.0, 21.0, side)
            f.legs.append(Limb(hip, knee, end, col, 7.5, 20.0, 21.0))
            f.shoes.append(scaled(rotated(TR((end[0] - upx * 4, end[1] - upy * 4)), foot_rot), -side, 1.0))
        shL = apply(Tt, (-13.5, 29.0))
        shR = apply(Tt, (13.5, 29.0))
        eL, hL = ik(shL, apply(Tt, p.handL), 15.5, 15.5, -1.0)
        eR, hR = ik(shR, apply(Tt, p.handR), 15.5, 15.5, 1.0)
        f.arms.append(Limb(shL, eL, hL, JC.crimson, 6.5, 15.5, 15.5))
        f.arms.append(Limb(shR, eR, hR, JC.amber, 6.5, 15.5, 15.5))
        f.sleeves.append(TR(shL))
        f.sleeves.append(TR(shR))
        f.hands.append(TR(hL))
        f.hands.append(TR(hR))
        f.squash = (1.0 / math.sqrt(max(0.4, p.squash)), 0.0, 0.0, p.squash, 0.0, 0.0)
        air = clamp(p.root[1] / 70.0)
        sw = 52 * (1 - 0.45 * air) * (1.3 if p.hipY < 25 else 1.0)
        f.shadow = Item(scaled(TR((p.root[0], 0.0)), sw / 52, 1.0), 0.24 * (1 - 0.6 * air))
        for tl in self.tails:
            d = norm(sub(tl.tip, tl.mid))
            f.tailBells.append(rotated(TR((tl.tip[0] + d[0] * 3, tl.tip[1] + d[1] * 3)),
                                       math.atan2(d[1], d[0]) + PI / 2))
        rot = math.atan2(Tt[1], Tt[0])
        a = p.marotteAngle + rot
        g = 46 * p.marotteGrip
        f.marotte = Item(rotated(TR((hR[0] + _sin(a) * g, hR[1] - _cos(a) * g)), a), p.marotte)
        oc = (hL[0], hL[1] + 11 + 1.5 * _sin(t * 2.2))
        f.orb = Item(TR(oc), p.orb)
        f.swirl = Item(rotated(TR(oc), t * 2.1), p.orb)
        f.scroll = Item(translated(Tt, p.scrollPos[0], p.scrollPos[1]), p.scroll)
        f.quill = Item(rotated(TR(hR), rot - 0.55), p.quill)
        cf = _cos(p.cardFlip)
        f.cardFront = cf >= 0
        f.card = Item(scaled(rotated(TR((hL[0], hL[1] + 7)), rot + 0.2), max(0.08, abs(cf)), 1.0), p.card)
        for b in (p.ball0, p.ball1, p.ball2):
            f.balls.append(Item(translated(Tt, b[0], b[1]), p.balls))
        s5 = abs(_sin(t * 5))
        s = max(0.01, p.alert * (1 + 0.12 * s5))
        f.alert = Item(scaled(TR(apply(Th, (0.0, 44 + 2.5 * s5))), s, s), 1.0 if p.alert > 0.02 else 0.0)
        for k in range(3):
            ph = fract(t * 0.6 + k / 3.0)
            r = (1.5 + ph * 3) / 4.5
            f.dots.append(Item(scaled(TR(apply(Th, (16 + k * 3 + ph * 6, 22 + ph * 22))), r, r),
                               p.thought * _sin(PI * ph)))
        ph = fract(t * 0.7)
        f.sweat = Item(TR(apply(Th, (17.0, 9 - ph * 8))), p.sweat * (1 - ph * 0.6))
        sc = apply(Th, (0.0, 24.0))
        for k in range(3):
            an = t * 4 + k * 2 * PI / 3
            f.stars.append(Item(rotated(TR((sc[0] + _cos(an) * 21, sc[1] + _sin(an) * 5.5)), t * 3),
                                p.stars * (1.0 if _sin(an) < 0 else 0.55)))
        return f

    @staticmethod
    def particle_item(q):
        """(Item, front) for a particle: its transform/alpha, and whether a CARD particle shows its front"""
        k = q.age / q.life
        kind = q.kind
        if kind == CONFETTI:
            return Item(scaled(rotated(TR(q.p), q.rot), _cos(q.age * 8 + q.rot) * q.size, q.size), 1 - ease_in(k)), True
        if kind == SPARKLE:
            s = q.size * (0.6 + 0.4 * _sin(PI * k)) / 6
            return Item(scaled(rotated(TR(q.p), q.rot), s, s), _sin(PI * k)), True
        if kind == PUFF:
            r = q.size * (0.6 + 1.2 * ease_out(k)) / 7
            return Item(scaled(TR(q.p), r, r), 0.8 * (1 - k)), True
        if kind == INK:
            return Item(scaled(TR(q.p), q.size / 2, q.size / 2), 1 - k), True
        if kind == CARD:
            c = _cos(q.rot)
            return Item(scaled(rotated(TR(q.p), q.rot * 0.3), max(0.08, abs(c)), 1.0), 1 - ease_in(k)), c >= 0
        sz = q.size * ((0.7 + 0.6 * k) if kind == ZZZ else 1.0) / 12
        return Item(scaled(rotated(TR(q.p), q.rot), sz, sz), _sin(PI * k)), True
